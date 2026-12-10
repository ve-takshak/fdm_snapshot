"""Flask UI: choose a provider, edit its URLs and settings, start a capture, browse results."""
import json
import os
import re
import subprocess
import sys

from flask import (Flask, abort, flash, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)

import db
import runner
from providers.common import ALL_SECTIONS

app = Flask(__name__)
app.secret_key = "snapshoting-local-tool"

SECTION_LABELS = {
    "homepage": "Homepage (full page)",
    "banners": "Sliding banners",
    "menu": "Menus and dropdowns",
    "footer": "Footer",
    "urls": "URL list",
}
SECTION_SHORT = {
    "homepage": "Homepage",
    "banners": "Banners",
    "menu": "Menus",
    "footer": "Footer",
    "urls": "URLs",
}
STATUS_LABELS = {
    "queued": "Queued", "running": "Running", "done": "Done", "partial": "Partial",
    "failed": "Failed", "cancelled": "Cancelled", "site_unavailable": "Site unavailable",
}


@app.context_processor
def inject():
    return {
        "STATUS_LABELS": STATUS_LABELS,
        "SECTION_LABELS": SECTION_LABELS,
        "SECTION_SHORT": SECTION_SHORT,
        "PAGE_TYPES": db.PAGE_TYPES,
    }


def _provider_or_404(conn, key):
    p = conn.execute("SELECT * FROM providers WHERE key=?", (key,)).fetchone()
    if not p:
        abort(404)
    return p


def _checked(name):
    return "1" if request.form.get(name) else "0"


def _page_type(name):
    value = request.form.get(name, "")
    return value if value in db.PAGE_TYPES else "standard"


# ---- dashboard --------------------------------------------------------------
@app.route("/")
def dashboard():
    cards = []
    with db.get_db() as conn:
        for p in conn.execute("SELECT * FROM providers ORDER BY name").fetchall():
            n_urls = conn.execute("SELECT COUNT(*) FROM provider_urls WHERE provider_id=? AND enabled=1",
                                  (p["id"],)).fetchone()[0]
            total_urls = conn.execute("SELECT COUNT(*) FROM provider_urls WHERE provider_id=?",
                                      (p["id"],)).fetchone()[0]
            last = conn.execute("SELECT * FROM runs WHERE provider_id=? ORDER BY id DESC LIMIT 1",
                                (p["id"],)).fetchone()
            total = conn.execute("SELECT COUNT(*) FROM runs WHERE provider_id=?", (p["id"],)).fetchone()[0]
            cards.append({"p": p, "urls": n_urls, "total_urls": total_urls, "last": last, "total": total})
        summary = {
            "providers": len(cards),
            "runs": conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0],
            "screenshots": conn.execute("SELECT COUNT(*) FROM screenshots WHERE is_error=0").fetchone()[0],
        }
        recent_runs = conn.execute(
            "SELECT r.*, p.name AS provider_name, p.key AS provider_key "
            "FROM runs r JOIN providers p ON p.id=r.provider_id ORDER BY r.id DESC LIMIT 6"
        ).fetchall()
    return render_template("dashboard.html", cards=cards, summary=summary, recent_runs=recent_runs)


@app.route("/start", methods=["POST"])
def start():
    key = request.form.get("provider", "")
    with db.get_db() as conn:
        provider = _provider_or_404(conn, key)
    options = {}
    chosen = [s for s in ALL_SECTIONS if request.form.get(f"sec_{s}")]
    if chosen and len(chosen) < len(ALL_SECTIONS):
        options["sections"] = chosen
    elif not chosen:
        flash("Pick at least one thing to capture.", "error")
        return redirect(url_for("provider_detail", key=key))
    limit = request.form.get("limit", "").strip()
    if limit.isdigit() and int(limit) > 0:
        options["limit"] = int(limit)
    try:
        run_id = runner.start_run(provider["id"], options)
    except RuntimeError as exc:
        flash(str(exc), "error")
        return redirect(url_for("provider_detail", key=key))
    return redirect(url_for("run_detail", run_id=run_id))


