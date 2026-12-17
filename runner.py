"""Starts capture runs in a background thread and keeps their database record up to date."""
import itertools
import json
import os
import re
import shutil
import threading
from datetime import timedelta

from playwright.sync_api import sync_playwright

import db
from progress import Progress
from providers import get_provider
from providers.base import CaptureContext, RunCancelled, SiteUnavailable

_cancel_flags = {}
_gates = {}          # run id -> Event, set while the run is going, cleared while it is paused
_pause_hooks = {}    # run id -> function(paused) that keeps the progress figures right
_threads = {}
_start_lock = threading.Lock()


def _pick_folder(provider_key, run_date, run_id):
    """screenshots/<date>/<provider>-run<run id>. A folder already there (e.g. from an older database) is left
    alone and a suffix is added."""
    day_dir = os.path.join(db.SCREENSHOT_DIR, run_date)
    name, n = f"{provider_key}-run{run_id}", 1
    while os.path.exists(os.path.join(day_dir, name)):
        n += 1
        name = f"{provider_key}-run{run_id}-{n}"
    return f"{run_date}/{name}"


def _new_controls(run_id):
    _cancel_flags[run_id] = threading.Event()
    _gates[run_id] = threading.Event()
    _gates[run_id].set()


def start_run(provider_id, options=None, name=""):
    options = dict(options or {})
    with _start_lock, db.get_db() as conn:
        p = conn.execute("SELECT * FROM providers WHERE id=?", (provider_id,)).fetchone()
        active = conn.execute(
            "SELECT id FROM runs WHERE provider_id=? AND status IN ('queued','running')", (provider_id,)
        ).fetchone()
        if active:
            raise RuntimeError(f"{p['name']} already has a run in progress (#{active['id']}).")
        run_date = db.local_now().strftime("%Y-%m-%d")
        cur = conn.execute(
            "INSERT INTO runs (provider_id, started_at, status, folder, options, run_date, pid, name) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (provider_id, db.utcnow(), "queued", "", json.dumps(options), run_date, os.getpid(),
             db.clean_run_name(name)),
        )
        run_id = cur.lastrowid
        conn.execute("UPDATE runs SET folder=? WHERE id=?", (_pick_folder(p["key"], run_date, run_id), run_id))
    _new_controls(run_id)
    t = threading.Thread(target=_execute, args=(run_id,), daemon=True, name=f"run-{run_id}")
    _threads[run_id] = t
    t.start()
    return run_id


def resume_run(run_id, options, drop_shot_id=None):
    """Redo part of a finished run inside that same run: same folder, numbering carries on, the failed
    screenshot being retried is removed first. Returns run_id."""
    options = dict(options or {})
    with _start_lock, db.get_db() as conn:
        run = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not run:
            raise RuntimeError("Run not found.")
        active = conn.execute(
            "SELECT id FROM runs WHERE provider_id=? AND status IN ('queued','running')", (run["provider_id"],)
        ).fetchone()
        if active:
            raise RuntimeError(f"Run #{active['id']} is still in progress; wait for it to finish first.")
        if drop_shot_id:
            shot = conn.execute(
                "SELECT filename FROM screenshots WHERE id=? AND run_id=? AND is_error=1", (drop_shot_id, run_id)
            ).fetchone()
            if shot:
                path = os.path.join(db.SCREENSHOT_DIR, *run["folder"].split("/"), shot["filename"])
                try:
                    os.remove(path)
                except OSError:
                    pass
                conn.execute("DELETE FROM screenshots WHERE id=?", (drop_shot_id,))
        what = ", ".join(f"{k}={v}" for k, v in options.items() if k in ("pages", "steps", "sections"))
        if options.get("tplink_items"):
            what = f"{len(options['tplink_items'])} products on tp-link.com"
        conn.execute(
            "UPDATE runs SET status='queued', finished_at=NULL, pid=?, log = log || ? WHERE id=?",
            (os.getpid(), f"[{db.utcnow()}] [INFO] --- Retrying inside this run ({what}) ---\n", run_id),
        )
    _new_controls(run_id)
    t = threading.Thread(target=_execute, args=(run_id, options, True), daemon=True, name=f"run-{run_id}")
    _threads[run_id] = t
    t.start()
    return run_id


def wait_for_run(run_id, timeout=None):
    t = _threads.get(run_id)
    if t:
        t.join(timeout)


def cancel_run(run_id):
    flag = _cancel_flags.get(run_id)
    if flag:
        flag.set()
        return True
    return False


