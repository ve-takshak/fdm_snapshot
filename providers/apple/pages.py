"""Apple UK pages: the whole page with every collapsible section open; the "sliders" page type also gets every position
of every slider, and the "listing" type the page of every product on it. The home page also gets every header
dropdown, one picture each."""
import re
from urllib.parse import unquote, urlparse

from ..arlo.pages import HIDE_STUCK_JS, SHOW_STUCK_JS
from ..base import RunCancelled
from ..simplisafe.pages import OPEN_ALL_JS
from . import export

# the "choose another country or region" bar that Apple shows to some visitors, and the shop's floating chat button
NO_POPUP_CSS = "#ac-localeswitcher, .rc-chat { display: none !important; }"

# every header item with a dropdown: Store, Mac, iPad, ... Support. Search and Bag are not wanted.
MENU_TRIGGERS = "#globalnav a.globalnav-submenu-trigger-link:not(.globalnav-link-search):not(.globalnav-link-bag):visible"


def open_page(ctx, url):
    page = ctx.page
    # Apple's pages animate as they are scrolled; with less motion they show their finished pictures
    page.emulate_media(reduced_motion="reduce")
    ctx.goto(url, settle_ms=3000)
    path = urlparse(page.url).path.lower()
    if not (path + "/").startswith("/uk/"):
        raise RuntimeError(f"the page is not on the UK site: {page.url}")
    try:
        page.wait_for_load_state("load", timeout=20000)
    except Exception:
        pass
    close = page.locator("#ac-ls-close")
    try:            # closing the bar also gives back the space it takes above the header
        if close.count() and close.is_visible():
            close.click(timeout=3000)
    except Exception:
        pass
    page.add_style_tag(content=NO_POPUP_CSS)
    page.wait_for_timeout(800)


def open_sections(ctx):
    """Open every collapsible section. Apple's accordions drop a press that comes in the same instant as another one,
    so they are pressed one by one, before the general opener deals with anything else."""
    page = ctx.page
    closed = page.locator('button.rc-accordion-button[aria-expanded="false"]:visible')
    ids = [b.get_attribute("id") for b in closed.all()]
    n = 0
    for button_id in ids:
        ctx.check_cancel()
        try:
            page.locator(f'[id="{button_id}"]').click(timeout=3000)
            page.wait_for_timeout(700)
            n += 1
        except Exception:
            pass
    if not ids:
        n = page.evaluate(OPEN_ALL_JS)
    ctx.log(f"Opened {n} collapsible section(s)")
    page.wait_for_timeout(800)


def full_page(ctx):
    open_sections(ctx)
    ctx.page.evaluate("window.scrollTo(0, 0)")
    ctx.shot("full page", "homepage")


def menus(ctx, url):
    """Every header dropdown, opened: one window picture each."""
    page = ctx.page
    count = page.locator(MENU_TRIGGERS).count()
    if not count:
        ctx.log("No header menu was found", "WARNING")
    # the header ignores a hover until it has seen the mouse move elsewhere
    page.mouse.move(1400, 890)
    page.wait_for_timeout(500)
    page.mouse.move(1380, 860)
    page.wait_for_timeout(800)
    for i in range(count):
        ctx.check_cancel()
        label = f"menu {i + 1}"
        try:
            item = page.locator(MENU_TRIGGERS).nth(i)
            name = (item.get_attribute("aria-label") or item.inner_text() or "").strip()
            if name:
                label = f"menu {name}"
            item.hover(timeout=5000)
            page.wait_for_timeout(1800)         # the panel slides open and its contents fade in
            ctx.shot(label, "menu", full_page=False, url=url)
        except RunCancelled:
            raise
        except Exception as exc:  # one menu failing must not stop the others
            ctx.record_error(label, "menu", exc, url=url)
        # start the next one from a fresh closed header
        page.keyboard.press("Escape")
        page.mouse.move(1400, 890)
        page.wait_for_timeout(1000)