# ---- provider page ----------------------------------------------------------
@app.route("/provider/<key>", methods=["GET", "POST"])
def provider_detail(key):
    with db.get_db() as conn:
        provider = _provider_or_404(conn, key)
        pid = provider["id"]
        if request.method == "POST":
            action = request.form.get("action")
            if action == "save_settings":
                conn.execute("UPDATE providers SET name=?, base_url=? WHERE id=?",
                             (request.form["name"].strip() or provider["name"],
                              request.form["base_url"].strip() or provider["base_url"], pid))
                for k in ("headless", "capture_menu", "capture_banners", "capture_footer"):
                    db.set_setting(conn, pid, k, _checked(k))
                db.set_setting(conn, pid, "browser_channel", request.form.get("browser_channel", ""))
                days = request.form.get("retention_days", "0").strip()
                db.set_setting(conn, pid, "retention_days", days if days.isdigit() else "0")
                flash("Settings saved.", "ok")
            elif action == "save_urls":
                url_ids = request.form.getlist("url_id")
                updated = 0
                skipped_incomplete = False
                for pos, raw_id in enumerate(url_ids, 1):
                    try:
                        uid = int(raw_id)
                    except ValueError:
                        continue
                    name = request.form.get(f"name_{uid}", "").strip()
                    url = request.form.get(f"url_{uid}", "").strip()
                    enabled = 1 if request.form.get(f"enabled_{uid}") else 0
                    acc = 1 if request.form.get(f"accordion_{uid}") else 0
                    sld = 1 if request.form.get(f"slider_{uid}") else 0
                    ptype = _page_type(f"type_{uid}")
                    if name and url:
                        cur = conn.execute(
                            "UPDATE provider_urls SET name=?, url=?, enabled=?, accordion_shots=?, slider_shots=?, "
                            "page_type=?, sort_order=? WHERE id=? AND provider_id=?",
                            (name, url, enabled, acc, sld, ptype, pos, uid, pid),
                        )
                        updated += cur.rowcount
                    else:
                        skipped_incomplete = True

                nxt = conn.execute(
                    "SELECT COALESCE(MAX(sort_order),0) FROM provider_urls WHERE provider_id=?", (pid,)
                ).fetchone()[0]
                added = 0
                for raw_idx in request.form.getlist("new_idx"):
                    name = request.form.get(f"new_name_{raw_idx}", "").strip()
                    url = request.form.get(f"new_url_{raw_idx}", "").strip()
                    enabled = 1 if request.form.get(f"new_enabled_{raw_idx}") else 0
                    acc = 1 if request.form.get(f"new_accordion_{raw_idx}") else 0
                    sld = 1 if request.form.get(f"new_slider_{raw_idx}") else 0
                    ptype = _page_type(f"new_type_{raw_idx}")
                    if not name and not url:
                        continue
                    if not name or not url:
                        skipped_incomplete = True
                        continue
                    nxt += 1
                    conn.execute(
                        "INSERT INTO provider_urls (provider_id, name, url, enabled, sort_order, accordion_shots, "
                        "slider_shots, page_type) VALUES (?,?,?,?,?,?,?,?)",
                        (pid, name, url, enabled, nxt, acc, sld, ptype),
                    )
                    added += 1

                if skipped_incomplete:
                    flash("Rows missing a page name or URL were skipped.", "error")
                else:
                    msg = f"Saved {updated} URL(s)" + (f" and added {added} new URL(s)." if added else ".")
                    flash(msg, "ok")
            elif action == "add_url":
                name, url = request.form["name"].strip(), request.form["url"].strip()
                if name and url:
                    nxt = conn.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM provider_urls WHERE provider_id=?",
                                       (pid,)).fetchone()[0]
                    conn.execute("INSERT INTO provider_urls (provider_id, name, url, sort_order) VALUES (?,?,?,?)",
                                 (pid, name, url, nxt))
                    flash("URL added.", "ok")
                else:
                    flash("Both a page name and a URL are needed.", "error")
            elif action == "save_url":
                conn.execute("UPDATE provider_urls SET name=?, url=?, enabled=? WHERE id=? AND provider_id=?",
                             (request.form["name"].strip(), request.form["url"].strip(),
                              _checked("enabled"), request.form["url_id"], pid))
                flash("URL saved.", "ok")
            elif action == "delete_url":
                conn.execute("DELETE FROM provider_urls WHERE id=? AND provider_id=?", (request.form["url_id"], pid))
                flash("URL deleted.", "ok")
            return redirect(url_for("provider_detail", key=key) + ("#urls" if "url" in (action or "") else "#settings"))
        urls = conn.execute(
            "SELECT * FROM provider_urls WHERE provider_id=? ORDER BY sort_order, id", (pid,)).fetchall()
        settings = db.get_settings(conn, pid)
        runs = conn.execute("SELECT * FROM runs WHERE provider_id=? ORDER BY id DESC LIMIT 20", (pid,)).fetchall()
        total_runs = conn.execute("SELECT COUNT(*) FROM runs WHERE provider_id=?", (pid,)).fetchone()[0]
        total_shots = conn.execute(
            "SELECT COUNT(*) FROM screenshots s JOIN runs r ON r.id=s.run_id "
            "WHERE r.provider_id=? AND s.is_error=0", (pid,)).fetchone()[0]
        active = conn.execute(
            "SELECT id FROM runs WHERE provider_id=? AND status IN ('queued','running')", (pid,)).fetchone()
        latest_shot_run = conn.execute(
            "SELECT r.* FROM runs r WHERE r.provider_id=? "
            "AND EXISTS (SELECT 1 FROM screenshots s WHERE s.run_id=r.id) "
            "ORDER BY r.id DESC LIMIT 1", (pid,)).fetchone()
        latest_shots = []
        if latest_shot_run:
            latest_shots = conn.execute(
                "SELECT * FROM screenshots WHERE run_id=? AND filename != '' ORDER BY seq LIMIT 12",
                (latest_shot_run["id"],)).fetchall()
    return render_template("provider.html", provider=provider, urls=urls, s=settings, runs=runs, active=active,
                           total_runs=total_runs, total_shots=total_shots,
                           latest_shot_run=latest_shot_run, latest_shots=latest_shots,
                           sections=ALL_SECTIONS, section_labels=SECTION_LABELS)


