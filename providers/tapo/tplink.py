"""Looking a product up on the TP-Link UK site (https://www.tp-link.com/uk/).

For a Tapo product the store no longer shows: search the model, open its product page, take a picture of
it. A "Buy Now" button there means somebody still sells it: click it, take a picture of the list of shops
that opens, and put the shop in the sheet's Promotion column (one shop: its name, several: "Shop with
retailers"). No button means the product really is out of stock.
"""
import re
from urllib.parse import quote, urlparse

from . import export, home, sheets

SITE = "https://www.tp-link.com/uk/"
SECTION = "tplink"

BRAND_STORE = "TP-Link Brand Store"      # the Tapo store this tool already tracks
ONE_SHOP = "Available at {}"
MANY_SHOPS = "Shop with retailers"
NOT_FOUND = "Not found on tp-link.com"
NO_BUY_BUTTON = "-"
KEEP_PROMOTION = ("coming soon", "end of life")      # what the old sheet said that is still true

# what gets in the way, in the order it has to be closed (the region question hides the cookie dialog)
POPUPS = ["button.tp-local-close", "button.tp-cookie-accept-all", ".widget-sticker-right-bottom-close",
          "button.widgets-top-banner-close"]

SHOPS_JS = """() => [...document.querySelectorAll('.tp-dialog-content')]
  .filter(d => d.offsetParent && !/looking for/i.test(d.innerText))
  .flatMap(d => [...d.querySelectorAll('a[href]')].map(a => (a.getAttribute('href') || '').trim()))
  .filter(h => /^https?:/i.test(h))"""

# where the top of a product page ends: its details block, then this many of the sections that follow it
SECTIONS_AFTER_DETAILS = 2

TOP_JS = """(more) => {
  const basic = document.querySelector('.product-info-basic');
  const y = e => e.getBoundingClientRect().top + scrollY;
  const bottom = e => e.getBoundingClientRect().bottom + scrollY;
  const start = basic ? bottom(basic) : 1100;
  const sections = [...document.querySelectorAll('.product-info section')]
    .filter(e => !e.parentElement.closest('section') && e.getBoundingClientRect().height > 100 && y(e) >= start - 5)
    .sort((a, b) => y(a) - y(b)).slice(0, more);
  const end = sections.length ? Math.max(...sections.map(bottom)) : start + 1200;
  return [document.documentElement.clientWidth, Math.ceil(Math.max(end, 900))];
}"""

LINKS_JS = "() => [...new Set([...document.querySelectorAll('a[href]')].map(a => a.href))]"


def base_model(sku):
    """The model without its hardware version or what is sold with it: "Tapo C100 V4.2" -> "Tapo C100"."""
    model = re.sub(r"\s*\+.*$", "", (sku or "").strip())
    return re.sub(r"\s+v\d+(\.\d+)*\s*$", "", model, flags=re.I).strip()


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def queries(sku):
    """What to type into the search, most specific first."""
    model = base_model(sku)
    found = [model]
    plain = re.sub(r"\s+kit$", "", model, flags=re.I)
    if plain != model:
        found.append(plain)
    return found


def candidate_slugs(sku):
    """The last part of the product page address the model can have, best first."""
    s = slug(base_model(sku))
    found = [s]
    if s.endswith("-kit"):
        found.append(s[: -len("-kit")])
    found.append(s[len("tapo-"):] if s.startswith("tapo-") else "tapo-" + s)
    return list(dict.fromkeys(x for x in found if x))


def pick_product_link(links, sku):
    """The product page among the links of a search result, or None."""
    pages = []
    for href in links:
        path = urlparse(href).path.strip("/").split("/")
        if len(path) >= 3 and path[0] == "uk" and path[1] not in ("support", "search", "where-to-buy", "blog"):
            pages.append((path[-1], href))
    for wanted in candidate_slugs(sku):
        for last, href in pages:
            if last == wanted:
                return href.split("#")[0]
    return None


def shop_name(href):
    host = (urlparse(href).netloc or "").lower()
    host = host[4:] if host.startswith("www.") else host
    if "amazon" in host:
        return "Amazon"
    if host.endswith("store.tapo.com") or "store.tp-link" in host:
        return BRAND_STORE
    parts = host.split(".")
    main = parts[-3] if len(parts) >= 3 and parts[-2] in ("co", "com", "org") else parts[-2] if len(parts) >= 2 else host
    return main.capitalize()


def promotion_for_shops(hrefs):
    names = list(dict.fromkeys(shop_name(h) for h in hrefs))
    if len(names) == 1:
        return ONE_SHOP.format(names[0])
    return MANY_SHOPS


def clear_popups(page):
    """Close the cookie dialog, the "From <country>?" question and the corner adverts, if they are there."""
    for _ in range(2):
        for selector in POPUPS:
            try:
                button = page.locator(selector + ":visible").first    # the page has a hidden twin of some
                if button.is_visible():
                    button.click(timeout=2000)
                    page.wait_for_timeout(400)
            except Exception:
                pass


def _find_product(ctx, sku):
    base = (ctx.settings.get("tplink_url") or SITE).rstrip("/") + "/"
    for query in queries(sku):
        ctx.goto(base + "search/?q=" + quote(query), settle_ms=2000)
        clear_popups(ctx.page)
        for _ in range(10):         # the results are drawn a moment after the page opens
            link = pick_product_link(ctx.page.evaluate(LINKS_JS), sku)
            if link:
                return link
            ctx.page.wait_for_timeout(1000)
    return None