# Marks every slider (a row of cards that scrolls sideways, with its own Next arrow) and returns how many there are.
# The arrows that flip the pictures of one product card are not sliders.
MARK_SLIDERS_JS = """() => {
  const scrolls = e => e.clientWidth > 300 && e.scrollWidth > e.clientWidth + 60
    && ['auto', 'scroll', 'hidden'].includes(getComputedStyle(e).overflowX);
  let n = 0;
  for (const b of document.querySelectorAll('button.paddlenav-arrow-next')) {
    if (b.offsetParent === null || /^next image/i.test(b.getAttribute('aria-label') || '')) continue;
    for (let p = b.parentElement; p && p !== document.body; p = p.parentElement) {
      const s = [...p.querySelectorAll('*')].find(scrolls);
      if (!s) continue;
      if (!s.hasAttribute('data-snap-scroller')) {
        s.setAttribute('data-snap-scroller', n);
        b.setAttribute('data-snap-next', n);
        const prev = p.querySelector('button.paddlenav-arrow-previous');
        if (prev) prev.setAttribute('data-snap-prev', n);
        n++;
      }
      break;
    }
  }
  return n;
}"""

# The cards that are wholly on screen are returned (by number); the ones cut off at the edge are hidden for the picture.
WHOLE_CARDS_JS = """s => {
  // the row the cards sit in: of the scroller and what is inside it, the element with the most card-sized children
  const size = e => [...e.children].filter(c => c.getBoundingClientRect().width > 100).length;
  let list = s;
  for (const e of s.querySelectorAll('*')) {
    if (e.closest('button, picture, svg')) continue;
    if (size(e) > size(list)) list = e;
    if (size(list) > 1 && !list.contains(e)) break;
  }
  const t = s.getBoundingClientRect();
  const cards = [...list.children].filter(c => c.getBoundingClientRect().width > 40);
  const whole = [], cut = [];
  cards.forEach((c, i) => {
    const r = c.getBoundingClientRect();
    (r.left >= t.left - 4 && r.right <= t.right + 4 ? whole : cut).push(i);
  });
  if (whole.length) cut.forEach(i => {
    cards[i].setAttribute('data-snap-cut', cards[i].style.visibility); cards[i].style.visibility = 'hidden'; });
  return whole;
}"""
SHOW_CARDS_JS = """() => document.querySelectorAll('[data-snap-cut]').forEach(c => {
  c.style.visibility = c.getAttribute('data-snap-cut'); c.removeAttribute('data-snap-cut'); })"""


def slider_shot(ctx, box, nxt, label, url):
    """One position of a slider: the full width of the page, from the top of its cards to under its arrows."""
    page = ctx.page
    box.evaluate(HIDE_STUCK_JS)
    try:
        page.wait_for_timeout(300)
        a, b = box.bounding_box(), nxt.bounding_box()
        top, bottom = a["y"] - 8, max(a["y"] + a["height"], (b["y"] + b["height"]) if b else 0) + 24
        window = page.viewport_size
        top = max(0, top)
        clip = {"x": 0, "y": top, "width": page.evaluate("document.documentElement.clientWidth"),
                "height": min(bottom, window["height"]) - top}
        ctx.shot(label, "sliders", full_page=False, clip=clip, url=url)
    finally:
        page.evaluate(SHOW_STUCK_JS)