@app.route("/provider/<key>/urls/reorder", methods=["POST"])
def reorder_urls(key):
    data = request.get_json(silent=True) or {}
    raw_order = data.get("order")
    if not isinstance(raw_order, list):
        return jsonify(ok=False, error="Expected 'order' list."), 400
    with db.get_db() as conn:
        provider = _provider_or_404(conn, key)
        pid = provider["id"]
        existing_ids = [r[0] for r in conn.execute(
            "SELECT id FROM provider_urls WHERE provider_id=? ORDER BY sort_order, id", (pid,)
        ).fetchall()]
        existing_set = set(existing_ids)
        ordered, seen = [], set()
        for item in raw_order:
            try:
                uid = int(item)
            except (TypeError, ValueError):
                continue
            if uid in existing_set and uid not in seen:
                ordered.append(uid)
                seen.add(uid)
        for uid in existing_ids:
            if uid not in seen:
                ordered.append(uid)
        for pos, uid in enumerate(ordered, 1):
            conn.execute("UPDATE provider_urls SET sort_order=? WHERE id=? AND provider_id=?", (pos, uid, pid))
    return jsonify(ok=True, order=ordered)


def _parse_pagination():
    per_page = request.args.get("per_page", 50, type=int)
    if per_page not in (50, 100):
        per_page = 50
    page = max(1, request.args.get("page", 1, type=int))
    return per_page, page


