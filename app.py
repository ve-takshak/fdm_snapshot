"""Flask UI: choose a provider, edit its URLs and settings, start a capture, browse results."""
import json
import os
import re
import tempfile
import zipfile

from flask import (Flask, Response, abort, flash, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, url_for)

import config_files
import db
import progress
import runner
import thumbs
import updater
import url_list
from providers import get_provider
from providers.common import ALL_SECTIONS
from providers.tapo import sheets

app = Flask(__name__)
app.secret_key = "snapshoting-local-tool"

SECTION_LABELS = {
    "homepage": "Homepage (full page)",
    "banners": "Sliding banners",
    "menu": "Menus and dropdowns",
    "urls": "URL list",
}
SECTION_SHORT = {
    "tplink": "TP-Link site",
    "homepage": "Homepage",
    "banners": "Banners",
    "menu": "Menus",
    "footer": "Footer",
    "urls": "URLs",
}
STATUS_LABELS = {
    "queued": "Queued", "running": "Running", "done": "Done", "partial": "Partial",
    "failed": "Failed", "cancelled": "Cancelled", "site_unavailable": "Site unavailable", "paused": "Paused",
}
PER_PAGE_OPTIONS = (120, 180, 240)
DEFAULT_PER_PAGE = PER_PAGE_OPTIONS[0]


app.add_template_filter(db.local_time, "local_time")
app.add_template_filter(db.local_log, "local_log")


def state_of(run):
    """The status to show for a run: "paused" while a running run is paused."""
    try:
        if run["status"] == "running" and run["paused"]:
            return "paused"
    except (KeyError, IndexError):
        pass
    return run["status"]


@app.context_processor
def inject():
    return {
        "state_of": state_of,
        "STATUS_LABELS": STATUS_LABELS,
        "SECTION_LABELS": SECTION_LABELS,
        "SECTION_SHORT": SECTION_SHORT,
        "PAGE_TYPES": db.PAGE_TYPES,
        "CHECK_TYPES": db.CHECK_TYPES,
        "PER_PAGE_OPTIONS": PER_PAGE_OPTIONS,
        "DEFAULT_PER_PAGE": DEFAULT_PER_PAGE,
    }


def _provider_or_404(conn, key):
    p = conn.execute("SELECT * FROM providers WHERE key=?", (key,)).fetchone()
    if not p:
        abort(404)
    return p


def _profile_arg():
    """The URL list the page is showing (?list=...)."""
    profile = request.args.get("list", db.DEFAULT_PROFILE)
    return profile if profile in db.PROFILES else db.DEFAULT_PROFILE


def _checked(name):
    return "1" if request.form.get(name) else "0"


@app.before_request
def load_pulled_config():
    """A git pull while the app is open: load the new files first, so a save cannot write old data over them."""
    if request.method != "POST" or request.endpoint not in ("settings", "provider_detail", "save_urls", "import_urls"):
        return None
    key = (request.view_args or {}).get("key")
    name = f"providers/{key}.json" if key else config_files.APP
    loaded = []
    with db.get_db() as conn:
        config_files.sync(conn, loaded)
    if name not in loaded:
        return None
    message = f"config/{name} was changed outside the app (a git pull?). The new version is loaded: check it, then save again."
    flash(message, "error")
    if request.endpoint == "save_urls":
        return jsonify(ok=False, error=message), 409
    if request.endpoint == "settings":
        return redirect(url_for("settings"))
    return redirect(url_for("provider_detail", key=key))


@app.errorhandler(config_files.ConfigFileError)
def config_file_error(exc):
    if request.endpoint == "save_urls":
        return jsonify(ok=False, error=str(exc)), 400
    flash(str(exc), "error")
    return redirect(request.referrer or url_for("dashboard"))


# ---- settings shared by every provider -------------------------------------
@app.route("/settings", methods=["GET", "POST"])
def settings():
    with db.get_db() as conn:
        if request.method == "POST":
            db.set_browser_count(conn, request.form.get("browsers", ""))
            config_files.save_app(conn)
            flash(f"Saved: {db.get_browser_count(conn)} browser(s) per run.", "ok")
            return redirect(url_for("settings"))
        browsers = db.get_browser_count(conn)
    return render_template("settings.html", browsers=browsers, browsers_min=db.BROWSERS_MIN,
                           browsers_max=db.BROWSERS_MAX, browsers_default=db.BROWSERS_DEFAULT,
                           thumb_status=thumbs.get_status(), version=updater.version())


