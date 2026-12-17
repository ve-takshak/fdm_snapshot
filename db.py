"""SQLite storage: providers, URLs, settings, runs and screenshot records."""
import ctypes
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.path.join(BASE_DIR, "config")  # providers, URLs and settings; see config_files.py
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
    sort_order INTEGER NOT NULL DEFAULT 0,
    profile TEXT NOT NULL DEFAULT 'gpc'           -- which URL list the group is part of; see PROFILES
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
CREATE TABLE IF NOT EXISTS app_settings (       -- settings shared by every provider
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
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
    "export_products": "0",     # providers with product pages: also write the product details to a CSV
    "export_campaign": "",      # text put in front of the Promotion column of that CSV
    "tplink_lookup": "1",       # Tapo: products missing from the store may be looked up on tp-link.com
    "tplink_url": "https://www.tp-link.com/uk/",
    "own_browser_url": "",      # providers that can drive the person's own Chrome (see providers/simplisafe)
}

# How many browsers one run uses at the same time (Settings page).
BROWSERS_DEFAULT, BROWSERS_MIN, BROWSERS_MAX = 2, 1, 5

# How a URL is captured.
PAGE_TYPES = {"standard": "Standard", "product": "Product page", "sim_only": "SIM only", "payg": "Pay as you go SIM"}
# EE: the same names as Tesco where the outcome is the same. Some types cover several EE pages that
# each need their own capture script; the URL picks it (providers/ee).
EE_PAGE_TYPES = {"standard": "Standard", "product": "Product page", "sim_only": "SIM only", "list": "Product list"}


TAPO_PAGE_TYPES = {"standard": "Standard", "collection": "Collection page",
                   "collection_products": "Collection + products"}  # more are added as the capture steps for them are decided


SIMPLISAFE_PAGE_TYPES = {"standard": "Standard", "collection_products": "Shop page + products",
                         "cart_items": "Products with cart steps",
                         "build_page": "Build page (accordions + details)"}  # more are added as the capture steps for them are decided


SKY_PAGE_TYPES = {"standard": "Standard", "tabs_buy": "Tabs + buy + basket",
                  "deals_tab": "Deals page (Smart Home tab)"}


ARLO_PAGE_TYPES = {"standard": "Standard", "plans": "Plans page (billing + camera options)",
                   "listing": "Product listing + products"}  # more are added as the capture steps for them are decided


APPLE_PAGE_TYPES = {"standard": "Standard", "sliders": "Page + sliders", "listing": "Product listing + products"}  # more are added as the capture steps for them are decided


def page_types(provider_key):
    if provider_key == "apple":
        return APPLE_PAGE_TYPES
    # Vodafone has the same four types as EE
    if provider_key == "tapo":
        return TAPO_PAGE_TYPES
    if provider_key == "simplisafe":
        return SIMPLISAFE_PAGE_TYPES
    if provider_key == "sky":
        return SKY_PAGE_TYPES
    if provider_key == "arlo":
        return ARLO_PAGE_TYPES
    return EE_PAGE_TYPES if provider_key in ("ee", "vodafone") else PAGE_TYPES


# Which price screenshots a product page gets. The two sets are separate; everything else is the same for both.
CHECK_TYPES = {"basic": "Basic", "full": "Full checks"}

# Every provider has one URL list per profile (the badges above the list), each with its own groups, rows,
# order and switches. The first one is the list that existed before profiles; the others start as a copy of it.
PROFILES = {"gpc": "GPC", "full": "Full checks"}
DEFAULT_PROFILE = "gpc"
ALL_PROFILES = "all"      # for a run: every list, one after the other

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


def default_group_id(conn, provider_id, profile=DEFAULT_PROFILE):
    """The first group of one of the provider's URL lists; "General" is created if the list has none."""
    row = conn.execute("SELECT id FROM url_groups WHERE provider_id=? AND profile=? ORDER BY sort_order, id LIMIT 1",
                       (provider_id, profile)).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO url_groups (provider_id, profile, name, sort_order) VALUES (?, ?, 'General', 1)",
                        (provider_id, profile)).lastrowid


def ensure_profiles(conn, provider_id):
    """Every URL list exists: one that has no groups yet starts as a copy of the default list."""
    default_group_id(conn, provider_id)
    have = {r[0] for r in conn.execute("SELECT DISTINCT profile FROM url_groups WHERE provider_id=?", (provider_id,))}
    for profile in PROFILES:
        if profile in have:
            continue
        for g in conn.execute("SELECT * FROM url_groups WHERE provider_id=? AND profile=?",
                              (provider_id, DEFAULT_PROFILE)).fetchall():
            gid = conn.execute(
                "INSERT INTO url_groups (provider_id, profile, name, enabled, sort_order) VALUES (?,?,?,?,?)",
                (provider_id, profile, g["name"], g["enabled"], g["sort_order"])).lastrowid
            conn.execute(
                "INSERT INTO provider_urls (provider_id, group_id, name, url, enabled, sort_order, accordion_shots, "
                "slider_shots, page_type, colour, storage, check_type) "
                "SELECT provider_id, ?, name, url, enabled, sort_order, accordion_shots, slider_shots, page_type, "
                "colour, storage, check_type FROM provider_urls WHERE group_id=?", (gid, g["id"]))