def orphaned(run):
    """True for a run that is marked as going but that nothing is working on any more: the app process it
    belonged to was closed or restarted."""
    if run is None or run["status"] not in ("queued", "running"):
        return False
    if run["pid"] == os.getpid():
        t = _threads.get(run["id"])
        return t is None or not t.is_alive()
    return not db._process_alive(run["pid"])


def close_orphan(run_id):
    """Mark such a run as cancelled; its screenshots stay. Returns False if the run is not one."""
    with _start_lock, db.get_db() as conn:
        if not orphaned(conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()):
            return False
        conn.execute(
            "UPDATE runs SET status='cancelled', paused=0, finished_at=?, log = log || ? WHERE id=?",
            (db.utcnow(), f"[{db.utcnow()}] [WARNING] Cancelled: the app was restarted while this run was going\n",
             run_id))
    return True


def set_paused(run_id, paused):
    """Pause or resume a run of this app session. The browsers stop (or carry on) at their next step."""
    gate = _gates.get(run_id)
    if gate is None or _cancel_flags[run_id].is_set():
        return False
    if paused == (not gate.is_set()):
        return True      # already so
    with db.get_db() as conn:
        conn.execute("UPDATE runs SET paused=?, log = log || ? WHERE id=?",
                     (int(paused), f"[{db.utcnow()}] [INFO] "
                      f"{'Paused by user: the browsers stop after their current step' if paused else 'Resumed by user'}\n",
                      run_id))
    hook = _pause_hooks.get(run_id)
    if hook:
        hook(paused)
    if paused:
        gate.clear()
    else:
        gate.set()
    return True