@app.route("/settings/update", methods=["POST"])
def settings_update():
    with db.get_db() as conn:
        active = conn.execute("SELECT id FROM runs WHERE status IN ('queued','running')").fetchone()
    if active:
        flash(f"Run #{active['id']} is still going (or paused). Update after it has finished.", "error")
    else:
        try:
            flash(updater.update(), "ok")
        except updater.UpdateError as exc:
            flash(str(exc), "error")
    return redirect(url_for("settings"))


@app.route("/settings/thumbs/start", methods=["POST"])
def settings_thumbs_start():
    started = thumbs.start_job()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(started=started, **thumbs.get_status())
    flash("Thumbnail generation started in the background." if started
          else "Thumbnail generation is already running.", "ok")
    return redirect(url_for("settings"))


@app.route("/settings/thumbs/status.json")
def settings_thumbs_status():
    return jsonify(thumbs.get_status())


def _load_provider_cards(conn):
    cards = []
    for p in conn.execute("SELECT * FROM providers ORDER BY name").fetchall():
        n_urls = len(db.get_urls(conn, p["id"], enabled_only=True, profile=db.DEFAULT_PROFILE))
        total_urls = len(db.get_urls(conn, p["id"], profile=db.DEFAULT_PROFILE))
        last = conn.execute("SELECT * FROM runs WHERE provider_id=? ORDER BY id DESC LIMIT 1",
                            (p["id"],)).fetchone()
        total = conn.execute("SELECT COUNT(*) FROM runs WHERE provider_id=?", (p["id"],)).fetchone()[0]
        cards.append({"p": p, "urls": n_urls, "total_urls": total_urls, "last": last, "total": total})
    return cards


def _sort_cards_recent(cards):
    return sorted(
        cards,
        key=lambda c: (1 if c["last"] else 0, c["last"]["started_at"] if c["last"] else "", c["last"]["id"] if c["last"] else 0),
        reverse=True,
    )


# ---- dashboard & providers --------------------------------------------------
@app.route("/")
def dashboard():
    with db.get_db() as conn:
        all_cards = _load_provider_cards(conn)
        recent_cards = _sort_cards_recent(all_cards)[:4]
        summary = {
            "providers": len(all_cards),
            "runs": conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0],
            "screenshots": conn.execute("SELECT COUNT(*) FROM screenshots WHERE is_error=0").fetchone()[0],
        }
        recent_runs = conn.execute(
            "SELECT r.*, p.name AS provider_name, p.key AS provider_key "
            "FROM runs r JOIN providers p ON p.id=r.provider_id ORDER BY r.id DESC LIMIT 6"
        ).fetchall()
    return render_template("dashboard.html", cards=recent_cards, summary=summary, recent_runs=recent_runs)


@app.route("/providers")
def providers_list():
    sort = request.args.get("sort", "name")
    if sort not in ("name", "recent"):
        sort = "name"
    with db.get_db() as conn:
        cards = _load_provider_cards(conn)
        if sort == "recent":
            cards = _sort_cards_recent(cards)
    return render_template("providers.html", cards=cards, sort=sort)


