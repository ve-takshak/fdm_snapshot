"""Providers, their URLs and their settings as files in config/, which is what git tracks.

config/providers/<key>.json   one provider: name, address, settings, URL groups
config/app.json               settings shared by every provider

The database is local to each computer (it also holds the run history). A file that changed since it was last
read or written here (a git pull, an edit by hand) is loaded into the database by sync(); what is saved in the
app is written back to its file by save_provider() / save_app(). The config_files table remembers, per file,
the content the two last agreed on.
"""
import glob
import hashlib
import json
import os
import re
import sys

import db

class ConfigFileError(ValueError):
    pass


APP = "app.json"
# URL fields left out of the file when they have this value, to keep the files short
URL_DEFAULTS = {"enabled": True, "accordion_shots": True, "slider_shots": True,
                "check_type": "basic", "colour": "", "storage": ""}


def _path(name):
    return os.path.join(db.CONFIG_DIR, *name.split("/"))


def _provider_file(key):
    return f"providers/{key}.json"


def _digest(data):
    # of the data, not the bytes: line endings (git on Windows) and indentation don't count as changes
    text = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read(name):
    with open(_path(name), encoding="utf-8-sig") as f:
        return json.load(f)


def _write(name, data):
    path = _path(name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def _agreed(conn, name):
    row = conn.execute("SELECT digest FROM config_files WHERE name=?", (name,)).fetchone()
    return row["digest"] if row else None


def _remember(conn, name, data):
    conn.execute("INSERT INTO config_files (name, digest) VALUES (?,?) "
                 "ON CONFLICT(name) DO UPDATE SET digest=excluded.digest", (name, _digest(data)))


def provider_data(conn, provider):
    pid = provider["id"]
    groups, by_id = [], {}
    for g in conn.execute("SELECT * FROM url_groups WHERE provider_id=? ORDER BY sort_order, id", (pid,)):
        by_id[g["id"]] = {"name": g["name"], "enabled": bool(g["enabled"]), "urls": []}
        if g["profile"] != db.DEFAULT_PROFILE:
            by_id[g["id"]] = {"profile": g["profile"], **by_id[g["id"]]}
        groups.append(by_id[g["id"]])
    for u in db.get_urls(conn, pid):
        row = {"name": u["name"], "url": u["url"], "page_type": u["page_type"]}
        values = {"enabled": bool(u["enabled"]), "accordion_shots": bool(u["accordion_shots"]),
                  "slider_shots": bool(u["slider_shots"]), "check_type": u["check_type"],
                  "colour": u["colour"], "storage": u["storage"]}
        row.update({k: v for k, v in values.items() if v != URL_DEFAULTS[k]})
        if u["group_id"] not in by_id:
            if not groups:
                groups.append({"name": "General", "enabled": True, "urls": []})
            groups[0]["urls"].append(row)
        else:
            by_id[u["group_id"]]["urls"].append(row)
    settings = {r["key"]: r["value"] for r in conn.execute(
        "SELECT key, value FROM provider_settings WHERE provider_id=? ORDER BY key", (pid,))}
    return {"name": provider["name"], "base_url": provider["base_url"], "settings": settings, "groups": groups}


def app_data(conn):
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings ORDER BY key")}


def _load_provider(conn, key, data):
    """Make the provider in the database match its file. Its id stays, so its runs stay with it."""
    row = conn.execute("SELECT id FROM providers WHERE key=?", (key,)).fetchone()
    if row:
        pid = row["id"]
        conn.execute("UPDATE providers SET name=?, base_url=? WHERE id=?", (data["name"], data["base_url"], pid))
        for table in ("provider_urls", "url_groups", "provider_settings"):
            conn.execute(f"DELETE FROM {table} WHERE provider_id=?", (pid,))
    else:
        pid = conn.execute("INSERT INTO providers (key, name, base_url) VALUES (?,?,?)",
                           (key, data["name"], data["base_url"])).lastrowid
    for k, v in {**db.DEFAULT_SETTINGS, **data.get("settings", {})}.items():
        db.set_setting(conn, pid, k, v)
    position = 0
    for group_pos, group in enumerate(data.get("groups", []), 1):
        profile = group.get("profile", db.DEFAULT_PROFILE)
        if profile not in db.PROFILES:
            raise ValueError(f'unknown profile "{profile}"')
        gid = conn.execute("INSERT INTO url_groups (provider_id, profile, name, enabled, sort_order) VALUES (?,?,?,?,?)",
                           (pid, profile, group["name"], int(group.get("enabled", True)), group_pos)).lastrowid
        for url in group.get("urls", []):
            u = {**URL_DEFAULTS, "page_type": "standard", **url}
            position += 1
            conn.execute(
                "INSERT INTO provider_urls (provider_id, group_id, name, url, enabled, accordion_shots, slider_shots, "
                "page_type, check_type, colour, storage, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, gid, u["name"], u["url"], int(u["enabled"]), int(u["accordion_shots"]), int(u["slider_shots"]),
                 u["page_type"], u["check_type"], u["colour"], u["storage"], position))