def _query_paginated_shots(conn, base_joins, base_where, base_params, section, q, per_page, page, select_cols, order_sql):
    """Query section breakdown counts and one paginated slice of screenshots."""
    where = list(base_where) + ["s.filename != ''"]  # failures recorded without a picture
    params = list(base_params)
    if q:
        like = f"%{q}%"
        where.append("(COALESCE(s.label,'') LIKE ? OR s.filename LIKE ? OR COALESCE(s.url,'') LIKE ?)")
        params.extend([like, like, like])

    where_sql = " AND ".join(where)
    sec_rows = conn.execute(
        f"SELECT COALESCE(s.section, 'other') AS sec, COUNT(*) AS cnt, COALESCE(SUM(s.is_error), 0) AS err_cnt "
        f"{base_joins} WHERE {where_sql} GROUP BY COALESCE(s.section, 'other')",
        params,
    ).fetchall()
    section_counts = {r["sec"]: r["cnt"] for r in sec_rows}
    all_count = sum(r["cnt"] for r in sec_rows)
    error_count = sum(r["err_cnt"] for r in sec_rows)

    shot_where = list(where)
    shot_params = list(params)
    if section == "errors":
        shot_where.append("s.is_error=1")
        total_count = error_count
    elif section:
        shot_where.append("s.section=?")
        shot_params.append(section)
        total_count = section_counts.get(section, 0)
    else:
        total_count = all_count

    total_pages = max(1, (total_count + per_page - 1) // per_page)
    page = min(page, total_pages)
    offset = (page - 1) * per_page

    shot_where_sql = " AND ".join(shot_where)
    shots = conn.execute(
        f"SELECT {select_cols} {base_joins} WHERE {shot_where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
        shot_params + [per_page, offset],
    ).fetchall()

    return {
        "shots": shots,
        "section_counts": section_counts,
        "all_count": all_count,
        "error_count": error_count,
        "total_count": total_count,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages,
    }


# ---- gallery ----------------------------------------------------------------
@app.route("/gallery")
def gallery():
    provider_key = request.args.get("provider", "").strip()
    run_id = request.args.get("run_id", type=int)
    section = request.args.get("section", "").strip()
    q = request.args.get("q", "").strip()
    per_page, page = _parse_pagination()

    with db.get_db() as conn:
        providers = conn.execute("SELECT id, key, name FROM providers ORDER BY name").fetchall()

        run_sql = (
            "SELECT r.id, r.started_at, r.folder, r.status, r.screenshot_count, r.error_count, "
            "p.key AS provider_key, p.name AS provider_name "
            "FROM runs r JOIN providers p ON p.id=r.provider_id "
            "WHERE EXISTS (SELECT 1 FROM screenshots s WHERE s.run_id=r.id)"
        )
        run_params = []
        if provider_key:
            run_sql += " AND p.key=?"
            run_params.append(provider_key)
        run_sql += " ORDER BY r.id DESC LIMIT 100"
        available_runs = conn.execute(run_sql, run_params).fetchall()

        base_joins = (
            "FROM screenshots s "
            "JOIN runs r ON r.id=s.run_id "
            "JOIN providers p ON p.id=r.provider_id "
        )
        base_where = ["r.folder IS NOT NULL", "r.folder != ''"]
        base_params = []
        if provider_key:
            base_where.append("p.key=?")
            base_params.append(provider_key)
        if run_id:
            base_where.append("s.run_id=?")
            base_params.append(run_id)

        pg = _query_paginated_shots(
            conn,
            base_joins=base_joins,
            base_where=base_where,
            base_params=base_params,
            section=section,
            q=q,
            per_page=per_page,
            page=page,
            select_cols="s.*, r.folder, r.started_at, p.key AS provider_key, p.name AS provider_name",
            order_sql="s.run_id DESC, s.seq ASC",
        )

    return render_template(
        "gallery.html",
        providers=providers,
        available_runs=available_runs,
        selected_provider=provider_key,
        selected_run_id=run_id,
        selected_section=section,
        search_query=q,
        sections=ALL_SECTIONS,
        **pg,
    )


# ---- runs -------------------------------------------------------------------
@app.route("/runs")
def runs():
    with db.get_db() as conn:
        rows = conn.execute(
            "SELECT r.*, p.name AS provider_name, p.key AS provider_key "
            "FROM runs r JOIN providers p ON p.id=r.provider_id "
            "ORDER BY r.id DESC LIMIT 200").fetchall()
        stats = {
            "total": conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0],
            "done": conn.execute("SELECT COUNT(*) FROM runs WHERE status='done'").fetchone()[0],
            "issues": conn.execute("SELECT COUNT(*) FROM runs WHERE status IN ('partial','failed','site_unavailable')").fetchone()[0],
            "screenshots": conn.execute("SELECT COUNT(*) FROM screenshots WHERE is_error=0").fetchone()[0],
        }
    return render_template("runs.html", runs=rows, stats=stats)