@app.route("/start", methods=["POST"])
def start():
    key = request.form.get("provider", "")
    with db.get_db() as conn:
        provider = _provider_or_404(conn, key)
    profile = request.form.get("list", db.DEFAULT_PROFILE)
    if profile not in db.PROFILES and profile != db.ALL_PROFILES:
        abort(400)
    options = {"profile": profile}
    chosen = [s for s in ALL_SECTIONS if request.form.get(f"sec_{s}")]
    if chosen and len(chosen) < len(ALL_SECTIONS):
        options["sections"] = chosen
    elif not chosen:
        flash("Pick at least one thing to capture.", "error")
        return redirect(url_for("provider_detail", key=key))
    browsers = request.form.get("browsers", "").strip()
    if browsers:  # this run only; the Settings page value is not changed
        options["browsers"] = db.clean_browser_count(browsers)
    try:
        run_id = runner.start_run(provider["id"], options, name=request.form.get("run_name", ""))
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
                for k in ("headless", "capture_menu", "capture_banners"):
                    db.set_setting(conn, pid, k, _checked(k))
                db.set_setting(conn, pid, "browser_channel", request.form.get("browser_channel", ""))
                if getattr(get_provider(key), "product_export", False):
                    db.set_setting(conn, pid, "export_products", _checked("export_products"))
                    db.set_setting(conn, pid, "export_campaign", request.form.get("export_campaign", "").strip()[:300])
                if getattr(get_provider(key), "own_browser", False):
                    db.set_setting(conn, pid, "own_browser_url", request.form.get("own_browser_url", "").strip()[:200])
                if getattr(get_provider(key), "sheet_lookup", False):
                    db.set_setting(conn, pid, "tplink_lookup", _checked("tplink_lookup"))
                    db.set_setting(conn, pid, "tplink_url",
                                   request.form.get("tplink_url", "").strip()[:300] or db.DEFAULT_SETTINGS["tplink_url"])
                days = request.form.get("retention_days", "0").strip()
                db.set_setting(conn, pid, "retention_days", days if days.isdigit() else "0")
                config_files.save_provider(conn, pid)
                flash("Settings saved.", "ok")
            return redirect(url_for("provider_detail", key=key) + "#settings")
        db.ensure_profiles(conn, pid)  # every list exists, with a group to add rows to
        profile = _profile_arg()
        urls = db.get_urls(conn, pid, profile=profile)
        groups = [dict(g, urls=[u for u in urls if u["group_id"] == g["id"]]) for g in conn.execute(
            "SELECT * FROM url_groups WHERE provider_id=? AND profile=? ORDER BY sort_order, id", (pid, profile))]
        profile_counts = {p: len(db.get_urls(conn, pid, enabled_only=True, profile=p)) for p in db.PROFILES}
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
    impl = get_provider(key)
    with db.get_db() as conn2:
        default_browsers = db.get_browser_count(conn2)
    return render_template("provider.html", profile=profile, profiles=db.PROFILES, profile_counts=profile_counts,
                           browsers_default_now=default_browsers, browsers_min=db.BROWSERS_MIN,
                           browsers_max=db.BROWSERS_MAX, provider=provider, urls=urls, groups=groups, s=settings, runs=runs, active=active,
                           PAGE_TYPES=db.page_types(key), product_options=impl.product_options,
                           product_export=getattr(impl, "product_export", False),
                           campaign_label=getattr(impl, "campaign_label", "Text in front of the Promotion column of that CSV"),
                           sheet_lookup=getattr(impl, "sheet_lookup", False),
                           own_browser=getattr(impl, "own_browser", False),
                           total_runs=total_runs, total_shots=total_shots,
                           latest_shot_run=latest_shot_run, latest_shots=latest_shots,
                           sections=impl.sections or ALL_SECTIONS, section_labels=SECTION_LABELS)


@app.route("/provider/<key>/urls/save", methods=["POST"])
def save_urls(key):
    """The Save button of the URL list: groups, rows, their order and deletions, all at once."""
    try:
        with db.get_db() as conn:  # not committed if anything is rejected
            pid = _provider_or_404(conn, key)["id"]
            url_list.save_layout(conn, pid, request.get_json(silent=True), _profile_arg())
            config_files.save_provider(conn, pid)
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    flash("URL list saved.", "ok")
    return jsonify(ok=True)


@app.route("/provider/<key>/groups/<int:group_id>/import", methods=["POST"])
def import_urls(key, group_id):
    upload = request.files.get("file")
    profile = db.DEFAULT_PROFILE
    try:
        with db.get_db() as conn:
            pid = _provider_or_404(conn, key)["id"]
            group = conn.execute("SELECT name, profile FROM url_groups WHERE id=? AND provider_id=?",
                                 (group_id, pid)).fetchone()
            if not group:
                abort(404)
            profile = group["profile"]
            if not upload or not upload.filename:
                raise ValueError("Choose a CSV or Excel file first.")
            rows, repeated = url_list.parse_file(upload.filename, upload.read(), key)
            replace = request.form.get("mode") == "replace"
            added, existing = url_list.import_rows(conn, pid, group_id, rows, replace)
            config_files.save_provider(conn, pid)
        msg = f'{"Replaced" if replace else "Added to"} "{group["name"]}": {added} URL(s) imported.'
        if repeated + existing:
            msg += f" {repeated + existing} duplicate row(s) skipped."
        flash(msg, "ok")
    except ValueError as exc:
        flash(f"Nothing was imported. {exc}", "error")
    return redirect(url_for("provider_detail", key=key, list=profile) + "#urls")


