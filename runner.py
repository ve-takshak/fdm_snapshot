"""Starts capture runs in a background thread and keeps their database record up to date."""
import json
import os
import shutil
import threading
from datetime import datetime, timedelta

from playwright.sync_api import sync_playwright

import db
from providers import get_provider
from providers.base import CaptureContext, RunCancelled, SiteUnavailable

_cancel_flags = {}
_threads = {}
_start_lock = threading.Lock()


def _pick_folder(provider_key, run_date):
    """screenshots/<date>/<provider>, then <provider>-run2, -run3 for more runs that day."""
    day_dir = os.path.join(db.SCREENSHOT_DIR, run_date)
    name, n = provider_key, 1
    while os.path.exists(os.path.join(day_dir, name)):
        n += 1
        name = f"{provider_key}-run{n}"
    return f"{run_date}/{name}"


def start_run(provider_id, options=None):
    options = dict(options or {})
    with _start_lock, db.get_db() as conn:
        p = conn.execute("SELECT * FROM providers WHERE id=?", (provider_id,)).fetchone()
        active = conn.execute(
            "SELECT id FROM runs WHERE provider_id=? AND status IN ('queued','running')", (provider_id,)
        ).fetchone()
        if active:
            raise RuntimeError(f"{p['name']} already has a run in progress (#{active['id']}).")
        run_date = datetime.now().strftime("%Y-%m-%d")
        folder = _pick_folder(p["key"], run_date)
        cur = conn.execute(
            "INSERT INTO runs (provider_id, started_at, status, folder, options, run_date, pid) "
            "VALUES (?,?,?,?,?,?,?)",
            (provider_id, db.utcnow(), "queued", folder, json.dumps(options), run_date, os.getpid()),
        )
        run_id = cur.lastrowid
    _cancel_flags[run_id] = threading.Event()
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
        conn.execute(
            "UPDATE runs SET status='queued', finished_at=NULL, pid=?, log = log || ? WHERE id=?",
            (os.getpid(), f"[{db.utcnow()}] [INFO] --- Retrying inside this run ({what}) ---\n", run_id),
        )
    _cancel_flags[run_id] = threading.Event()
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


def _execute(run_id, override_options=None, resume=False):
    conn = db.connect()

    def log(msg, level="INFO"):
        line = f"[{db.utcnow()}] [{level}] {msg}\n"
        conn.execute("UPDATE runs SET log = log || ? WHERE id=?", (line, run_id))
        conn.commit()

    def db_counts():
        n = conn.execute("SELECT COUNT(*) FROM screenshots WHERE run_id=? AND is_error=0", (run_id,)).fetchone()[0]
        e = conn.execute("SELECT COUNT(*) FROM screenshots WHERE run_id=? AND is_error=1", (run_id,)).fetchone()[0]
        return n, e

    def finish(status, ctx=None):
        if resume:  # the run holds the screenshots of earlier attempts too
            shots, errors = db_counts()
        else:
            shots = ctx.shot_count if ctx else db_counts()[0]
            errors = ctx.error_count if ctx else 0
        conn.execute(
            "UPDATE runs SET status=?, finished_at=?, screenshot_count=?, error_count=? WHERE id=?",
            (status, db.utcnow(), shots, errors, run_id),
        )
        conn.commit()

    ctx = None
    try:
        run = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        prov = conn.execute("SELECT * FROM providers WHERE id=?", (run["provider_id"],)).fetchone()
        settings = db.get_settings(conn, prov["id"])
        options = dict(override_options) if override_options is not None else json.loads(run["options"] or "{}")
        options["base_url"] = prov["base_url"]
        urls = [dict(r) for r in conn.execute(
            "SELECT name, url, accordion_shots, slider_shots, is_product FROM provider_urls WHERE provider_id=? AND enabled=1 ORDER BY sort_order, id",
            (prov["id"],))]
        headless = options.get("headless")
        if headless is None:
            headless = settings.get("headless", "1") not in ("0", "")
        conn.execute("UPDATE runs SET status='running' WHERE id=?", (run_id,))
        conn.commit()
        out_dir = os.path.join(db.SCREENSHOT_DIR, *run["folder"].split("/"))

        def record_shot(seq, filename, label, section, url, is_error):
            conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (run_id, seq, filename, label, section, url, int(is_error), db.utcnow()),
            )
            n = conn.execute("SELECT COUNT(*) FROM screenshots WHERE run_id=? AND is_error=0", (run_id,)).fetchone()[0]
            e = conn.execute("SELECT COUNT(*) FROM screenshots WHERE run_id=? AND is_error=1", (run_id,)).fetchone()[0]
            conn.execute("UPDATE runs SET screenshot_count=?, error_count=? WHERE id=?", (n, e, run_id))
            conn.commit()

        log(f"Starting {prov['name']} run (headless={bool(headless)})")
        with sync_playwright() as pw:
            launch = {"headless": bool(headless)}
            if settings.get("browser_channel"):
                launch["channel"] = settings["browser_channel"]
            browser = pw.chromium.launch(**launch)
            try:
                bctx = browser.new_context(
                    viewport={"width": 1440, "height": 900}, locale="en-GB", timezone_id="Europe/London")
                page = bctx.new_page()
                ctx = CaptureContext(page, out_dir, log, record_shot, _cancel_flags[run_id].is_set, settings)
                if resume:  # carry on the numbering of the screenshots already in this run
                    ctx.seq = conn.execute(
                        "SELECT COALESCE(MAX(seq), 0) FROM screenshots WHERE run_id=?", (run_id,)).fetchone()[0]
                # Quick availability check so a dead site is reported as such, not as 20 errors.
                ctx.check_site_available(prov["base_url"])
                get_provider(prov["key"]).run(ctx, urls, options)
            finally:
                browser.close()

        shots, errors = db_counts() if resume else (ctx.shot_count, ctx.error_count)
        if shots == 0:
            finish("failed", ctx)
        elif errors:
            finish("partial", ctx)
        else:
            finish("done", ctx)
        log(f"Run finished: {shots} screenshots, {errors} errors")
    except RunCancelled:
        log("Run cancelled by user", "WARNING")
        finish("cancelled", ctx)
    except SiteUnavailable as exc:
        log(f"Site unavailable: {exc}", "ERROR")
        finish("site_unavailable", ctx)
    except Exception as exc:  # anything unexpected
        log(f"Run crashed: {exc}", "ERROR")
        finish("failed", ctx)
    finally:
        conn.close()
        _cancel_flags.pop(run_id, None)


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
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = conn.execute(
        "SELECT id FROM runs WHERE run_date < ? AND status NOT IN ('queued','running')", (cutoff,)
    ).fetchall()
    for r in rows:
        delete_run_and_folder(conn, r["id"])
    return len(rows)