def sliders(ctx, url):
    """Every slider: photograph it, press Next, again, until Next is greyed out."""
    page = ctx.page
    count = page.evaluate(MARK_SLIDERS_JS)
    ctx.log(f"{count} slider(s) on the page")
    for s in range(count):
        label = f"slider {s + 1}"
        box = page.locator(f'[data-snap-scroller="{s}"]')
        nxt = page.locator(f'[data-snap-next="{s}"]')
        prev = page.locator(f'[data-snap-prev="{s}"]')
        try:
            box.evaluate("e => e.scrollIntoView({block: 'center'})")
            page.wait_for_timeout(900)
            for _ in range(30):     # start from the first position
                if not prev.count() or prev.is_disabled():
                    break
                prev.click(timeout=3000)
                page.wait_for_timeout(900)
            taken, seen = 0, set()
            for _ in range(30):
                ctx.check_cancel()
                box.evaluate("e => e.scrollIntoView({block: 'center'})")
                page.mouse.move(5, 5)
                page.wait_for_timeout(1300)      # the cards finish moving
                last = nxt.is_disabled()
                whole = set(box.evaluate(WHOLE_CARDS_JS))
                new = whole - seen
                try:
                    # a picture when a whole row of new cards is in view, and at the end for the cards left over
                    if not whole or not seen or (new and (min(whole) > max(seen) or last)):
                        taken += 1
                        slider_shot(ctx, box, nxt, f"{label} - position {taken}", url)
                        seen |= whole       # only what has been photographed: a slider may move one card at a time
                finally:
                    page.evaluate(SHOW_CARDS_JS)
                if last:
                    break
                nxt.click(timeout=3000)
        except RunCancelled:
            raise
        except Exception as exc:  # one slider failing must not stop the others
            ctx.record_error(label, "sliders", exc, url=url)


def standard_page(ctx, url, with_sliders=False):
    open_page(ctx, url)
    home = urlparse(url).path.strip("/").lower() == "uk"
    full_page(ctx)
    if with_sliders:
        open_page(ctx, url)     # taking the full-page picture resizes the window, and some sliders stop moving after it
        sliders(ctx, url)
    if home:
        menus(ctx, url)


# the products of a listing page, in page order
PRODUCT_LINKS_JS = """() => [...document.querySelectorAll('.re-productgrid-card-title a[href*="/shop/product/"], a.re-productgrid-card-title[href*="/shop/product/"]')]
  .map(a => a.href)"""


def part_number(href):
    """Apple's part number from a product link ("hsn72b"): the same product has the same one on every listing."""
    m = re.search(r"/uk/shop/product/([^/]+)/", urlparse(href or "").path, re.I)
    return m.group(1).lower() if m else ""


def new_products(hrefs, taken):
    """[(part number, link)] for the products that are not in taken yet, one link per product."""
    out, seen = [], set(taken)
    for href in hrefs:
        part = part_number(href)
        if part and part not in seen:
            seen.add(part)
            out.append((part, href.split("?")[0]))
    return out


def product_page(ctx, href, listing):
    open_page(ctx, href)
    page = ctx.page
    open_sections(ctx)
    page.evaluate("window.scrollTo(0, 0)")
    slug = unquote(urlparse(href).path.rstrip("/").rsplit("/", 1)[-1])
    ctx.shot(f"product {slug}", "products", url=href)
    export.add_product(ctx, href, listing)


def listing_page(ctx, url, name, taken):
    """A product listing: the whole page, then the page of every product that is not in taken (the part numbers
    already photographed in this run), in a folder named after the listing."""
    open_page(ctx, url)
    full_page(ctx)
    hrefs = ctx.page.evaluate(PRODUCT_LINKS_JS)
    if not hrefs:
        raise RuntimeError("no products were found on the listing page")
    todo = new_products(hrefs, taken)
    known = len({part_number(h) for h in hrefs} & taken)
    ctx.log(f"{len(todo)} product page(s) to capture" + (f"; {known} already captured in this run, skipped" if known else ""))
    folder = re.sub(r"[^a-z0-9._-]+", "-", urlparse(url).path.rstrip("/").rsplit("/", 1)[-1].lower()).strip("-.")
    ctx.subfolder = folder or "products"
    try:
        for n, (part, href) in enumerate(todo, 1):
            ctx.check_cancel()
            ctx.log(f"Product {n}/{len(todo)}: {href}")
            ctx.progress(n - 1, len(todo), f"product {n} of {len(todo)}")
            try:
                product_page(ctx, href, name)
                taken.add(part)     # only once it is done: a later listing may try a failed one again
            except RunCancelled:
                raise
            except Exception as exc:  # one product failing must not stop the others
                ctx.record_error(f"product {part}", "products", exc, url=href)
    finally:
        ctx.subfolder = ""
    ctx.progress(len(todo), len(todo), "")