def _execute(run_id, override_options=None, resume=False):
    conn = db.connect()

    def log(msg, level="INFO", on=None):
        c = on or conn
        line = f"[{db.utcnow()}] [{level}] {msg}\n"
        c.execute("UPDATE runs SET log = log || ? WHERE id=?", (line, run_id))
        c.commit()

    def db_counts(c=None):
        c = c or conn
        n = c.execute("SELECT COUNT(*) FROM screenshots WHERE run_id=? AND is_error=0", (run_id,)).fetchone()[0]
        e = c.execute("SELECT COUNT(*) FROM screenshots WHERE run_id=? AND is_error=1", (run_id,)).fetchone()[0]
        return n, e

    def finish(status):
        shots, errors = db_counts()
        conn.execute(
            "UPDATE runs SET status=?, finished_at=?, screenshot_count=?, error_count=?, paused=0 WHERE id=?",
            (status, db.utcnow(), shots, errors, run_id),
        )
        conn.commit()

    try:
        run = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        prov = conn.execute("SELECT * FROM providers WHERE id=?", (run["provider_id"],)).fetchone()
        settings = db.get_settings(conn, prov["id"])
        options = dict(override_options) if override_options is not None else json.loads(run["options"] or "{}")
        options["base_url"] = prov["base_url"]
        # which URL list: a retry inside the run keeps the one the run was started with
        profile = options.get("profile") or json.loads(run["options"] or "{}").get("profile") or db.DEFAULT_PROFILE
        urls = db.urls_to_capture(conn, prov["id"], profile)
        conn.commit()
        headless = options.get("headless")
        if headless is None:
            headless = settings.get("headless", "1") not in ("0", "")
        conn.execute("UPDATE runs SET status='running' WHERE id=?", (run_id,))
        conn.commit()
        out_dir = os.path.join(db.SCREENSHOT_DIR, *run["folder"].split("/"))
        first_seq = 0
        if resume:  # carry on the numbering of the screenshots already in this run
            first_seq = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM screenshots WHERE run_id=?", (run_id,)).fetchone()[0]

        all_parts = get_provider(prov["key"]).jobs(urls, options)
        part_count = len(all_parts)
        progress = Progress(all_parts)
        browsers = db.clean_browser_count(options.get("browsers") or db.get_browser_count(conn))
        browsers = max(1, min(browsers, part_count))  # never more browsers than there are pages
        own_browser = (settings.get("own_browser_url") or "").strip() \
            if getattr(get_provider(prov["key"]), "own_browser", False) else ""
        if own_browser:
            browsers = 1      # one window of the person's own Chrome

        launch = {"headless": bool(headless)}
        if settings.get("browser_channel"):
            launch["channel"] = settings["browser_channel"]

        waiting = iter(range(part_count))     # parts not yet taken by a browser, in list order
        counter = itertools.count(first_seq + 1)
        lock = threading.Lock()
        abort = threading.Event()             # one browser hit something that ends the whole run
        failures = []
        taken = []                            # (part, screenshot id, only_once key)
        cancelled = _cancel_flags[run_id]
        gate = _gates[run_id]

        def save_progress(c, change=None, *args):
            with lock:
                if change:
                    change(*args)
                c.execute("UPDATE runs SET progress=? WHERE id=?", (progress.to_json(), run_id))
                c.commit()

        save_progress(conn)

        def on_pause(paused):
            c = db.connect()
            try:
                save_progress(c, progress.pause if paused else progress.resume)
            finally:
                c.close()

        _pause_hooks[run_id] = on_pause

        def browse(number):
            """One browser: takes the next waiting part until there are none left."""
            own = db.connect()
            tag = f"[Browser {number}] " if browsers > 1 else ""
            ctx = None

            def say(msg, level="INFO"):
                log(f"{tag}{msg}", level, on=own)

            def record_shot(seq, filename, label, section, url, is_error):
                cur = own.execute(
                    "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (run_id, seq, filename, label, section, url, int(is_error), db.utcnow()),
                )
                n, e = db_counts(own)
                own.execute("UPDATE runs SET screenshot_count=?, error_count=? WHERE id=?", (n, e, run_id))
                own.commit()
                with lock:
                    taken.append((ctx.job, cur.lastrowid, ctx.only_once))
                    _number_live(own, taken, first_seq)

            try:
                with sync_playwright() as pw:
                    page = None
                    if own_browser:
                        # the person's own Chrome, started by them (their profile, their cookies): a tab of it is used
                        browser = pw.chromium.connect_over_cdp(own_browser)
                        page = browser.contexts[0].new_page()
                        page.set_viewport_size({"width": 1440, "height": 900})
                    else:
                        browser = pw.chromium.launch(**launch)
                    try:
                        provider = get_provider(prov["key"])  # one each: providers keep state while capturing
                        parts = provider.jobs(urls, options)
                        if page is None:
                            page = browser.new_context(
                                viewport={"width": 1440, "height": 900}, locale="en-GB", timezone_id="Europe/London",
                                **provider.context_options).new_page()
                        ctx = CaptureContext(page, out_dir, say, record_shot,
                                             lambda: cancelled.is_set() or abort.is_set(), settings, counter, gate)
                        ctx.seq = first_seq
                        ctx.report = lambda *step: save_progress(own, progress.step, *step)
                        # Quick availability check so a dead site is reported as such, not as 20 errors.
                        ctx.site_check = provider.site_check
                        if provider.site_check:
                            ctx.check_site_available(prov["base_url"])
                        warm_up = number > 1
                        while not (cancelled.is_set() or abort.is_set()):
                            with lock:
                                i = next(waiting, None)
                            if i is None:
                                break
                            if warm_up:
                                _accept_cookies(ctx, provider, prov["base_url"])
                                warm_up = False
                            ctx.job = i
                            parts[i](ctx)
                            save_progress(own, progress.finish, i)
                        if cancelled.is_set():
                            raise RunCancelled()
                    finally:
                        if own_browser:
                            page.close()        # only the tab this run opened; the person's Chrome stays open
                        else:
                            browser.close()
            except Exception as exc:
                with lock:
                    failures.append(exc)
                abort.set()  # stop the other browsers too
            finally:
                own.close()

        log(f"Starting {prov['name']} run (list={db.PROFILES.get(profile, 'All')}, headless={bool(headless)}, browsers={browsers})")
        try:
            if browsers == 1:
                browse(1)
            else:
                threads = [threading.Thread(target=browse, args=(n,), daemon=True, name=f"run-{run_id}-{n}")
                           for n in range(1, browsers + 1)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
        finally:
            if browsers > 1:  # also after a cancel: what was captured should be in list order
                _number_in_list_order(conn, run_id, out_dir, taken, first_seq)
                log("Screenshots numbered in the order of the URL list")
        if failures:
            raise failures[0]  # the first one; the others stopped because of it

        shots, errors = db_counts()
        if shots == 0:
            finish("failed")
        elif errors:
            finish("partial")
        else:
            finish("done")
        log(f"Run finished: {shots} screenshots, {errors} errors")
    except RunCancelled:
        log("Run cancelled by user", "WARNING")
        finish("cancelled")
    except SiteUnavailable as exc:
        log(f"Site unavailable: {exc}", "ERROR")
        finish("site_unavailable")
    except Exception as exc:  # anything unexpected
        log(f"Run crashed: {exc}", "ERROR")
        finish("failed")
    finally:
        conn.close()
        _cancel_flags.pop(run_id, None)
        _gates.pop(run_id, None)
        _pause_hooks.pop(run_id, None)


def _accept_cookies(ctx, provider, base_url):
    """An extra browser starts without cookies: accept the banner once so it is not in its screenshots."""
    ctx.consent_selector = provider.consent_selector
    try:
        ctx.page.goto(base_url, wait_until="domcontentloaded", timeout=60000)
        ctx.dismiss_cookies(wait_ms=8000)
    except Exception as exc:
        ctx.log(f"Could not open {base_url} first: {str(exc).splitlines()[0]}", "WARNING")


def _number_live(conn, taken, first_seq):
    """While browsers are still working: keep the numbers shown on the run page in list order.

    Only the numbers in the database change; the files are renamed when the run ends, because a
    file may be being written by another browser right now.
    """
    seen, number, updates = set(), first_seq, []
    for _, shot_id, only_once in sorted(taken, key=lambda t: (t[0], t[1])):
        if only_once:
            if only_once in seen:
                continue  # a copy taken by another browser: deleted at the end
            seen.add(only_once)
        number += 1
        updates.append((number, shot_id))
    conn.executemany("UPDATE screenshots SET seq=? WHERE id=?", updates)
    conn.commit()


def _number_in_list_order(conn, run_id, out_dir, taken, first_seq):
    """Browsers working side by side number screenshots as they come. Renumber them the way one
    browser would have: page after page in list order, each page's screenshots in the order taken.

    Of screenshots marked "only once" (taken by more than one browser) the first is kept.
    """
    seen, number, renames = set(), first_seq, []
    for _, shot_id, only_once in sorted(taken, key=lambda t: (t[0], t[1])):
        row = conn.execute("SELECT filename FROM screenshots WHERE id=? AND run_id=?", (shot_id, run_id)).fetchone()
        if not row:
            continue
        old = row["filename"]
        if only_once:
            if only_once in seen:
                conn.execute("DELETE FROM screenshots WHERE id=?", (shot_id,))
                if old and os.path.exists(os.path.join(out_dir, old)):
                    os.remove(os.path.join(out_dir, old))
                continue
            seen.add(only_once)
        number += 1
        new = re.sub(r"(^|/)\d+_", lambda m: f"{m.group(1)}{number:03d}_", old, count=1)   # also in a sub-folder
        renames.append((shot_id, number, old, new))
    # two steps, because a new name can still be taken by a file waiting for its own new name
    for shot_id, _, old, new in renames:
        if old and old != new and os.path.exists(os.path.join(out_dir, old)):
            os.replace(os.path.join(out_dir, old), os.path.join(out_dir, f"renaming-{shot_id}"))
    for shot_id, number, old, new in renames:
        temp = os.path.join(out_dir, f"renaming-{shot_id}")
        if os.path.exists(temp):
            os.replace(temp, os.path.join(out_dir, new))
        conn.execute("UPDATE screenshots SET seq=?, filename=? WHERE id=?", (number, new, shot_id))
    conn.commit()


# ---- housekeeping -------------------------------------------------------
def delete_run_and_folder(conn, run_id):
    run = conn.execute("SELECT folder, status FROM runs WHERE id=?", (run_id,)).fetchone()
    if not run:
        return
    if run["status"] in ("queued", "running"):
        raise RuntimeError("Cancel the run before deleting it.")
    folder = os.path.join(db.SCREENSHOT_DIR, *(run["folder"] or "").split("/"))
    if run["folder"] and os.path.realpath(folder).startswith(os.path.realpath(db.SCREENSHOT_DIR) + os.sep):
        shutil.rmtree(folder, ignore_errors=True)
        parent = os.path.dirname(folder)
        if os.path.isdir(parent) and not os.listdir(parent):
            os.rmdir(parent)
    conn.execute("DELETE FROM runs WHERE id=?", (run_id,))


def cleanup_old_runs(conn, days):
    """Delete finished runs (and their folders) older than `days`. Returns how many."""
    if days <= 0:
        return 0
    cutoff = (db.local_now() - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = conn.execute(
        "SELECT id FROM runs WHERE run_date < ? AND status NOT IN ('queued','running')", (cutoff,)
    ).fetchall()
    for r in rows:
        delete_run_and_folder(conn, r["id"])
    return len(rows)
