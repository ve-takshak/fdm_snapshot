"""Sky product details for the CSV export (one row per product that has a "Learn more" pop-up)."""
import re
from datetime import datetime

from ..tapo.export import COLUMNS, FILE_NAME, write_row  # noqa: F401  (same sheet format as the other providers)

PROVIDER = "Sky"
MANUFACTURER = "Sky"

# The model names Sky does not show on its pages; the ones known from the sample sheet.
KNOWN_SKUS = {"smart doorbell with chime": "Sky SmartCam"}

_PRICE = re.compile(r"£\s?(\d[\d,]*(?:\.\d{1,2})?)")
_NOTE = re.compile(r"^you.?ll need a smart home plan", re.I)


def money(value):
    return f"£{float(value.replace(',', '')):.2f}"


def prices(card_text):
    """(promotional, standard) from the card: its first price. The card shows one price, so both are the same."""
    found = _PRICE.search(card_text or "")
    if not found:
        return "-", "-"
    one = money(found.group(1))
    return one, one


def category_for(name):
    n = (name or "").lower()
    for word, category in (("bundle", "Bundle"), ("doorbell", "Video Doorbell"), ("indoor camera", "Indoor Camera"),
                           ("motion", "Motion Sensor"), ("leak", "Leak Sensor"), ("contact", "Contact Sensor")):
        if word in n:
            return category
    return ""


def split_popup(popup_text):
    """(name, description). The name is the first line after "Close". The description is the "Features" part:
    its lines joined as they come (non-breaking spaces turned into spaces), without the "you'll need a plan" note."""
    lines = [l for l in (popup_text or "").split("\n")]
    lines = [l for l in lines if l.strip()]
    if lines and lines[0].strip().lower() == "close":
        lines = lines[1:]
    name = " ".join(lines[0].split()) if lines else ""
    body = lines[1:]
    for i, l in enumerate(body):
        if l.strip().lower() == "features":
            body = body[i:]
            break
    body = [l.replace("\xa0", " ") for l in body if not _NOTE.match(l.strip())]
    return name, "".join(body).strip() or "-"


def build_row(name, card_text, description, campaign="", today=None):
    promo_price, standard = prices(card_text)
    return {
        "Date": (today or datetime.now()).strftime("%d/%m/%Y"),
        "Provider": PROVIDER,
        "Manufacturer": MANUFACTURER,
        "Product Name": name,
        "Model Name (SKU)": KNOWN_SKUS.get(name.lower(), "-"),
        "Product Category": category_for(name),
        "Promotional Price": promo_price,
        "Standard Price": standard,
        "Promotion": campaign.strip() or "-",
        "Description": description or "-",
    }


def write_items(ctx, items):
    """Add the collected products ({name: item}) to the run's CSV."""
    if not ctx.setting_on("export_products", False):
        return
    for item in items.values():
        try:
            row = build_row(item["name"], item["card"], item["description"], ctx.settings.get("export_campaign") or "")
            if write_row(ctx.out_dir, row):
                ctx.log(f"Product details added to {FILE_NAME}: {row['Product Name']}")
        except Exception as exc:  # the screenshots are still taken
            ctx.log(f"Product details not exported for {item.get('name')}: {exc}", "WARNING")
