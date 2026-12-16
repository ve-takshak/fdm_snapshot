"""Apple product details for the CSV export (one row per product detail page, same columns as Arlo and Tapo)."""
import re
from datetime import datetime

from ..tapo.export import FILE_NAME, write_row  # same sheet format as the other providers

PROVIDER = "Apple"

# what the product page says: its structured product data and the text of "Product Information"
PAGE_JS = """() => {
  const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
  let product = null, crumbs = [];
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    try {
      const d = JSON.parse(s.textContent);
      if (d['@type'] === 'Product' && !product) product = d;
      if (d['@type'] === 'BreadcrumbList') crumbs = (d.itemListElement || []).map(i => clean(i.name));
    } catch (e) {}
  }
  if (!product) return null;
  const offer = [].concat(product.offers || [])[0] || {};
  const head = document.querySelector('.rf-pdp-productinformation-accordion');
  const info = head && document.getElementById(head.getAttribute('aria-controls'));
  const meta = document.querySelector('meta[name="description"]');
  return {
    name: clean(product.name), brand: clean((product.brand || {}).name), sku: clean(offer.sku),
    price: offer.price, availability: offer.availability || '', crumbs,
    info: info ? info.innerText : '', meta: clean(meta && meta.content),
  };
}"""

# the headings inside "Product Information", in page order
HEADINGS = ["Overview", "Highlights", "What’s in the Box", "Tech Specs", "System Requirements",
            "Manufacturer Information"]


def info_sections(text):
    """{heading: its text on one line}. A heading is a line of its own."""
    out, current = {}, None
    for line in (text or "").splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        if line in HEADINGS and line not in out:
            current = line
            out[current] = []
        elif current:
            out[current].append(line)
    return {k: v for k, v in out.items() if v}


def description(data):
    found = info_sections(data.get("info"))
    parts = []
    if found.get("Overview"):
        parts.append("Product Description: " + " ".join(found["Overview"]))
    elif data.get("meta"):
        parts.append("Product Description: " + data["meta"])
    if found.get("Highlights"):
        parts.append(" ".join(found["Highlights"]))
    if found.get("What’s in the Box"):
        parts.append("What's included: " + ", ".join(found["What’s in the Box"]))
    return " || ".join(parts) or "-"


def category_for(crumbs, fallback=""):
    """The deepest category in the breadcrumb (its last entry is the product itself)."""
    above = [c for c in (crumbs or [])[:-1] if c and c.lower() not in ("home", "home accessories")]
    return above[-1] if above else (fallback or "-")


def build_row(data, listing="", campaign="", today=None):
    try:
        price = f"£{float(str(data.get('price')).replace(',', '')):.2f}"
    except ValueError:
        price = "-"
    offer = campaign.strip() or "-"
    if re.search(r"OutOfStock|SoldOut|Discontinued", data.get("availability") or "", re.I):
        price, offer = "Out of stock", "-"
    return {
        "Date": (today or datetime.now()).strftime("%d/%m/%Y"),
        "Provider": PROVIDER,
        "Manufacturer": data.get("brand") or "Apple",
        "Product Name": data["name"],
        "Model Name (SKU)": data.get("sku") or "-",
        "Product Category": category_for(data.get("crumbs"), listing),
        "Promotional Price": price,     # Apple shows one price; there is no was-price
        "Standard Price": price,
        "Promotion": offer,
        "Description": description(data),
    }


def add_product(ctx, url, listing=""):
    """Read the product page the browser is on and add its row to the run's CSV."""
    if not ctx.setting_on("export_products", False):
        return
    try:
        data = ctx.page.evaluate(PAGE_JS)
        if not data or not data.get("name"):
            raise RuntimeError("no product details on the page")
        row = build_row(data, listing, ctx.settings.get("export_campaign") or "")
        if write_row(ctx.out_dir, row, job=ctx.job, earliest=True):
            ctx.log(f"Product details added to {FILE_NAME}: {row['Product Name']}")
    except Exception as exc:  # the screenshot is still taken
        ctx.log(f"Product details not exported for {url}: {exc}", "WARNING")