@app.route("/runs/<int:run_id>")
def run_detail(run_id):
    section = request.args.get("section", "").strip()
    q = request.args.get("q", "").strip()
    per_page, page = _parse_pagination()

    with db.get_db() as conn:
        run = conn.execute(
            "SELECT r.*, p.name AS provider_name, p.key AS provider_key FROM runs r "
            "JOIN providers p ON p.id=r.provider_id WHERE r.id=?", (run_id,)).fetchone()
        if not run:
            abort(404)
        max_seq = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM screenshots WHERE run_id=?", (run_id,)
        ).fetchone()[0]
        failed_steps = [dict(r) for r in conn.execute(
            "SELECT id, label, section FROM screenshots WHERE run_id=? AND is_error=1 ORDER BY seq", (run_id,))]
        pg = _query_paginated_shots(
            conn,
            base_joins="FROM screenshots s",
            base_where=["s.run_id=?"],
            base_params=[run_id],
            section=section,
            q=q,
            per_page=per_page,
            page=page,
            select_cols="s.*",
            order_sql="s.seq ASC",
        )
    return render_template(
        "run.html",
        run=run,
        options=json.loads(run["options"] or "{}"),
        selected_section=section,
        search_query=q,
        sections=ALL_SECTIONS,
        max_seq=max_seq,
        failed_steps=failed_steps,
        **pg,
    )


# which product-page step a failed screenshot section belongs to
_STEP_FOR_SECTION = {"basket": ["basket"], "offers": ["offers"], "products": ["prices"], "upfront": ["prices"]}


@app.route("/runs/<int:run_id>/retry", methods=["POST"])
def retry_step(run_id):
    """Redo only the step that failed (one page, one step) inside the same run."""
    shot_id = request.form.get("shot_id", type=int)
    with db.get_db() as conn:
        shot = conn.execute(
            "SELECT s.section, s.url, s.label, r.provider_id FROM screenshots s JOIN runs r ON r.id=s.run_id "
            "WHERE s.id=? AND s.run_id=? AND s.is_error=1", (shot_id, run_id)).fetchone()
        if not shot:
            abort(404)
        prov = conn.execute("SELECT key FROM providers WHERE id=?", (shot["provider_id"],)).fetchone()
        row = conn.execute("SELECT name, page_type FROM provider_urls WHERE provider_id=? AND url=? ORDER BY id LIMIT 1",
                           (shot["provider_id"], shot["url"])).fetchone()
    section = shot["section"]
    if row and row["page_type"] in ("sim_only", "payg"):
        # SIM only and PAYG error labels end with their step id, e.g. "[12m-family]" or "[offers]"; without one the page is redone
        step = re.search(r"\[([\w-]+)\]$", shot["label"] or "")
        options = {"sections": ["urls"], "pages": [row["name"]]}
        if step:
            options["steps"] = [step.group(1)]
    elif row and section in _STEP_FOR_SECTION:
        options = {"sections": ["urls"], "pages": [row["name"]], "steps": _STEP_FOR_SECTION[section]}
    elif row and section == "urls":
        options = {"sections": ["urls"], "pages": [row["name"]]}
    elif section in ALL_SECTIONS and section != "urls":
        options = {"sections": [section]}
    else:
        flash("This step cannot be retried on its own; start the page again from the provider page.", "error")
        return redirect(url_for("run_detail", run_id=run_id))
    try:
        # carries on inside this same run: same folder, the new screenshots are added to it
        runner.resume_run(run_id, options, drop_shot_id=shot_id)
    except RuntimeError as exc:
        flash(str(exc), "error")
    return redirect(url_for("run_detail", run_id=run_id))


