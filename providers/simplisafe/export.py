"""SimpliSafe product details for the CSV export (same columns as Tapo; one row per product, none twice)."""
import re
from datetime import datetime

from ..tapo.export import COLUMNS, FILE_NAME, write_row     # the same sheet layout and writer

PROVIDER = "SimpliSafe"
MANUFACTURER = "SimpliSafe"

# The product's card (the block around its button) and the pop-up it opened, if any.
READ_JS = """sel => {
  const b = document.querySelector(sel);
  if (!b) return null;
  let card = b;
  while (card.parentElement && card.parentElement !== document.body
         && !(card.querySelector('h1, h2, h3, h4') && card.getBoundingClientRect().height > 100)) card = card.parentElement;
  const dialogs = [...document.querySelectorAll('*')].filter(e => {
    if (e.closest('#onetrust-consent-sdk')) return false;
    const s = getComputedStyle(e), r = e.getBoundingClientRect();
    return (s.position === 'fixed' || e.getAttribute('role') === 'dialog' || e.getAttribute('aria-modal') === 'true')
      && r.width > 250 && r.height > 200 && s.visibility !== 'hidden' && s.display !== 'none';
  }).sort((x, y) => y.getBoundingClientRect().height * y.getBoundingClientRect().width
                  - x.getBoundingClientRect().height * x.getBoundingClientRect().width);
  const h = card.querySelector('h1, h2, h3, h4');
  return {name: h ? h.innerText.trim().replace(/\\s+/g, ' ') : '', card: card.innerText || '',
          popup: dialogs.length ? dialogs[0].innerText : ''};
}"""

_PRICE = re.compile(r"£\s?\d[\d,]*(?:\.\d{2})?")
_NOISE = re.compile(r"^(add to (cart|basket)( \(.*\))?|see details|close|[x×]|checkout|remove|quantity|\d+|[-+])$", re.I)

CATEGORIES = (("outdoor", "Outdoor Camera"), ("indoor camera", "Indoor Camera"), ("doorbell", "Video Doorbell"),
              ("motion", "Motion Sensor"), ("entry", "Contact Sensor"), ("water", "Leak Sensor"),
              ("glassbreak", "Glassbreak Sensor"), ("panic", "Panic Button"), ("keypad", "Keypad"),
              ("base station", "Base Station"), ("bell box", "Siren"))


def category_for(name):
    low = (name or "").lower()
    for word, category in CATEGORIES:
        if word in low:
            return category
    return ""


def money(text):
    """'£159.99' -> (159.99, '£159.99'): the number, to compare, and the text, with two decimals."""
    value = float(re.sub(r"[^\d.]", "", text) or 0)
    return value, f"£{value:.2f}"


def prices(card_text):
    """(promotional, standard) from the amounts on the card: the lowest and the highest, or one price for both."""
    found = sorted({money(p) for p in _PRICE.findall(card_text or "")})
    if not found:
        return "-", "-"
    return found[0][1], found[-1][1]


def description(popup_text, name):
    """The pop-up's text as one line: its lines, leaving out the name, prices and buttons."""
    lines = []
    for line in (popup_text or "").splitlines():
        line = " ".join(line.split())
        if not line or _NOISE.match(line) or _PRICE.fullmatch(line) or line.lower() == (name or "").lower():
            continue
        if line not in lines:
            lines.append(line)
    return ", ".join(lines) or "-"


def build_row(data, name, campaign="", today=None):
    data = data or {}
    name = name or data.get("name") or ""
    promo_price, standard = prices(data.get("card"))
    return {
        "Date": (today or datetime.now()).strftime("%d/%m/%Y"),
        "Provider": PROVIDER,
        "Manufacturer": MANUFACTURER,
        "Product Name": name,
        "Model Name (SKU)": "-",
        "Product Category": category_for(name),
        "Promotional Price": promo_price,
        "Standard Price": standard,
        "Promotion": campaign.strip() or "-",
        "Description": description(data.get("popup"), name),
    }


def add_product(ctx, name, selector):
    """Read the product whose button matches `selector` (and its pop-up, if one is open) into the run's CSV."""
    if not ctx.setting_on("export_products", False):
        return
    try:
        data = ctx.page.evaluate(READ_JS, selector)
        if not data:
            return
        row = build_row(data, name, ctx.settings.get("export_campaign") or "")
        if write_row(ctx.out_dir, row):
            ctx.log(f"Product details added to {FILE_NAME}: {row['Product Name']}")
    except Exception as exc:  # the screenshots are still taken
        ctx.log(f"Product details not exported for {name}: {exc}", "WARNING")
