"""SQLite storage: providers, URLs, settings, runs and screenshot records."""
import ctypes
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOCS_DIR = os.path.join(BASE_DIR, "docs")
DATA_DIR = os.path.join(BASE_DIR, "data")
SCREENSHOT_DIR = os.path.join(BASE_DIR, "screenshots")
DB_PATH = os.path.join(DATA_DIR, "snapshoting.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS providers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    base_url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS url_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,           -- off = no URL of the group is captured
    sort_order INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS provider_urls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    accordion_shots INTEGER NOT NULL DEFAULT 1,
    slider_shots INTEGER NOT NULL DEFAULT 1,
    is_product INTEGER NOT NULL DEFAULT 0,        -- replaced by page_type
    page_type TEXT NOT NULL DEFAULT 'standard',   -- see PAGE_TYPES
    group_id INTEGER,                             -- url_groups.id
    colour TEXT NOT NULL DEFAULT '',              -- product pages; empty = the provider's default
    storage TEXT NOT NULL DEFAULT '',
    check_type TEXT NOT NULL DEFAULT 'basic'      -- product pages; see CHECK_TYPES
);
CREATE TABLE IF NOT EXISTS provider_settings (
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (provider_id, key)
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    folder TEXT,
    screenshot_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    options TEXT,
    run_date TEXT,
    pid INTEGER,
    log TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT ''                 -- optional, typed by the user to tell runs apart
);
CREATE TABLE IF NOT EXISTS screenshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    filename TEXT NOT NULL,
    label TEXT,
    section TEXT,
    url TEXT,
    is_error INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    "headless": "1",
    "capture_menu": "1",
    "capture_banners": "1",
    "browser_channel": "",      # "", "chrome" or "msedge"
    "retention_days": "0",      # 0 = keep everything
}

# How a URL is captured.
PAGE_TYPES = {"standard": "Standard", "product": "Product page", "sim_only": "SIM only", "payg": "Pay as you go SIM"}
# Which price screenshots a product page gets. The two sets are separate; everything else is the same for both.
CHECK_TYPES = {"basic": "Basic", "full": "Full checks"}

# Providers seeded on first start. URLs come from the .xlsx in docs/ (columns: PAGES, URL).
PROVIDER_SEEDS = [
    {
        "key": "tesco",
        "name": "Tesco Mobile",
        "base_url": "https://www.tescomobile.com/",
        "excel": "Tesco url.xlsx",
        # Rows the sheet lists without a URL; filled in from what the site actually serves.
        "url_fallbacks": {
            "Shop page": "https://www.tescomobile.com/shop",
            "Special offers": "https://www.tescomobile.com/special-offers",
        },
        "settings": {},
    },
]


RUN_NAME_MAX = 80


def clean_run_name(value):
    return " ".join(str(value or "").split())[:RUN_NAME_MAX]


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Times are stored in UTC and shown in Asia/Kolkata. India has no daylight saving, so a fixed offset is exact
# (and Windows Python has no time zone database for zoneinfo).
LOCAL_TZ = timezone(timedelta(hours=5, minutes=30), "IST")


def local_now():
    return datetime.now(LOCAL_TZ)


def local_time(value):
    """"2026-12-10T12:00:00Z" -> "2026-12-10 17:30:00"."""
    if not value:
        return ""
    utc = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return utc.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S")


def local_log(text):
    """A run log with its [UTC] time stamps shown in local time."""
    return re.sub(r"^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\]",
                  lambda m: f"[{local_time(m.group(1))}]", text or "", flags=re.M)


def connect():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def get_db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _read_excel_urls(path, fallbacks):
    import openpyxl
    rows = []
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    for i, row in enumerate(ws.iter_rows(values_only=True)):
        if i == 0 or not row or not row[0]:
            continue
        name = str(row[0]).replace("�", "-").strip()
        url = str(row[1]).strip() if len(row) > 1 and row[1] else fallbacks.get(name, "")
        if url:
            rows.append((name, url))
    wb.close()
    return rows