@app.route("/provider/<key>/urls/sample.csv")
def sample_csv(key):
    with db.get_db() as conn:
        _provider_or_404(conn, key)
    return Response(url_list.sample_csv(key), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={key}-urls-sample.csv"})


def _parse_pagination():
    per_page = request.args.get("per_page", DEFAULT_PER_PAGE, type=int)
    if per_page not in PER_PAGE_OPTIONS:
        per_page = DEFAULT_PER_PAGE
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
            "SELECT r.id, r.name, r.started_at, r.folder, r.status, r.screenshot_count, r.error_count, "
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
        last_id = conn.execute(
            "SELECT COALESCE(MAX(id), 0) FROM screenshots WHERE run_id=?", (run_id,)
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
    has_products_csv = bool(run["folder"]) and os.path.isfile(
        os.path.join(db.SCREENSHOT_DIR, *run["folder"].split("/"), "products.csv"))
    return render_template(
        "run.html",
        has_products_csv=has_products_csv,
        sheet=_sheet_view(run) if has_products_csv else None,
        run=run,
        progress=progress.view(run["progress"]) if run["status"] in ("queued", "running") else None,
        options=json.loads(run["options"] or "{}"),
        selected_section=section,
        search_query=q,
        # the "TP-Link site" tab only exists for providers that look products up there (Tapo)
        sections=ALL_SECTIONS + (["tplink"] if getattr(get_provider(run["provider_key"]), "sheet_lookup", False) else []),
        last_id=last_id,
        failed_steps=failed_steps,
        **pg,
    )


# which product-page step a failed screenshot section belongs to
_STEP_FOR_SECTION = {"basket": ["basket"], "offers": ["offers"], "products": ["prices"], "upfront": ["prices"],
                     "contract": ["full"]}


@app.route("/runs/<int:run_id>/retry", methods=["POST"])
def retry_step(run_id):
    """Redo only the step that failed (one page, one step) inside the same run."""
    shot_id = request.form.get("shot_id", type=int)
    with db.get_db() as conn:
        shot = conn.execute(
            "SELECT s.section, s.url, s.label, r.provider_id, r.folder, r.options FROM screenshots s JOIN runs r ON r.id=s.run_id "
            "WHERE s.id=? AND s.run_id=? AND s.is_error=1", (shot_id, run_id)).fetchone()
        if not shot:
            abort(404)
        prov = conn.execute("SELECT key, base_url FROM providers WHERE id=?", (shot["provider_id"],)).fetchone()
        # the URL list this run was started with
        profile = json.loads(shot["options"] or "{}").get("profile") or db.DEFAULT_PROFILE
        all_urls = db.get_urls(conn, shot["provider_id"], profile=None if profile == db.ALL_PROFILES else profile)
        rows = sorted((u for u in all_urls if u["url"] == shot["url"]), key=lambda u: u["id"])
    # one URL can be listed several times (other colour / storage): the error label starts with the page name
    named = [r for r in rows if (shot["label"] or "").startswith(r["name"])]
    row = max(named, key=lambda r: len(r["name"])) if named else (rows[0] if rows else None)
    section = shot["section"]
    home = next((u["name"] for u in all_urls
                 if u["url"].split("#")[0].rstrip("/").lower() == prov["base_url"].split("#")[0].rstrip("/").lower()), None)
    if section == "menu" and home:
        # menus are captured with the homepage row of the URL list
        options = {"sections": ["urls"], "pages": [home], "steps": ["menu"]}
    elif row and row["page_type"] in ("sim_only", "payg"):
        # SIM only and PAYG error labels end with their step id, e.g. "[12m-family]" or "[offers]"; without one the page is redone
        step = re.search(r"\[([\w-]+)\]$", shot["label"] or "")
        options = {"sections": ["urls"], "pages": [row["name"]]}
        if step:
            options["steps"] = [step.group(1)]
    elif section == "tplink":
        # a product looked up on tp-link.com: the products of the last lookup were kept with the run
        items = _lookup_items(shot["folder"])
        item = max((i for i in items if (shot["label"] or "").startswith(i[sheets.SKU])),
                   key=lambda i: len(i[sheets.SKU]), default=None)
        if not item:
            flash("This product is not in the last lookup any more; start the lookup again from the Products Sheet tab.", "error")
            return redirect(url_for("run_detail", run_id=run_id))
        options = {"tplink_items": [item]}
    elif row and section in _STEP_FOR_SECTION:
        options = {"sections": ["urls"], "pages": [row["name"]], "steps": _STEP_FOR_SECTION[section]}
    elif row and section == "urls":
        options = {"sections": ["urls"], "pages": [row["name"]]}
    elif not row and section == "urls" and "/products/" in (shot["url"] or ""):
        # a product page the run found by itself inside a collection: it is not in the URL list
        options = {"sections": ["urls"], "only_urls": [shot["url"]]}
    elif section in ("homepage", "banners") and home:
        options = {"sections": ["urls"], "pages": [home]}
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
            "SELECT id, seq, filename, label, section, url, is_error FROM screenshots "
            "WHERE run_id=? AND id>? AND filename != '' ORDER BY id",
            (run_id, last)).fetchall()
        # numbers change while several browsers work: send them all so the page can re-sort
        seqs = {r["id"]: r["seq"] for r in conn.execute(
            "SELECT id, seq FROM screenshots WHERE run_id=? AND filename != ''", (run_id,))}
    state = state_of(run)
    return jsonify(status=state, status_label=STATUS_LABELS.get(state, state), paused=state == "paused",
                   screenshot_count=run["screenshot_count"], error_count=run["error_count"],
                   log=db.local_log(run["log"]), shots=[dict(s) for s in shots], seqs=seqs,
                   progress=progress.view(run["progress"]),
                   finished=run["status"] not in ("queued", "running"))


def _run_dir(folder):
    return os.path.join(db.SCREENSHOT_DIR, *folder.split("/"))


def _read_sheet(path):
    """The rows of a sheet file of a run, or [] when there is none (or nothing usable in it)."""
    try:
        with open(path, "rb") as f:
            return sheets.read_rows(f.read(), path)
    except (OSError, sheets.SheetError):
        return []


def _lookup_items(folder):
    try:
        with open(os.path.join(_run_dir(folder), sheets.ITEMS_FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _runs_with_sheet(run):
    """The provider's other finished runs that have a products sheet, newest first (to compare with)."""
    with db.get_db() as conn:
        rows = conn.execute(
            "SELECT id, run_date, folder FROM runs WHERE provider_id=? AND id!=? AND folder IS NOT NULL AND folder!='' "
            "AND status NOT IN ('queued','running') ORDER BY id DESC", (run["provider_id"], run["id"])).fetchall()
    found = []
    for r in rows:
        count = len(_read_sheet(os.path.join(_run_dir(r["folder"]), "products.csv")))
        if count:
            found.append({"id": r["id"], "date": r["run_date"], "count": count, "folder": r["folder"]})
        if len(found) == 60:
            break
    return found


def _sheet_view(run):
    """What the Products Sheet tab shows: today's rows and, when an older sheet was uploaded, the comparison."""
    folder = _run_dir(run["folder"])
    impl = get_provider(run["provider_key"])
    view = {"rows": _read_sheet(os.path.join(folder, "products.csv")), "lookup": getattr(impl, "sheet_lookup", False),
            "compare": None, "found": {}, "found_count": 0, "lookup_on": False}
    if not view["lookup"]:
        return view
    with db.get_db() as conn:
        settings = db.get_settings(conn, run["provider_id"])
    view["lookup_on"] = settings.get("tplink_lookup") not in ("0", "")
    view["runs"] = _runs_with_sheet(run)
    # offered first: the newest run before this one
    view["default_run"] = next((r["id"] for r in view["runs"] if r["id"] < run["id"]), None)
    found = _read_sheet(os.path.join(folder, sheets.LOOKUP_FILE))
    view["found"] = {sheets.key(r[sheets.SKU]): r for r in found}
    view["found_count"] = len(found)
    # the rows a lookup added to the sheet are not what the Tapo store showed: they do not count as "in this run"
    from_store = [r for r in view["rows"] if sheets.key(r[sheets.SKU]) not in view["found"]]
    try:
        with open(os.path.join(folder, sheets.OLD_NAME_FILE), encoding="utf-8") as f:
            view["old_name"] = f.read().strip()
    except OSError:
        view["old_name"] = ""
    old = _read_sheet(os.path.join(folder, sheets.OLD_FILE))
    if old:
        view["compare"] = sheets.compare(from_store, old)
        view["compare"]["waiting"] = [r for r in view["compare"]["to_check"]
                                      if sheets.key(r[sheets.SKU]) not in view["found"]]
    return view


def _sheet_run(run_id):
    """The run and its folder, for a provider that can compare sheets (404 otherwise)."""
    with db.get_db() as conn:
        run = conn.execute("SELECT r.*, p.key AS provider_key FROM runs r JOIN providers p ON p.id=r.provider_id "
                           "WHERE r.id=?", (run_id,)).fetchone()
    if not run or not run["folder"] or not getattr(get_provider(run["provider_key"]), "sheet_lookup", False):
        abort(404)
    return run, _run_dir(run["folder"])


@app.route("/runs/<int:run_id>/sheet/compare", methods=["POST"])
def sheet_compare(run_id):
    """Compare this run's sheet with an older one: the sheet of another run, or an uploaded file."""
    run, folder = _sheet_run(run_id)
    back = url_for("run_detail", run_id=run_id) + "#sheet"
    upload = request.files.get("sheet")
    from_run = request.form.get("from_run", type=int)
    if from_run:
        other = next((r for r in _runs_with_sheet(run) if r["id"] == from_run), None)
        if not other:
            flash(f"Run #{from_run} has no sheet of this provider to compare with.", "error")
            return redirect(back)
        source, name = os.path.join(_run_dir(other["folder"]), "products.csv"), "products.csv"
        label = f"the sheet of run #{from_run} ({other['date']})"
    elif upload and upload.filename:
        source, name, label = None, upload.filename, upload.filename[:200]
    else:
        flash("Select a run, or choose the older sheet (.csv or .xlsx) first.", "error")
        return redirect(back)
    try:
        if source:
            with open(source, "rb") as f:
                content = f.read()
        else:
            content = upload.read(5_000_001)
            if len(content) > 5_000_000:
                raise sheets.SheetError("This file is too big (5 MB at most).")
        rows = sheets.read_rows(content, name)
    except sheets.SheetError as exc:
        flash(str(exc), "error")
        return redirect(back)
    with open(os.path.join(folder, sheets.OLD_FILE), "wb") as f:
        f.write(sheets.write_csv(rows))
    with open(os.path.join(folder, sheets.OLD_NAME_FILE), "w", encoding="utf-8") as f:
        f.write(label)
    flash(f"Compared with {label}: {len(rows)} rows read.", "ok")
    return redirect(back)


@app.route("/runs/<int:run_id>/sheet/remove", methods=["POST"])
def sheet_remove(run_id):
    """Forget the uploaded older sheet (what was already looked up on tp-link.com stays)."""
    run, folder = _sheet_run(run_id)
    for name in (sheets.OLD_FILE, sheets.OLD_NAME_FILE):
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass
    flash("The older sheet was removed.", "ok")
    return redirect(url_for("run_detail", run_id=run_id) + "#sheet")


@app.route("/runs/<int:run_id>/sheet/lookup", methods=["POST"])
def sheet_lookup(run_id):
    """Look the products that are still missing up on tp-link.com, inside this run."""
    run, folder = _sheet_run(run_id)
    back = url_for("run_detail", run_id=run_id) + "#sheet"
    view = _sheet_view(dict(run))
    if not view["lookup_on"]:
        flash("Looking products up on tp-link.com is turned off in the provider's settings.", "error")
        return redirect(back)
    if not view["compare"]:
        flash("Upload an older sheet to compare first.", "error")
        return redirect(back)
    if run["status"] in ("queued", "running"):
        flash(f"Run #{run_id} is still in progress; wait for it to finish first.", "error")
        return redirect(back)
    if request.form.get("fresh") == "1":
        # start over: the earlier results and their pictures go, then every product is checked again
        with db.get_db() as conn:
            _delete_shots(conn, [r[0] for r in conn.execute(
                "SELECT id FROM screenshots WHERE run_id=? AND section='tplink'", (run_id,))])
        sheets.forget_found(folder)
        todo = list(view["compare"]["to_check"])
    else:
        todo = view["compare"]["waiting"]
    if not todo:
        flash("Every product to check has been looked up already.", "ok")
        return redirect(back)
    with open(os.path.join(folder, sheets.ITEMS_FILE), "w", encoding="utf-8") as f:
        json.dump(view["compare"]["to_check"], f, ensure_ascii=False)
    try:
        runner.resume_run(run_id, {"tplink_items": todo})
    except RuntimeError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Looking up {len(todo)} products on tp-link.com; the pictures are added to this run.", "ok")
    return redirect(back)


@app.route("/runs/<int:run_id>/products.csv")
def run_products_csv(run_id):
    with db.get_db() as conn:
        run = conn.execute("SELECT r.folder, p.key FROM runs r JOIN providers p ON p.id=r.provider_id "
                           "WHERE r.id=?", (run_id,)).fetchone()
    if not run or not run["folder"]:
        abort(404)
    folder = os.path.join(db.SCREENSHOT_DIR, *run["folder"].split("/"))
    if not os.path.isfile(os.path.join(folder, "products.csv")):
        abort(404)
    return send_from_directory(folder, "products.csv", as_attachment=True,
                               download_name=f"{run['key']}-products-run-{run_id}.csv")


@app.route("/runs/<int:run_id>/pause", methods=["POST"])
def run_pause(run_id):
    if runner.set_paused(run_id, True):
        flash("Paused: each browser stops after its current step.", "ok")
    else:
        flash("That run is not active in this app session.", "error")
    return redirect(url_for("run_detail", run_id=run_id))


@app.route("/runs/<int:run_id>/resume", methods=["POST"])
def run_resume(run_id):
    if runner.set_paused(run_id, False):
        flash("Resumed.", "ok")
    else:
        with db.get_db() as conn:
            run = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if runner.orphaned(run):
            flash("The app was restarted while this run was going, so its browsers are gone and it cannot be resumed. "
                  "Press Cancel run to close it (the screenshots are kept), then start a new run.", "error")
        else:
            flash("That run is not active in this app session.", "error")
    return redirect(url_for("run_detail", run_id=run_id))


@app.route("/runs/<int:run_id>/cancel", methods=["POST"])
def run_cancel(run_id):
    if runner.cancel_run(run_id):
        flash("Cancelling after the current step.", "ok")
    elif runner.close_orphan(run_id):
        flash("Run cancelled. Its screenshots are kept.", "ok")
    else:
        flash("That run is not active in this app session.", "error")
    return redirect(url_for("run_detail", run_id=run_id))


def _safe_next(fallback):
    nxt = request.form.get("next", "")
    if nxt.startswith("/") and not nxt.startswith("//"):
        return nxt
    return fallback


@app.route("/runs/<int:run_id>/rename", methods=["POST"])
def run_rename(run_id):
    name = db.clean_run_name(request.form.get("run_name", ""))
    with db.get_db() as conn:
        if not conn.execute("UPDATE runs SET name=? WHERE id=?", (name, run_id)).rowcount:
            abort(404)
    flash("Run name saved." if name else "Run name removed.", "ok")
    return redirect(url_for("run_detail", run_id=run_id))


def _delete_shots(conn, shot_ids):
    """Delete screenshots (image, thumbnail, record) of runs that are not going. Returns (deleted, skipped)."""
    deleted = skipped = 0
    runs = set()
    for shot_id in shot_ids:
        shot = conn.execute("SELECT s.id, s.run_id, s.filename, r.folder, r.status FROM screenshots s "
                            "JOIN runs r ON r.id=s.run_id WHERE s.id=?", (shot_id,)).fetchone()
        if not shot:
            continue
        if shot["status"] in ("queued", "running"):
            skipped += 1
            continue
        if shot["folder"] and shot["filename"]:
            run_dir = os.path.realpath(_run_dir(shot["folder"]))
            image = os.path.realpath(os.path.join(run_dir, shot["filename"]))
            if image.startswith(run_dir + os.sep):
                for path in (image, thumbs.thumb_path_for(run_dir, shot["filename"])):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
        conn.execute("DELETE FROM screenshots WHERE id=?", (shot_id,))
        runs.add(shot["run_id"])
        deleted += 1
    for run_id in runs:
        shots, errors = (conn.execute("SELECT COUNT(*) FROM screenshots WHERE run_id=? AND is_error=?",
                                      (run_id, flag)).fetchone()[0] for flag in (0, 1))
        conn.execute("UPDATE runs SET screenshot_count=?, error_count=? WHERE id=?", (shots, errors, run_id))
    return deleted, skipped


@app.route("/screenshots/<int:shot_id>/delete", methods=["POST"])
def screenshot_delete(shot_id):
    """Delete one screenshot. Not while its run is going."""
    with db.get_db() as conn:
        if not conn.execute("SELECT 1 FROM screenshots WHERE id=?", (shot_id,)).fetchone():
            return jsonify(error="That screenshot is already gone."), 404
        deleted, skipped = _delete_shots(conn, [shot_id])
        if skipped:
            return jsonify(error="Wait for the run to finish (or cancel it) before deleting its screenshots."), 409
    return jsonify(ok=True, deleted=deleted)


@app.route("/screenshots/delete-selected", methods=["POST"])
def screenshots_delete_selected():
    """Delete several screenshots at once (those of a run that is still going are kept)."""
    ids = []
    for raw in (request.get_json(silent=True) or {}).get("ids") or []:
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not ids:
        return jsonify(error="Select at least one screenshot."), 400
    with db.get_db() as conn:
        deleted, skipped = _delete_shots(conn, ids)
    return jsonify(ok=True, deleted=deleted, skipped=skipped)


@app.route("/screenshots/download-selected", methods=["POST"])
def screenshots_download_selected():
    """Zip the chosen screenshots (full-size images) and send the zip."""
    ids = []
    for raw in (request.get_json(silent=True) or {}).get("ids") or []:
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not ids:
        return jsonify(error="Select at least one screenshot."), 400
    with db.get_db() as conn:
        marks = ",".join("?" * len(ids))
        rows = conn.execute(
            f"SELECT s.run_id, s.filename, r.folder FROM screenshots s JOIN runs r ON r.id=s.run_id "
            f"WHERE s.id IN ({marks}) AND s.filename != '' ORDER BY s.run_id, s.seq", ids).fetchall()
    several_runs = len({r["run_id"] for r in rows}) > 1
    files, used = [], set()
    for r in rows:
        if not r["folder"]:
            continue
        run_dir = os.path.realpath(_run_dir(r["folder"]))
        path = os.path.realpath(os.path.join(run_dir, r["filename"]))
        if not (path.startswith(run_dir + os.sep) and os.path.isfile(path)):
            continue
        name = r["filename"].replace("\\", "/")
        if several_runs:
            name = f"run{r['run_id']}/{name}"
        if name in used:
            continue
        used.add(name)
        files.append((name, path))
    if not files:
        return jsonify(error="No image files were found for the selected screenshots."), 404
    tmp = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024)
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as zf:
        for name, path in files:
            zf.write(path, arcname=name)
    tmp.seek(0)
    return send_file(tmp, mimetype="application/zip", as_attachment=True,
                     download_name=f"screenshots-{len(files)}.zip")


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


@app.route("/runs/<int:run_id>/download")
def run_download(run_id):
    with db.get_db() as conn:
        run = conn.execute(
            "SELECT r.id, r.folder, p.key AS provider_key FROM runs r "
            "JOIN providers p ON p.id=r.provider_id WHERE r.id=?",
            (run_id,),
        ).fetchone()
        if not run:
            abort(404)
        rows = conn.execute(
            "SELECT filename FROM screenshots WHERE run_id=? AND filename != '' ORDER BY seq",
            (run_id,),
        ).fetchall()

    folder = os.path.join(db.SCREENSHOT_DIR, *(run["folder"] or "").split("/"))
    folder_real = os.path.realpath(folder)
    shots_root = os.path.realpath(db.SCREENSHOT_DIR) + os.sep
    files = []
    if run["folder"] and folder_real.startswith(shots_root):
        for r in rows:
            name = r["filename"].replace("\\", "/")     # keeps a collection's folder, also inside the zip
            path = os.path.realpath(os.path.join(folder_real, name))
            if path.startswith(folder_real + os.sep) and os.path.isfile(path):
                files.append((name, path))

    if not files:
        flash("No screenshot images found for this run.", "error")
        return redirect(url_for("run_detail", run_id=run_id))

    tmp = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024)
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as zf:
        for name, path in files:
            zf.write(path, arcname=name)
    tmp.seek(0)
    return send_file(
        tmp,
        mimetype="application/zip",
        as_attachment=True,
        download_name=f"{run['provider_key']}-run-{run['id']}.zip",
    )


@app.route("/thumb/<path:rel>")
def serve_thumb(rel):
    """Serve the WebP thumbnail if generated, otherwise fall back to the original screenshot."""
    thumb_rel = thumbs.thumb_rel_path(rel)
    if thumb_rel:
        root_real = os.path.realpath(db.SCREENSHOT_DIR)
        thumb_abs = os.path.realpath(os.path.join(root_real, *thumb_rel.split("/")))
        if thumb_abs.startswith(root_real + os.sep) and os.path.isfile(thumb_abs):
            return send_from_directory(db.SCREENSHOT_DIR, thumb_rel, max_age=604800)
    return send_from_directory(db.SCREENSHOT_DIR, rel, max_age=0)


@app.route("/shots/<path:rel>")
def serve_shot(rel):
    # send_from_directory refuses paths that escape the screenshots folder
    return send_from_directory(db.SCREENSHOT_DIR, rel)


if __name__ == "__main__":
    db.init_db()
    app.run(host="127.0.0.1", port=5055, debug=False, threaded=True)