def _load_app(conn, data):
    conn.execute("DELETE FROM app_settings")
    for k, v in data.items():
        conn.execute("INSERT INTO app_settings (key, value) VALUES (?,?)", (k, str(v)))


def sync(conn, loaded=None):
    """Load every config file that changed since this database last saw it.

    A file that cannot be read (say, with git conflict markers in it) is skipped and the database keeps what it
    had. Returns the problems, as text for the person; names of the files loaded are added to `loaded`.
    """
    conn.execute("CREATE TABLE IF NOT EXISTS config_files (name TEXT PRIMARY KEY, digest TEXT NOT NULL)")
    names = [_provider_file(os.path.basename(p)[:-5])
             for p in sorted(glob.glob(os.path.join(db.CONFIG_DIR, "providers", "*.json")))]
    if os.path.exists(_path(APP)):
        names.append(APP)
    problems = []
    for name in names:
        conn.execute("SAVEPOINT config_file")
        try:
            data = _read(name)
            if _digest(data) != _agreed(conn, name):
                if name == APP:
                    _load_app(conn, data)
                else:
                    key = os.path.basename(name)[:-5]
                    if not re.fullmatch(r"[a-z0-9_-]+", key):
                        raise ValueError("the file name must be the provider's key, e.g. apple.json")
                    _load_provider(conn, key, data)
                _remember(conn, name, data)
                if loaded is not None:
                    loaded.append(name)
        except Exception as exc:
            conn.execute("ROLLBACK TO config_file")
            problems.append(f"config/{name} was not loaded: {type(exc).__name__}: {exc}")
        conn.execute("RELEASE config_file")
    # a provider that has never had a file (made before config/ existed) gets one
    for p in conn.execute("SELECT * FROM providers").fetchall():
        name = _provider_file(p["key"])
        if _agreed(conn, name) is None and not os.path.exists(_path(name)):
            _save(conn, name, provider_data(conn, p))
    if _agreed(conn, APP) is None and not os.path.exists(_path(APP)):
        _save(conn, APP, app_data(conn))
    for text in problems:
        print(text, file=sys.stderr)
    return problems


def _save(conn, name, data):
    if os.path.exists(_path(name)):
        try:
            _read(name)
        except ValueError:
            raise ConfigFileError(f"config/{name} is not valid JSON (an unfinished git merge?). Fix that file first.")
    _write(name, data)
    _remember(conn, name, data)


def save_provider(conn, provider_id):
    """Call after changing a provider, its URLs or its settings, on the same connection."""
    p = conn.execute("SELECT * FROM providers WHERE id=?", (provider_id,)).fetchone()
    _save(conn, _provider_file(p["key"]), provider_data(conn, p))


def save_app(conn):
    _save(conn, APP, app_data(conn))
