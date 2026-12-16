"""Tapo product details for the CSV export (one row per product page visited)."""
import csv
import itertools
import json
import os
import re
import threading
from datetime import datetime

COLUMNS = ["Date", "Provider", "Manufacturer", "Product Name", "Model Name (SKU)", "Product Category",
           "Promotional Price", "Standard Price", "Promotion", "Description"]
FILE_NAME = "products.csv"
PROVIDER = "TP-Link"
MANUFACTURER = "Tapo"

# the store's own product data (price in pence, regular price, SKU, stock, tags)
FEED_JS = """async handle => {
  try { const r = await fetch('/products/' + handle + '.js'); if (!r.ok) return null; return await r.json(); }
  catch (e) { return null; }
}"""

# what the visitor sees on the page
PAGE_JS = """() => {
  const txt = el => el ? (el.textContent || '').replace(/\\s+/g, ' ').trim() : '';
  const body = document.body.innerText || '';
  const earn = (body.match(/Earn [\\d,]+ Points with Tapo Rewards[^\\n]*/) || [''])[0].trim();
  const save = (body.match(/Save (\\d+)%/) || ['', ''])[1];
  const highlights = [...document.querySelectorAll('.highlight-content')].map(txt).filter(Boolean);
  return {title: document.title.trim(), h1: txt(document.querySelector('h1')), earn, save, highlights,
          breadcrumb: [...document.querySelectorAll('[class*="breadcrumb"] a')].map(a => a.innerText.trim())};
}"""

_LOCK = threading.Lock()
_SEEN = {}   # csv path -> names already written (a product can be in several collections)
ORDER_FILE = "products-order.json"   # where each product of the sheet comes in the run's screenshots
_ORDER = {}  # csv path -> {"sku|name": [position of the page in the run's list, order within the run]}
_TICKS = itertools.count(1)


def money(pence):
    return f"£{pence / 100:.2f}"


def breadcrumb_category(breadcrumb):
    """The deepest category in the page's breadcrumb links ("Home / All Tapo Products / ... / <category>")."""
    names = [(part or "").strip().strip("/").strip() for part in breadcrumb or []]
    names = [n for n in names if n and n.lower() not in ("home", "all tapo products")]
    return names[-1] if names else ""


def category_for(name, tags, product_type, collection_url=""):
    """For a page with no breadcrumb: from the product's name and tags; cameras by their collection."""
    text = " ".join([name or "", product_type or "", " ".join(tags or [])]).lower()
    if "indoor/outdoor" in text or "indoor / outdoor" in text:
        return "Indoor/Outdoor Camera"
    for word, category in (("doorbell", "Video Doorbell"), ("motion sensor", "Motion Sensor"),
                           ("contact sensor", "Contact Sensor"), ("leak", "Leak Sensor")):
        if word in text:
            return category
    where = (collection_url or "").lower()
    if "camera" in text or "cam" in text.split() or "camera" in where:
        if "outdoor" in where:
            return "Outdoor Camera"
        if "indoor" in where:
            return "Indoor Camera"
    return product_type or ""


def build_row(feed, dom, collection_url="", campaign="", today=None):
    """One CSV row from the product feed and what the page shows."""
    feed = feed or {}
    dom = dom or {}
    variants = feed.get("variants") or [{}]
    first = variants[0]
    prices = [v["price"] for v in variants if v.get("price") is not None]
    price = min(prices) if prices else None
    compare = max([v.get("compare_at_price") or 0 for v in variants] or [0])
    in_stock = any(v.get("available") for v in variants) if feed else True
    name = dom.get("title") or feed.get("title") or dom.get("h1") or ""
    if not in_stock:
        promo_price = standard = "Out of stock"
        promotion = "-"
    else:
        promo_price = money(price) if price is not None else ""
        standard = money(compare) if compare and price is not None and compare > price else promo_price
        parts = [campaign.strip()] if campaign.strip() else []
        save = dom.get("save")
        if not save and compare and price is not None and compare > price:
            save = str(round((compare - price) * 100 / compare))
        if save:
            parts.append(f"Save {save}%")
        if dom.get("earn"):
            parts.append(dom["earn"])
        promotion = " || ".join(parts) or "-"
    return {
        "Date": (today or datetime.now()).strftime("%d/%m/%Y"),
        "Provider": PROVIDER,
        "Manufacturer": MANUFACTURER,
        "Product Name": name,
        "Model Name (SKU)": (first.get("sku") or "").strip(),
        "Product Category": (breadcrumb_category(dom.get("breadcrumb"))
                             or category_for(name, feed.get("tags"), feed.get("type"), collection_url)),
        "Promotional Price": promo_price,
        "Standard Price": standard,
        "Promotion": promotion,
        "Description": " ".join(dom.get("highlights") or []),
    }