@app.route("/runs/<int:run_id>/status.json")
def run_status(run_id):
    with db.get_db() as conn:
        run = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not run:
            abort(404)
        last = request.args.get("after", 0, type=int)
        shots = conn.execute(
            "SELECT seq, filename, label, section, url, is_error FROM screenshots "
            "WHERE run_id=? AND seq>? AND filename != '' ORDER BY seq",
            (run_id, last)).fetchall()
    return jsonify(status=run["status"], status_label=STATUS_LABELS.get(run["status"], run["status"]),
                   screenshot_count=run["screenshot_count"], error_count=run["error_count"],
                   log=run["log"], shots=[dict(s) for s in shots],
                   finished=run["status"] not in ("queued", "running"))


@app.route("/runs/<int:run_id>/cancel", methods=["POST"])
def run_cancel(run_id):
    if runner.cancel_run(run_id):
        flash("Cancelling after the current step.", "ok")
    else:
        flash("That run is not active in this app session.", "error")
    return redirect(url_for("run_detail", run_id=run_id))


def _safe_next(fallback):
    nxt = request.form.get("next", "")
    if nxt.startswith("/") and not nxt.startswith("//"):
        return nxt
    return fallback


@app.route("/runs/<int:run_id>/delete", methods=["POST"])
def run_delete(run_id):
    try:
        with db.get_db() as conn:
            runner.delete_run_and_folder(conn, run_id)
        flash(f"Run #{run_id} and its screenshots were deleted.", "ok")
    except RuntimeError as exc:
        flash(str(exc), "error")
    return redirect(_safe_next(url_for("runs")))


@app.route("/runs/delete-selected", methods=["POST"])
def runs_delete_selected():
    run_ids = []
    for raw in request.form.getlist("run_id"):
        try:
            run_ids.append(int(raw))
        except ValueError:
            continue
    if not run_ids:
        flash("Select at least one finished run to delete.", "error")
        return redirect(_safe_next(url_for("runs")))
    deleted = 0
    skipped = 0
    with db.get_db() as conn:
        for rid in run_ids:
            try:
                if conn.execute("SELECT 1 FROM runs WHERE id=?", (rid,)).fetchone():
                    runner.delete_run_and_folder(conn, rid)
                    deleted += 1
            except RuntimeError:
                skipped += 1
    if deleted:
        msg = f"Deleted {deleted} run(s) and their screenshots."
        if skipped:
            msg += f" Skipped {skipped} active run(s)."
        flash(msg, "ok")
    elif skipped:
        flash("Cancel active runs before deleting them.", "error")
    return redirect(_safe_next(url_for("runs")))


@app.route("/runs/cleanup", methods=["POST"])
def runs_cleanup():
    days = request.form.get("days", "0")
    days = int(days) if days.isdigit() else 0
    if days <= 0:
        flash("Enter a number of days above 0.", "error")
    else:
        with db.get_db() as conn:
            n = runner.cleanup_old_runs(conn, days)
        flash(f"Deleted {n} run(s) older than {days} days.", "ok")
    return redirect(url_for("runs"))


@app.route("/runs/<int:run_id>/open-folder", methods=["POST"])
def open_folder(run_id):
    with db.get_db() as conn:
        run = conn.execute("SELECT folder FROM runs WHERE id=?", (run_id,)).fetchone()
    if not run or not run["folder"]:
        abort(404)
    path = os.path.join(db.SCREENSHOT_DIR, *run["folder"].split("/"))
    if os.path.isdir(path):
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa: S606 - local tool, path built from our own folder
        else:
            subprocess.Popen(["xdg-open", path])
    return redirect(url_for("run_detail", run_id=run_id))


@app.route("/shots/<path:rel>")
def serve_shot(rel):
    # send_from_directory refuses paths that escape the screenshots folder
    return send_from_directory(db.SCREENSHOT_DIR, rel)


if __name__ == "__main__":
    db.init_db()
    app.run(host="127.0.0.1", port=5055, debug=False, threaded=True)
