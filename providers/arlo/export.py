"""Arlo product details for the CSV export (one row per product detail page, same columns as Tapo)."""
import re
from datetime import datetime
from urllib.parse import urlparse

from ..tapo.export import COLUMNS, FILE_NAME, write_row  # noqa: F401  (same sheet format as the other providers)

PROVIDER = "Arlo"
MANUFACTURER = "Arlo"

# what the product page says, field by field
PAGE_JS = """() => {
  const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
  const txt = (sel, root) => clean(((root || document).querySelector(sel) || {}).textContent);
  const all = sel => [...document.querySelectorAll(sel)].map(e => clean(e.textContent)).filter(Boolean);
  let description = '';
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    try { const d = JSON.parse(s.textContent);
          if (/^Product/.test(d['@type'] || '') && d.description) { description = d.description; break; } } catch (e) {}
  }
  if (description) {        // it can hold tags and entities
    const doc = new DOMParser().parseFromString(description, 'text/html');
    description = clean(new DOMParser().parseFromString(doc.body.textContent, 'text/html').body.textContent);
  }
  const plans = [...document.querySelectorAll('.cmp-sec-plan-select__plan-item')].map(p => ({
    title: txt('.cmp-sec-plan-select__plan-title', p), price: txt('.cmp-sec-plan-select__plan-price', p),
    note: txt('.cmp-sec-plan-select__plan-note', p)})).filter(p => p.title && p.price);
  const body = document.body.textContent || '';
  return {
    name: txt('.cmp-prod-info__prod-title') || txt('h1'),
    kit: txt('.cmp-kit-selector__label.active'),
    sku: txt('.cmp-prod-info__prod-pretitle--sku').replace(/[()]/g, '').trim(),
    status: txt('.cmp-prod-info__prod-pretitle--status'),
    price: txt('.cmp-price-cta__price'),
    badge: txt('.cmp-prod-info__promo-text'),
    disclaimer: txt('.cmp-prod-info__disclaimer'),
    signup: (body.match(/Sign up (and|&) Save \\d+%/i) || [''])[0],
    terms: clean(((txt('.cmp-sec-plan-select').match(/Only available to new customers.*?my\\.arlo\\.com/i)) || [''])[0]),
    plans, description,
    highlights: all('.cmp-prod-info__highlights li'),
    included: all('.cmp-prod-info__list-item'),
  };
}"""

_PRICE = re.compile(r"£\s?(\d[\d,]*(?:\.\d{1,2})?)")


def prices(text):
    """(promotional, standard): the lowest and the highest amount shown, or one price for both."""
    found = sorted({float(p.replace(",", "")) for p in _PRICE.findall(text or "")})
    if not found:
        return "-", "-"
    return f"£{found[0]:.2f}", f"£{found[-1]:.2f}"


def category_for(name, url):
    if "/bundles/" in urlparse(url or "").path:
        return "Bundle"
    n = (name or "").lower()
    if "doorbell" in n:
        return "Video Doorbell"
    if "indoor" in n:
        return "Indoor/Outdoor Camera" if "outdoor" in n else "Indoor Camera"
    return "Outdoor Camera"


def product_name(data):
    """The page's title; a pack of several cameras has the pack after it, so its row can be told apart."""
    name, kit = data.get("name") or "", data.get("kit") or ""
    if kit and not re.match(r"(1|one|single)\b", kit, re.I) and kit.lower() not in name.lower():
        name += f" - {kit}"
    return name


def promotion(data, promo_price, standard, campaign=""):
    parts = [campaign.strip()] if campaign.strip() else []
    badge = data.get("badge") or ""
    percent = re.fullmatch(r"-\s?(\d+)\s?%", badge)
    if percent:
        parts.append(f"Save {percent.group(1)}%")
    elif re.search(r"\bsave\b|%|\bnew\b|\boffer\b", badge, re.I):
        parts.append(badge)
    elif promo_price != standard:
        saved = float(standard[1:]) - float(promo_price[1:])
        parts.append(f"Save £{saved:.2f}")
    if data.get("disclaimer"):
        parts.append(data["disclaimer"])
    included = data.get("included") or []
    if any(re.search(r"secure.*trial", i, re.I) for i in included):
        parts.append("Arlo Secure Trial Included")
    if data.get("signup"):
        parts.append(data["signup"])
    plans = [f"{p['title']} {p['price']}" + (f", {p['note']}" if p.get("note") else "") for p in data.get("plans") or []]
    if plans:
        text = "Secure Plans options: " + " & ".join(plans)
        if data.get("terms"):
            text += ". " + data["terms"]
        parts.append(text)
    return " || ".join(parts) or "-"


def description(data):
    parts = []
    if data.get("description"):
        parts.append("Product Description: " + data["description"])
    if data.get("highlights"):
        parts.append(", ".join(data["highlights"]))
    if data.get("included"):
        parts.append("What's included: " + ", ".join(data["included"]))
    return " || ".join(parts) or "-"


def build_row(data, url, campaign="", today=None):
    name = product_name(data)
    status = data.get("status") or ""
    if re.search(r"out of stock|sold out", status, re.I):
        promo_price = standard = "Out of stock"
        offer = "-"
    else:
        promo_price, standard = prices(data.get("price"))
        offer = promotion(data, promo_price, standard, campaign)
    return {
        "Date": (today or datetime.now()).strftime("%d/%m/%Y"),
        "Provider": PROVIDER,
        "Manufacturer": MANUFACTURER,
        "Product Name": name,
        "Model Name (SKU)": data.get("sku") or "-",
        "Product Category": category_for(name, url),
        "Promotional Price": promo_price,
        "Standard Price": standard,
        "Promotion": offer,
        "Description": description(data),
    }


def add_product(ctx, url):
    """Read the product page the browser is on and add its row to the run's CSV."""
    if not ctx.setting_on("export_products", False):
        return
    try:
        data = ctx.page.evaluate(PAGE_JS)
        if not data.get("name"):
            raise RuntimeError("no product name on the page")
        row = build_row(data, url, ctx.settings.get("export_campaign") or "")
        if write_row(ctx.out_dir, row, job=ctx.job, earliest=True):
            ctx.log(f"Product details added to {FILE_NAME}: {row['Product Name']}")
    except Exception as exc:  # the screenshot is still taken
        ctx.log(f"Product details not exported for {url}: {exc}", "WARNING")