def forget(out_dir, file_name=FILE_NAME):
    """The file was deleted: what was remembered about it is not true any more."""
    with _LOCK:
        _SEEN.pop(os.path.join(out_dir, file_name), None)


def _order_key(row):
    return f'{row.get("Model Name (SKU)")}|{row.get("Product Name")}'


def _order_of(out_dir):
    path = os.path.join(out_dir, FILE_NAME)
    if path not in _ORDER:
        try:
            with open(os.path.join(out_dir, ORDER_FILE), encoding="utf-8") as f:
                _ORDER[path] = json.load(f)
        except (OSError, ValueError):
            _ORDER[path] = {}
    return _ORDER[path]


def _sort_sheet(out_dir):
    """Rows in the order of the screenshots (page after page in the URL list, products as visited);
    rows with no place there (products looked up on tp-link.com) stay below them, in the order added."""
    path = os.path.join(out_dir, FILE_NAME)
    order = _order_of(out_dir)
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    ranked = sorted(rows, key=lambda r: tuple(order.get(_order_key(r), (float("inf"), 0))))
    if ranked != rows:
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(ranked)


def _place(out_dir, row, job):
    """Record where the row's screenshot comes, and put the sheet in that order."""
    order = _order_of(out_dir)
    order[_order_key(row)] = [job, next(_TICKS)]
    with open(os.path.join(out_dir, ORDER_FILE), "w", encoding="utf-8") as f:
        json.dump(order, f)
    _sort_sheet(out_dir)


def write_row(out_dir, row, file_name=FILE_NAME, job=None, earliest=False):
    """Add the row to the run's CSV (created with its header first). A product already in it is not added again.

    job: the position of the page being captured in the run's list. A row given one is put in the sheet at
    the place its screenshot has; a row without it (a tp-link.com lookup) goes after those.
    earliest: a product that is in the sheet already, but is now met on a page earlier in the list (another
    browser got to it first), moves up to that page's place.
    """
    path = os.path.join(out_dir, file_name)
    key = (row["Model Name (SKU)"], row["Product Name"])
    with _LOCK:
        if path not in _SEEN:
            _SEEN[path] = set()
            if os.path.exists(path):
                with open(path, newline="", encoding="utf-8-sig") as f:
                    _SEEN[path] = {(r.get("Model Name (SKU)"), r.get("Product Name")) for r in csv.DictReader(f)}
        if key in _SEEN[path]:
            if earliest and job is not None and file_name == FILE_NAME:
                placed = _order_of(out_dir).get(_order_key(row))
                if placed and job < placed[0]:
                    _place(out_dir, row, job)
            return False
        new = not os.path.exists(path)
        # a byte order mark so Excel shows pound signs and symbols right
        with open(path, "a", newline="", encoding="utf-8-sig" if new else "utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            if new:
                writer.writeheader()
            writer.writerow(row)
        _SEEN[path].add(key)
        if job is not None and file_name == FILE_NAME:
            _place(out_dir, row, job)
        return True


def add_product(ctx, href, collection_url=""):
    """Read the product page the browser is on and add its row to the run's CSV."""
    handle = href.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    feed = ctx.page.evaluate(FEED_JS, handle)
    dom = ctx.page.evaluate(PAGE_JS)
    row = build_row(feed, dom, collection_url, ctx.settings.get("export_campaign") or "")
    if write_row(ctx.out_dir, row, job=ctx.job):
        ctx.log(f"Product details added to {FILE_NAME}: {row['Product Name']}")