def _seed_provider(conn, seed):
    cur = conn.execute(
        "INSERT INTO providers (key, name, base_url) VALUES (?,?,?)",
        (seed["key"], seed["name"], seed["base_url"]),
    )
    pid = cur.lastrowid
    settings = dict(DEFAULT_SETTINGS)
    settings.update(seed.get("settings", {}))
    for k, v in settings.items():
        conn.execute("INSERT INTO provider_settings VALUES (?,?,?)", (pid, k, v))
    path = os.path.join(DOCS_DIR, seed["excel"])
    if os.path.exists(path):
        for order, (name, url) in enumerate(_read_excel_urls(path, seed.get("url_fallbacks", {})), 1):
            conn.execute(
                "INSERT INTO provider_urls (provider_id, name, url, sort_order) VALUES (?,?,?,?)",
                (pid, name, url, order),
            )


def default_group_id(conn, provider_id):
    """The provider's first group; "General" is created if it has none."""
    row = conn.execute("SELECT id FROM url_groups WHERE provider_id=? ORDER BY sort_order, id LIMIT 1",
                       (provider_id,)).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO url_groups (provider_id, name, sort_order) VALUES (?, 'General', 1)",
                        (provider_id,)).lastrowid


def get_urls(conn, provider_id, enabled_only=False):
    """URLs in capture order: group by group, top to bottom."""
    where = "u.provider_id=?"
    if enabled_only:
        where += " AND u.enabled=1 AND COALESCE(g.enabled, 1)=1"
    return conn.execute(
        "SELECT u.*, COALESCE(g.enabled, 1) AS group_enabled FROM provider_urls u "
        f"LEFT JOIN url_groups g ON g.id=u.group_id WHERE {where} "
        "ORDER BY g.sort_order IS NULL, g.sort_order, g.id, u.sort_order, u.id", (provider_id,)).fetchall()


def _process_alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def init_db():
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    with get_db() as conn:
        conn.executescript(SCHEMA)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(provider_urls)")}
        for col, default in (("accordion_shots", 1), ("slider_shots", 1), ("is_product", 0)):  # added later
            if col not in cols:
                conn.execute(f"ALTER TABLE provider_urls ADD COLUMN {col} INTEGER NOT NULL DEFAULT {default}")
        if "page_type" not in cols:
            conn.execute("ALTER TABLE provider_urls ADD COLUMN page_type TEXT NOT NULL DEFAULT 'standard'")
            conn.execute("UPDATE provider_urls SET page_type='product' WHERE is_product=1")
        if "group_id" not in cols:
            conn.execute("ALTER TABLE provider_urls ADD COLUMN group_id INTEGER")
        for col in ("colour", "storage"):
            if col not in cols:
                conn.execute(f"ALTER TABLE provider_urls ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        if "check_type" not in cols:
            conn.execute("ALTER TABLE provider_urls ADD COLUMN check_type TEXT NOT NULL DEFAULT 'basic'")
        if "name" not in {r["name"] for r in conn.execute("PRAGMA table_info(runs)")}:
            conn.execute("ALTER TABLE runs ADD COLUMN name TEXT NOT NULL DEFAULT ''")
        known = {r["key"] for r in conn.execute("SELECT key FROM providers")}
        for seed in PROVIDER_SEEDS:
            if seed["key"] not in known:
                _seed_provider(conn, seed)
        # URLs from before groups existed (or freshly seeded) go into the first group, order unchanged.
        for r in conn.execute("SELECT DISTINCT provider_id FROM provider_urls WHERE group_id IS NULL").fetchall():
            gid = default_group_id(conn, r["provider_id"])
            conn.execute("UPDATE provider_urls SET group_id=? WHERE provider_id=? AND group_id IS NULL",
                         (gid, r["provider_id"]))
        # Runs left "running" by a process that no longer exists can never finish.
        for r in conn.execute("SELECT id, pid FROM runs WHERE status IN ('queued','running')").fetchall():
            if not _process_alive(r["pid"]):
                conn.execute(
                    "UPDATE runs SET status='failed', finished_at=? WHERE id=?", (utcnow(), r["id"])
                )


def get_settings(conn, provider_id):
    s = dict(DEFAULT_SETTINGS)
    for r in conn.execute("SELECT key, value FROM provider_settings WHERE provider_id=?", (provider_id,)):
        s[r["key"]] = r["value"]
    return s


def set_setting(conn, provider_id, key, value):
    conn.execute(
        "INSERT INTO provider_settings (provider_id, key, value) VALUES (?,?,?) "
        "ON CONFLICT(provider_id, key) DO UPDATE SET value=excluded.value",
        (provider_id, key, str(value)),
    )