def _shops(ctx, sku, button):
    """Click Buy Now, take a picture of the list of shops, close it. Returns the links of the shops."""
    page = ctx.page
    page.evaluate("window.scrollTo(0, 0)")
    button.click(timeout=8000)
    hrefs = []
    for _ in range(8):
        hrefs = page.evaluate(SHOPS_JS)
        if hrefs:
            break
        page.wait_for_timeout(500)
    ctx.shot(f"{sku} - TP-Link Buy Now", SECTION, full_page=False)
    if not hrefs:
        ctx.log(f"{sku}: Buy Now opened no list of shops", "WARNING")
    try:
        page.locator(".tp-dialog-close").first.click(timeout=2000)
    except Exception:
        pass
    return hrefs


def missing_on_store_row(item, other_shops):
    """The Brand Store link leads nowhere (404, or the store's home page): the store does not sell it, so the
    old sheet's row is kept with Out of stock prices (and "Shop with retailers" if other shops list it)."""
    row = sheets.lookup_row(item, MANY_SHOPS if other_shops else NO_BUY_BUTTON)
    row[sheets.PROMO_PRICE] = row[sheets.STD_PRICE] = "Out of stock"
    return row


def from_brand_store(ctx, item, href, other_shops):
    """The product is on the Tapo store (the TP-Link Brand Store): open it there, take the picture and read its
    price and promotion like any Tapo run does. Other shops are never opened.

    Returns the row, or None when the store has no such product page (the link gives a 404 or sends the visitor
    to the store's home page)."""
    sku = item[sheets.SKU]
    saved = (ctx.reveal_js, ctx.paste_frames, ctx.frame_hide_css)
    ctx.reveal_js, ctx.paste_frames, ctx.frame_hide_css = home.REVEAL_JS, True, home.HEADER_HIDE_CSS
    try:
        href = href.split("#")[0]
        home.open_page(ctx, href)
        home.open_everything(ctx)
        handle = urlparse(href).path.rstrip("/").rsplit("/", 1)[-1]
        feed = ctx.page.evaluate(export.FEED_JS, handle)
        if not feed or not urlparse(ctx.page.url).path.startswith("/products/"):
            ctx.log(f"{sku}: the Brand Store has no product page for it ({ctx.page.url})", "WARNING")
            ctx.shot(f"{sku} - Tapo store page not found", SECTION, full_page=False)
            return None
        dom = ctx.page.evaluate(export.PAGE_JS)
        row = export.build_row(feed, dom, "", ctx.settings.get("export_campaign") or "")
        home.full_page(ctx, f"{sku} - Tapo store product page", SECTION)
    finally:
        ctx.reveal_js, ctx.paste_frames, ctx.frame_hide_css = saved
    # the old sheet's model name is kept, so the row can be matched with it; the rest is today's data
    row[sheets.SKU] = item[sheets.SKU]
    row[sheets.CATEGORY] = row[sheets.CATEGORY] or item.get(sheets.CATEGORY, "")
    row["Description"] = row["Description"] or item.get("Description", "")
    if other_shops:     # sold elsewhere too
        row[sheets.PROMOTION] = " || ".join(x for x in (row[sheets.PROMOTION] if row[sheets.PROMOTION] != "-" else "",
                                                        MANY_SHOPS) if x)
    return row


def shot_top_of_page(ctx, label):
    """A picture of the top of the product page only: the details and the first sections under them."""
    page = ctx.page
    width, height = page.evaluate(TOP_JS, SECTIONS_AFTER_DETAILS)
    y = 0
    while y < height:                       # scroll down to there, so its images are loaded
        ctx.check_cancel()
        page.evaluate(f"window.scrollTo(0, {y})")
        page.wait_for_timeout(350)
        y += 450
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(600)
    clear_popups(page)
    height = page.evaluate(TOP_JS, SECTIONS_AFTER_DETAILS)[1]      # the page may have settled differently
    ctx.shot(label, SECTION, clip={"x": 0, "y": 0, "width": width, "height": height})


def lookup(ctx, item):
    """Look one product of the old sheet up on tp-link.com, take the pictures, add its row to the lookup CSV."""
    sku = item[sheets.SKU]
    ctx.log(f"--- tp-link.com: {sku}")
    link = _find_product(ctx, sku)
    if not link:
        ctx.shot(f"{sku} - TP-Link search (not found)", SECTION, full_page=False)
        promotion = NOT_FOUND
    else:
        ctx.goto(link, settle_ms=3000)
        clear_popups(ctx.page)
        button = ctx.page.locator("a.tp-btn-brand:visible", has_text="Buy Now").first
        has_button = button.count() > 0
        shot_top_of_page(ctx, f"{sku} - TP-Link product page")
        clear_popups(ctx.page)
        if has_button:
            hrefs = _shops(ctx, sku, button)
            brand = next((h for h in hrefs if shop_name(h) == BRAND_STORE), None)
            if brand:
                others = [h for h in hrefs if shop_name(h) != BRAND_STORE]
                row = from_brand_store(ctx, item, brand, others)
                if row is None:
                    row = missing_on_store_row(item, others)
                    sheets.add_found(ctx.out_dir, row)
                    ctx.log(f"{sku}: not on the Tapo store any more: Out of stock, {row[sheets.PROMOTION]}")
                    return
                sheets.add_found(ctx.out_dir, sheets.lookup_row(item, row[sheets.PROMOTION], row))
                ctx.log(f"{sku}: on the Tapo store ({row[sheets.PROMO_PRICE]}): {row[sheets.PROMOTION]}")
                return
            promotion = promotion_for_shops(hrefs)
        else:
            old = (item.get(sheets.PROMOTION) or "").strip()
            promotion = old if old.lower() in KEEP_PROMOTION else NO_BUY_BUTTON
    sheets.add_found(ctx.out_dir, sheets.lookup_row(item, promotion))
    ctx.log(f"{sku}: {promotion} (added to the sheet)")