def get_urls(conn, provider_id, enabled_only=False, profile=None):
    """URLs in capture order: group by group, top to bottom. profile = one URL list only; None = all rows."""
    where, params = "u.provider_id=?", [provider_id]
    if enabled_only:
        where += " AND u.enabled=1 AND COALESCE(g.enabled, 1)=1"
    if profile:
        where += " AND COALESCE(g.profile, ?)=?"
        params += [DEFAULT_PROFILE, profile]
    return conn.execute(
        "SELECT u.*, COALESCE(g.enabled, 1) AS group_enabled FROM provider_urls u "
        f"LEFT JOIN url_groups g ON g.id=u.group_id WHERE {where} "
        "ORDER BY g.sort_order IS NULL, g.sort_order, g.id, u.sort_order, u.id", params).fetchall()


def urls_to_capture(conn, provider_id, profile):
    """The enabled URLs of a run. For ALL_PROFILES: list after list, a row that is the same in two lists once."""
    ensure_profiles(conn, provider_id)
    if profile != ALL_PROFILES:
        return [dict(r) for r in get_urls(conn, provider_id, True, profile)]
    rows, seen = [], set()
    for p in PROFILES:
        found = [dict(r) for r in get_urls(conn, provider_id, True, p)]
        same = lambda r: tuple(r[k] for k in ("name", "url", "page_type", "check_type", "colour", "storage",
                                              "accordion_shots", "slider_shots"))
        rows += [r for r in found if same(r) not in seen]
        seen.update(same(r) for r in found)
    return rows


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
        if "profile" not in {r["name"] for r in conn.execute("PRAGMA table_info(url_groups)")}:
            conn.execute("ALTER TABLE url_groups ADD COLUMN profile TEXT NOT NULL DEFAULT 'gpc'")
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
        if "paused" not in {r["name"] for r in conn.execute("PRAGMA table_info(runs)")}:
            conn.execute("ALTER TABLE runs ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
        if "progress" not in {r["name"] for r in conn.execute("PRAGMA table_info(runs)")}:
            conn.execute("ALTER TABLE runs ADD COLUMN progress TEXT NOT NULL DEFAULT ''")
        # EE used to have a page type for every capture script; now the URL picks the script
        conn.execute(
            "UPDATE provider_urls SET page_type = CASE page_type WHEN 'ee_phone' THEN 'product' "
            "WHEN 'ee_sim_only' THEN 'sim_only' WHEN 'ee_gallery' THEN 'list' WHEN 'ee_wearables' THEN 'list' "
            "WHEN 'ee_brand_gallery' THEN 'list' ELSE 'standard' END WHERE substr(page_type, 1, 3) = 'ee_'")
        # URLs from before groups existed go into the first group, order unchanged.
        for r in conn.execute("SELECT DISTINCT provider_id FROM provider_urls WHERE group_id IS NULL").fetchall():
            gid = default_group_id(conn, r["provider_id"])
            conn.execute("UPDATE provider_urls SET group_id=? WHERE provider_id=? AND group_id IS NULL",
                         (gid, r["provider_id"]))
        import config_files
        config_files.sync(conn)
        # Runs left "running" by a process that no longer exists can never finish.
        for r in conn.execute("SELECT id, pid FROM runs WHERE status IN ('queued','running')").fetchall():
            if not _process_alive(r["pid"]):
                conn.execute(
                    "UPDATE runs SET status='failed', finished_at=? WHERE id=?", (utcnow(), r["id"])
                )


def clean_browser_count(value):
    """A whole number between the limits; anything else is the default."""
    try:
        n = int(str(value).strip())
    except ValueError:
        return BROWSERS_DEFAULT
    return min(max(n, BROWSERS_MIN), BROWSERS_MAX)


def get_browser_count(conn):
    row = conn.execute("SELECT value FROM app_settings WHERE key='browsers'").fetchone()
    return clean_browser_count(row["value"]) if row else BROWSERS_DEFAULT


def set_browser_count(conn, value):
    conn.execute("INSERT INTO app_settings (key, value) VALUES ('browsers', ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(clean_browser_count(value)),))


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
