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
    {
        "key": "ee",
        "name": "EE Limited",
        "base_url": "https://ee.co.uk/",
        "settings": {"browser_channel": "chrome"},
        # group -> (page name, URL, page type)
        "groups": {
            "General": [
                ("Homepage", "https://ee.co.uk/", "standard"),
                ("Mobile page", "https://ee.co.uk/mobile", "standard"),
                ("EE One", "https://ee.co.uk/ee-one", "standard"),
                ("SIM only contracts", "https://ee.co.uk/mobile/sim-only-deals", "sim_only"),
                ("Safer SIMs", "https://ee.co.uk/mobile/safer-sims", "standard"),
                ("Pay as you go SIM only", "https://ee.co.uk/mobile/pay-as-you-go-sim-only", "standard"),
                ("Data SIM", "https://ee.co.uk/mobile/data-sim", "standard"),
                ("Plans and packs", "https://ee.co.uk/mobile/plans-and-packs", "standard"),
                ("International calls",
                 "https://ee.co.uk/mobile/international/pay-monthly-international-calls", "standard"),
                ("Roaming help", "https://ee.co.uk/help/mobile/roaming", "standard"),
                ("Why EE", "https://ee.co.uk/why-ee", "standard"),
                ("Inclusive extras", "https://ee.co.uk/inclusive-extras", "standard"),
                ("Free SIM", "https://ee.co.uk/mobile/free-sim", "standard"),
                ("Student Beans offer",
                 "https://ee.co.uk/mobile/student-discount/student-beans-offer", "standard"),
                ("Call abroad help", "https://ee.co.uk/help/mobile/roaming/call-abroad", "standard"),
                ("Travel eSIM UK", "https://ee.co.uk/mobile/travel-esim-uk", "standard"),
            ],
            "Shop & Products": [
                ("iPhone 17 (256GB)",
                 "https://ee.co.uk/mobile/pay-monthly-phones-gallery/iphone-17-details", "product"),
                ("Pay as you go phones", "https://ee.co.uk/mobile/pay-as-you-go-phones-gallery", "list"),
                ("Sim free mobile phones", "https://ee.co.uk/mobile/sim-free", "list"),
                ("Wearables", "https://ee.co.uk/smart-tech/pay-monthly-wearables-gallery", "list"),
                ("Smartwatches without data", "https://ee.co.uk/wearables/smart-watches", "list"),
                ("Tablets", "https://ee.co.uk/computing-tablets/pay-monthly-tablets-gallery", "list"),
            ],
        },
    },
    {
        "key": "vodafone",
        "name": "Vodafone",
        "base_url": "https://www.vodafone.co.uk/",
        "settings": {"browser_channel": "chrome"},
        "groups": {
            "General": [
                ("Homepage",
                 "https://www.vodafone.co.uk/", "standard"),
                ("Deals and offers",
                 "https://www.vodafone.co.uk/mobile/deals-and-offers", "standard"),
                ("Mobile page",
                 "https://www.vodafone.co.uk/mobile", "standard"),
                ("SIM only",
                 "https://www.vodafone.co.uk/sim-only", "standard"),
                ("Best SIM only deals",
                 "https://www.vodafone.co.uk/sim-only/best-sim-only-deals", "sim_only"),
                ("Vodafone Basics",
                 "https://www.vodafone.co.uk/sim-only/vodafone-basics", "sim_only"),
                ("Data only SIM",
                 "https://www.vodafone.co.uk/data-only-sim", "standard"),
                ("Broadband and SIM only deals",
                 "https://www.vodafone.co.uk/broadband-sim-only-deals", "standard"),
                ("Pay monthly terms",
                 "https://www.vodafone.co.uk/terms-and-conditions/mobile/pay-monthly", "standard"),
                ("Pay as you go SIM",
                 "https://www.vodafone.co.uk/sim-only/pay-as-you-go-sim", "standard"),
                ("Free SIM campaign",
                 "https://freesim.vodafone.co.uk/check-out-payasyougo-campaign", "standard"),
                ("Mobile extras",
                 "https://www.vodafone.co.uk/mobile/extras", "standard"),
                ("Network",
                 "https://www.vodafone.co.uk/network", "standard"),
                ("Coverage map",
                 "https://www.vodafone.co.uk/network/coverage-map", "standard"),
                ("Content control help",
                 "https://www.vodafone.co.uk/help/account/content-control", "standard"),
                ("Secure Net",
                 "https://www.vodafone.co.uk/network/securenet", "standard"),
                ("VeryMe Rewards",
                 "https://www.vodafone.co.uk/my-vodafone-account/my-vodafone-app/vodafone-veryme-rewards", "standard"),
                ("Music TV and sport",
                 "https://www.vodafone.co.uk/mobile/music-tv-and-sport", "standard"),
                ("All for you",
                 "https://www.vodafone.co.uk/all-for-you", "standard"),
                ("Global roaming",
                 "https://www.vodafone.co.uk/mobile/global-roaming", "standard"),
                ("My Vodafone app",
                 "https://www.vodafone.co.uk/my-vodafone-account/my-vodafone-app", "standard"),
                ("New phones",
                 "https://www.vodafone.co.uk/mobile/new-phones", "standard"),
                ("Apple Watch",
                 "https://www.vodafone.co.uk/mobile/brands/apple/apple-watch", "standard"),
                ("iPads and tablets",
                 "https://www.vodafone.co.uk/mobile/ipads-and-tablets", "standard"),
                ("Mobile broadband tablets",
                 "https://www.vodafone.co.uk/mobile-broadband/tablets", "standard"),
                ("Pay as you go",
                 "https://www.vodafone.co.uk/mobile/pay-as-you-go", "standard"),
                ("Family",
                 "https://www.vodafone.co.uk/family", "standard"),
                ("Price changes",
                 "https://www.vodafone.co.uk/pricechanges", "standard"),
                ("Terms and conditions",
                 "https://www.vodafone.co.uk/terms-and-conditions", "standard"),
                ("Offer terms",
                 "https://www.vodafone.co.uk/terms-and-conditions/mobile/offers", "standard"),
            ],
            "Shop & Products": [
                ("Pay monthly phones",
                 "https://www.vodafone.co.uk/mobile/pay-monthly-contracts", "list"),
                ("Apple phones",
                 "https://www.vodafone.co.uk/mobile/pay-monthly-contracts/apple", "list"),
                ("iPhone 17",
                 "https://www.vodafone.co.uk/mobile/pay-monthly-contracts/apple/iphone-17", "product"),
                ("Samsung phones",
                 "https://www.vodafone.co.uk/mobile/pay-monthly-contracts/samsung", "list"),
                ("Galaxy S26",
                 "https://www.vodafone.co.uk/mobile/pay-monthly-contracts/samsung/galaxy-s26", "product"),
            ],
        },
    },
    {
        "key": "tapo",
        "name": "Tapo",
        "base_url": "https://uk.store.tapo.com/",
        "settings": {"browser_channel": "chrome", "export_products": "1",
                     "export_campaign": "Secret Santa Promotion - Unwrap a discount or Gift"},
        "groups": {
            "General": [
                ("Homepage", "https://uk.store.tapo.com/", "standard"),
                ("Offers", "https://uk.store.tapo.com/pages/offers", "standard"),
            ],
            "Collections": [
                ("Security cameras", "https://uk.store.tapo.com/collections/security-cameras", "collection"),
                ("New in", "https://uk.store.tapo.com/collections/new-comers", "collection"),
                ("Outdoor security cameras", "https://uk.store.tapo.com/collections/outdoor-security-camera",
                 "collection_products"),
                ("Indoor security cameras", "https://uk.store.tapo.com/collections/indoor-security-cameras",
                 "collection_products"),
                ("Pan tilt zoom security cameras",
                 "https://uk.store.tapo.com/collections/pan-tilt-zoom-security-cameras", "collection_products"),
                ("Smart video doorbells", "https://uk.store.tapo.com/collections/smart-video-doorbells",
                 "collection_products"),
            ],
            "Rewards & info pages": [
                ("Rewards", "https://uk.store.tapo.com/apps/bubblehouse/rewards/", "standard"),
                ("Rewards terms and conditions",
                 "https://uk.store.tapo.com/pages/tapo-rewards-program-terms-and-conditions", "standard"),
                ("Referral", "https://uk.store.tapo.com/apps/bubblehouse/referral/", "standard"),
                ("Senior discount", "https://uk.store.tapo.com/pages/seniordiscount", "standard"),
                ("Youth discount", "https://uk.store.tapo.com/pages/youthdiscount", "standard"),
                ("Tapo Care", "https://uk.store.tapo.com/pages/tapo-care", "standard"),
            ],
        },
    },
    {
        "key": "simplisafe",
        "name": "SimpliSafe",
        "base_url": "https://simplisafe.co.uk/",
        "settings": {"browser_channel": "chrome", "export_products": "1",
                     "export_campaign": ("Get free 30 Days of 24/7 Pro Premium Monitoring plan on purchasing complete "
                                         "security system || All orders come with our unconditional 60 Day "
                                         "Money-Back Guarantee. ")},
        "groups": {
            "General": [
                ("Homepage", "https://simplisafe.co.uk/", "standard"),
                ("Refer a friend", "https://simplisafe.co.uk/refer-a-friend", "standard"),
                ("Professional alarm monitoring", "https://simplisafe.co.uk/professional-alarm-monitoring",
                 "standard"),
            ],
            "Shop": [
                ("Shop packages", "https://simplisafe.co.uk/home-security-shop-packages", "collection_products"),
                ("Alarm sensors", "https://simplisafe.co.uk/alarm-sensors", "cart_items"),
                ("Build my system", "https://simplisafe.co.uk/build-my-system", "build_page"),
            ],
        },
    },
    {
        "key": "sky",
        "name": "Sky",
        "base_url": "https://www.sky.com/",
        "settings": {"browser_channel": "chrome", "export_products": "1",
                     "export_campaign": ("30% off Smart Home Plan - Diamond VIP Offer || 20% off Smart Home Plan - VIP "
                                         "Offer **Note - These offers are valid only for Diamond VIP or VIP customers "
                                         "with Sky Full Fibre 100+ or the Sky Hub 6+ - Offers.")},
        "groups": {"General": [
            ("Homepage", "https://www.sky.com/", "standard"),
            ("Smart home", "https://www.sky.com/smart-home?irct=global_nav_l1-smarthome", "standard"),
            ("Video doorbell", "https://www.sky.com/smart-home/video-doorbell?irct=global_nav_l2_smarthome-smart-tech",
             "tabs_buy"),
            ("Smart home deals", "https://www.sky.com/deals?irct=global_nav_l2_smarthome-deals", "deals_tab"),
            ("Smart tech help",
             "https://www.sky.com/help/sky-smart-home-nav?irct=nav_quick_link_smart_home_p1-smart-tech-help", "standard"),
            ("Store locator", "https://www.sky.com/shop/store-locator", "standard"),
            ("Sky Protect (insurance)", "https://www.sky.com/protect?irct=global_nav_l1-insurance", "standard"),
        ]},
    },
    {
        "key": "arlo",
        "name": "Arlo",
        "base_url": "https://www.arlo.com/en_gb/home",
        # the site's Cloudflare check stops a hidden browser, so the window is shown
        "settings": {"browser_channel": "chrome", "headless": "0", "export_products": "1"},
        "groups": {
            "General": [
                ("Homepage", "https://www.arlo.com/en_gb/home", "standard"),
                ("Service plans", "https://www.arlo.com/en_gb/serviceplans", "plans"),
                ("Bestsellers", "https://www.arlo.com/en_gb/bestsellers", "standard"),
                ("Offers", "https://www.arlo.com/en_gb/offers", "standard"),
                ("Outlet store", "https://www.arlo.com/en_gb/outlet-store", "standard"),
                ("Refer a friend", "https://www.arlo.com/en_gb/refer-a-friend", "standard"),
            ],
            "Shop & Products": [
                ("Doorbells", "https://www.arlo.com/en_gb/doorbells", "listing"),
                ("Cameras", "https://www.arlo.com/en_gb/cameras", "listing"),
                ("Bundles", "https://www.arlo.com/en_gb/bundles", "listing"),
            ],
        },
    },
    {
        "key": "apple",
        "name": "Apple",
        "base_url": "https://www.apple.com/uk/",
        "settings": {"browser_channel": "chrome", "export_products": "1"},
        "groups": {
            "General": [
                ("Homepage", "https://www.apple.com/uk/", "standard"),
                ("Home app", "https://www.apple.com/uk/home-app/", "sliders"),
                ("Home accessories", "https://www.apple.com/uk/shop/home/accessories", "sliders"),
            ],
            "Shop & Products": [
                ("Home security", "https://www.apple.com/uk/shop/home/accessories/home-security", "listing"),
                ("Apple Home Collection", "https://www.apple.com/uk/shop/home/accessories/apple-home-collection", "listing"),
            ],
        },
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
    order = 0
    for group_pos, (group, rows) in enumerate(seed.get("groups", {}).items(), 1):
        gid = conn.execute("INSERT INTO url_groups (provider_id, name, sort_order) VALUES (?,?,?)",
                           (pid, group, group_pos)).lastrowid
        for name, url, page_type in rows:
            order += 1
            conn.execute(
                "INSERT INTO provider_urls (provider_id, group_id, name, url, page_type, sort_order) "
                "VALUES (?,?,?,?,?,?)", (pid, gid, name, url, page_type, order))
    path = os.path.join(DOCS_DIR, seed.get("excel", ""))
    if seed.get("excel") and os.path.exists(path):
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
        if "paused" not in {r["name"] for r in conn.execute("PRAGMA table_info(runs)")}:
            conn.execute("ALTER TABLE runs ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
        if "progress" not in {r["name"] for r in conn.execute("PRAGMA table_info(runs)")}:
            conn.execute("ALTER TABLE runs ADD COLUMN progress TEXT NOT NULL DEFAULT ''")
        # EE used to have a page type for every capture script; now the URL picks the script
        conn.execute(
            "UPDATE provider_urls SET page_type = CASE page_type WHEN 'ee_phone' THEN 'product' "
            "WHEN 'ee_sim_only' THEN 'sim_only' WHEN 'ee_gallery' THEN 'list' WHEN 'ee_wearables' THEN 'list' "
            "WHEN 'ee_brand_gallery' THEN 'list' ELSE 'standard' END WHERE substr(page_type, 1, 3) = 'ee_'")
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
