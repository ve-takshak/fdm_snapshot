"""Tapo store home page: everything opened, the offers pop-up, every slide, every menu."""
import hashlib
import re

from playwright.sync_api import Error as PWError

from ..base import RunCancelled
from . import export

# The chat bubble floats over the page; the small tab on the left is the "Secret Santa" offers tab.
OPEN_ALL_JS = """() => {
  let n = 0;
  document.querySelectorAll('details:not([open])').forEach(d => { d.open = true; n++; });
  document.querySelectorAll('main [aria-expanded="false"], [id*="shopify-section"] [aria-expanded="false"]').forEach(b => {
    if (b.closest('header, nav, footer, [class*="drawer"]')) return;
    // drop-down lists are not sections: an open "Sort by" list covers the products
    if (b.hasAttribute('aria-haspopup') || /^\\s*sort\\b/i.test(b.innerText || '')
        || /sort/i.test(b.getAttribute('aria-controls') || '')) return;
    if (b.offsetWidth === 0 || !(b.innerText || '').trim()) return;
    try { b.click(); n++; } catch (e) {}
  });
  return n;
}"""

DEEP = """
// a see-through layer with nothing in it covers the window on some pages: that is not a pop-up
const empty = (e, s) => !e.children.length && !e.shadowRoot && !(e.textContent || '').trim()
  && !e.matches('img, iframe, video, canvas, svg') && s.backgroundImage === 'none'
  && /^(transparent|rgba\\(.*, 0\\))$/.test(s.backgroundColor);
const deep = () => {
  const out = [], walk = root => root.querySelectorAll('*').forEach(e => { out.push(e); if (e.shadowRoot) walk(e.shadowRoot); });
  walk(document);
  return out;
};
"""

# Text and pictures that fade in when scrolled to go see-through again once the page is back at the top,
# leaving blank gaps in a full-page picture: hold them visible.
REVEAL_JS = """() => {
  const show = e => {
    e.style.setProperty('transition', 'none', 'important');
    e.style.setProperty('opacity', '1', 'important');
  };
  document.querySelectorAll('[class*="animat"], [class*="fade-in"], [class*="reveal"], [data-aos]').forEach(e => {
    if (e.closest('header, nav, cart-drawer, search-drawer') || Number(getComputedStyle(e).opacity) > 0) return;
    show(e);
    e.style.setProperty('transform', 'none', 'important');
  });
  // stacked background slides that are all see-through: show the first
  document.querySelectorAll('.swiper-wrapper').forEach(w => {
    const slides = [...w.children];
    if (slides.length && slides.every(x => Number(getComputedStyle(x).opacity) === 0)) show(slides[0]);
  });
}"""

# a floating dialog that is not the cart or search drawer (the offers widget lives in a shadow root)
MODAL_JS = "() => {" + DEEP + """
  const skip = e => e.closest('cart-drawer, search-drawer, cart-notification-drawer, header, #tp-chat-now');
  const found = deep().filter(e => {
    if (skip(e)) return false;
    const s = getComputedStyle(e), r = e.getBoundingClientRect();
    if (s.visibility === 'hidden' || s.display === 'none' || Number(s.opacity) < 0.5 || empty(e, s)) return false;
    const fixed = s.position === 'fixed' || e.getAttribute('role') === 'dialog' || e.getAttribute('aria-modal') === 'true';
    return fixed && r.width > 280 && r.height > 280 && r.right > 0 && r.bottom > 0;
  });
  return found.length ? found[0].tagName + '.' + String(found[0].className).slice(0, 60) : '';
}"""

# the small tab at the left edge of the window ("Secret Santa"), vertically centred
OFFER_TAB_JS = "() => {" + DEEP + """
  const hit = deep().filter(e => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.left < 120 && r.width > 15 && r.width < 200 && r.height > 60 && r.height < 400
      && r.top > 150 && r.bottom < innerHeight - 50 && s.visibility !== 'hidden' && s.display !== 'none'
      && !e.closest('header, nav, footer, cart-drawer, search-drawer') && e.id !== 'tp-chat-now'
      && (e.matches('.button-container-left *') || /santa|offer|gift|spin|win|reward|deal/i.test(e.innerText || e.getAttribute('aria-label') || ''));
  });
  if (!hit.length) return null;
  hit.sort((a, b) => a.getBoundingClientRect().width * a.getBoundingClientRect().height
                   - b.getBoundingClientRect().width * b.getBoundingClientRect().height);
  const r = hit[0].getBoundingClientRect();
  return [r.left + r.width / 2, r.top + r.height / 2, (hit[0].innerText || '').trim().slice(0, 30)];
}"""

CLOSE_JS = "() => {" + DEEP + """
  for (const sel of ['[aria-label*="lose" i]', '[class*="close" i]', '[title*="lose" i]']) {
    for (const b of deep().filter(e => e.matches(sel))) {
      const r = b.getBoundingClientRect();
      if (r.width > 0 && r.height > 0 && !b.closest('cart-drawer, search-drawer, header')) { b.click(); return true; }
    }
  }
  return false;
}"""


def _settle(page, ms=800):
    page.wait_for_timeout(ms)


# the header and the offers tab stay in the window while scrolling
HEADER_HIDE_CSS = (".shopify-section-group-header-group { visibility: hidden !important; } "
                   "#nudgesmart-campaign-container[id][id] { display: none !important; }")

# The offers pop-up (NudgeSmart app) opens by itself, on any page. The home page takes one picture of it; after
# that this watcher shuts it with its own X the moment it opens. (A style rule is not enough: the app's wins.)
KEEP_CLOSED_JS = """() => {
  if (window.__snapOffersWatch) return;
  const shut = () => document.querySelectorAll('.nudgesmart-overlay').forEach(o => {
    if (getComputedStyle(o).display === 'none') return;
    const x = [...o.querySelectorAll('[data-action-type="close"]')].find(b => b.offsetWidth > 0);
    if (x) x.click();
    o.style.setProperty('display', 'none', 'important');
  });
  window.__snapOffersWatch = setInterval(shut, 200);
  shut();
}"""


def keep_offers_closed(page):
    page.evaluate(KEEP_CLOSED_JS)


def _hide_chat(page):
    """The chat bubble, and the "Add to cart / Buy now" bar fixed to the bottom of product pages, sit on top of
    the page content; keep them out of the screenshots (the page has its own buttons)."""
    page.add_style_tag(content="#tp-chat-now, .chat-popup { visibility: hidden !important; } "
                               "product-quick-add.product-quick-add--checkout { display: none !important; }")


def close_modal(ctx):
    page = ctx.page
    if not page.evaluate(MODAL_JS):
        return
    page.evaluate(CLOSE_JS)
    page.wait_for_timeout(600)
    if page.evaluate(MODAL_JS):
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)


def photograph_popup(ctx, label):
    """If a pop-up is open: screenshot what the visitor sees (the window), then close it."""
    if not ctx.page.evaluate(MODAL_JS):
        return False
    ctx.page.wait_for_timeout(800)  # let it finish appearing
    ctx.shot(label, "offers", full_page=False)
    close_modal(ctx)
    return True


CHECK_JS = """() => {
  const t = ((document.body && document.body.innerText) || '').slice(0, 600);
  return /connection needs to be verified|verify(ing)? you are human|checking your browser|just a moment/i.test(t + ' ' + document.title)
    || !!document.querySelector('#challenge-running, #challenge-form, .cf-turnstile, iframe[src*="challenges.cloudflare.com"]');
}"""


def wait_out_check(ctx, seconds=45):
    """Cloudflare sometimes shows "Your connection needs to be verified" first; it clears by itself."""
    page = ctx.page
    try:
        if not page.evaluate(CHECK_JS):
            return
    except Exception:
        return
    ctx.log("Cloudflare check on the page, waiting for it to clear")
    for _ in range(seconds):
        ctx.check_cancel()
        page.wait_for_timeout(1000)
        try:
            if not page.evaluate(CHECK_JS):
                page.wait_for_load_state("load", timeout=20000)
                ctx.log("The check cleared")
                return
        except Exception:  # the page is reloading
            continue
    raise RuntimeError(f"the Cloudflare check did not clear in {seconds} seconds")


def open_page(ctx, url, offers=False):
    """Open a page ready for pictures. With offers=False its offers pop-up is shut whenever it opens."""
    try:
        ctx.goto(url, settle_ms=3000)
    except PWError as exc:
        # the store's many third-party scripts can make a page very slow: accept it as soon as it answers
        ctx.log(f"Slow page, trying again with more time: {str(exc).splitlines()[0]}", "WARNING")
        ctx.page.goto(url, wait_until="commit", timeout=150000)
        try:
            ctx.page.wait_for_load_state("domcontentloaded", timeout=90000)
        except Exception:
            pass
        ctx.page.wait_for_timeout(3000)
    wait_out_check(ctx)
    try:
        ctx.page.wait_for_load_state("load", timeout=20000)
    except Exception:
        pass
    _hide_chat(ctx.page)
    if not offers:
        keep_offers_closed(ctx.page)
    ctx.page.wait_for_timeout(1500)


def open_everything(ctx):
    n = ctx.page.evaluate(OPEN_ALL_JS)
    ctx.log(f"Opened {n} collapsible section(s)")
    _settle(ctx.page)


def full_page(ctx, label="homepage full page", section="homepage"):
    close_modal(ctx)     # any other pop-up is only closed; the one picture of the offers pop-up is taken already
    ctx.page.evaluate("window.scrollTo(0, 0)")
    ctx.shot(label, section)


def offers_popup(ctx, seconds=30):
    """One picture of the offers pop-up: opened with the "Secret Santa" tab (left edge, vertically centred), or
    as it comes up by itself, whichever happens first."""
    page = ctx.page
    page.evaluate("window.scrollTo(0, 0)")
    for second in range(seconds):
        ctx.check_cancel()
        if photograph_popup(ctx, "offers popup"):
            return
        tab = page.evaluate(OFFER_TAB_JS)
        if tab:
            ctx.log(f"Clicking the offers tab '{tab[2]}'")
            page.mouse.click(tab[0], tab[1])
            page.wait_for_timeout(2500)
            if photograph_popup(ctx, "offers popup"):
                return
        page.mouse.move(400 + second * 20, 300 + (second % 4) * 40)    # the site may wait for a visitor to move
        page.wait_for_timeout(1000)
    ctx.log("The offers pop-up did not open (no pop-up by itself, and none from a tab on the left)", "WARNING")


def _slider_roots(page):
    """One entry per slider that has a Next button: the nearest ancestor tall enough to be the slider."""
    return page.evaluate("""() => {
      const next = [...document.querySelectorAll('button')].filter(b => b.offsetWidth > 0
        && /next|scroll right/i.test((b.getAttribute('aria-label') || '') + ' ' + b.className)
        && !b.closest('header, footer, cart-drawer, search-drawer'));
      const seen = new Set(), out = [];
      next.forEach((b, i) => {
        let e = b.parentElement;
        while (e && e.getBoundingClientRect().height < 200 && e.parentElement) e = e.parentElement;
        if (!e || seen.has(e)) return;
        seen.add(e);
        e.setAttribute('data-snap-slider', String(i));
        // the nearest heading above the slider names it
        const above = [...document.querySelectorAll('h2')].filter(h => h.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING);
        out.push([String(i), (above.length ? above[above.length - 1] : e.querySelector('h3') || {}).innerText || '']);
      });
      return out;
    }""")


def skip_reason(css_class, text):
    """Why a slider is not photographed (None: it is). Customer reviews and customers' photos are left out."""
    if re.search(r"read more reviews|view .{0,30} details|verified (buyer|purchase)", text or "", re.I):
        return "customer reviews"
    if re.search(r"ugc|testimonial", css_class or "", re.I):      # e.g. "ai-ugc-carousel": customers' own photos
        return "customers' photos"
    return None


def sliders(ctx, max_slides=20):
    """Every slider of the page, one screenshot for each slide it shows."""
    page = ctx.page
    roots = _slider_roots(page)
    ctx.log(f"{len(roots)} slider(s) with a Next button")
    for n, (marker, title) in enumerate(roots, 1):
        root = page.locator(f'[data-snap-slider="{marker}"]').first
        nxt = root.locator('button[aria-label="Next"], button.pf-slider-next, button[aria-label="Scroll right"]').first
        name = " ".join(title.split())[:40] or f"slider {n}"
        why = skip_reason(root.get_attribute("class"), root.inner_text(timeout=5000))
        if why:
            ctx.log(f"Slider '{name}': {why}, skipped")
            continue
        try:
            root.scroll_into_view_if_needed(timeout=5000)
            page.wait_for_timeout(700)
            seen = set()
            for slide in range(1, max_slides + 1):
                ctx.check_cancel()
                digest = hashlib.md5(root.screenshot(timeout=15000)).hexdigest()
                if digest in seen:
                    break  # back to a slide already taken, or the end: nothing new
                seen.add(digest)
                ctx.shot(f"{name} slide {slide}", "banners", locator=root)
                if not nxt.is_visible() or nxt.is_disabled():
                    break
                nxt.click(timeout=3000)
                page.wait_for_timeout(900)
            ctx.log(f"Slider '{name}': {len(seen)} slide(s)")
        except Exception as exc:
            ctx.record_error(f"slider {name}", "urls", exc)


DROPDOWN = '[class*="nav-dropdown"]'


def menus(ctx):
    """Hover every item of the main menu; where it opens a menu, also hover its tabs."""
    page = ctx.page
    page.evaluate("window.scrollTo(0, 0)")
    items = page.evaluate("""() => [...document.querySelectorAll('a')].filter(e => e.offsetWidth > 0
        && e.getBoundingClientRect().top > 48 && e.getBoundingClientRect().top < 106
        && e.innerText.trim() && !/^open /i.test(e.innerText.trim()))
        .map(e => [e.innerText.trim(), e.getBoundingClientRect().left + e.offsetWidth / 2,
                   e.getBoundingClientRect().top + e.offsetHeight / 2])""")
    ctx.log(f"Main menu: {[i[0] for i in items]}")
    for text, x, y in items:
        ctx.check_cancel()
        try:
            page.mouse.move(700, 700)
            page.wait_for_timeout(400)
            page.mouse.move(x, y)
            page.wait_for_timeout(1100)
            dropdown = page.locator(DROPDOWN).locator("visible=true").first
            if not dropdown.count() or dropdown.bounding_box() is None or dropdown.bounding_box()["height"] < 80:
                ctx.log(f"Menu '{text}': no dropdown")
                continue
            ctx.shot(f"menu {text}", "menu", full_page=False)
            tabs = dropdown.locator('button[class*="nav-acc-tab"], a[class*="nav-acc-tab"]').locator("visible=true")
            for t in range(tabs.count()):
                tab = tabs.nth(t)
                tab_text = " ".join(tab.inner_text().split())
                tab.hover(timeout=3000)
                page.wait_for_timeout(900)
                ctx.shot(f"menu {text} {tab_text}", "menu", full_page=False)
        except Exception as exc:
            ctx.record_error(f"menu {text}", "urls", exc)
    page.mouse.move(700, 700)


def homepage(ctx, url):
    open_page(ctx, url, offers=True)
    # the pop-up first, while it has not been closed yet; then kept out of the other home page pictures
    steps = (("offers pop-up", lambda: offers_popup(ctx)),
             ("full page", lambda: (keep_offers_closed(ctx.page), open_everything(ctx), full_page(ctx))),
             ("sliders", lambda: sliders(ctx)),
             ("menus", lambda: menus(ctx)))
    for label, step in steps:
        try:
            step()
        except Exception as exc:  # one failed step must not stop the next ones
            ctx.record_error(f"homepage {label}", "urls", exc, url=url)


def next_page_url(page, number):
    """The address of page `number` of a collection, from its page links; None when there is none."""
    href = page.evaluate("""n => {
      for (const a of document.querySelectorAll('a[href*="page="]')) {
        const m = a.getAttribute('href').match(/[?&]page=(\\d+)/);
        if (m && Number(m[1]) === n) return a.href;
      }
      return null;
    }""", number)
    return href


PRODUCT_LINKS_JS = """() => [...new Set([...document.querySelectorAll('[class*="product-card"] a[href*="/products/"]')]
    .filter(a => !a.closest('header, footer, nav, cart-drawer, search-drawer, cart-notification-drawer'))
    .map(a => a.href.split('?')[0].split('#')[0]))]"""


# where the product listing ends: below its page counter, or else below the last product card.
# Everything under that (text, FAQ, footer) is the same on every page of the collection.
LISTING_END_JS = """() => {
  const bottom = e => e.getBoundingClientRect().bottom + window.scrollY;
  const cards = [...document.querySelectorAll('[class*="product-card"]')].filter(e => e.offsetHeight > 50
    && !e.closest('header, footer, nav, cart-drawer, search-drawer'));
  let end = cards.length ? Math.max(...cards.map(bottom)) + 30 : 0;
  for (const a of document.querySelectorAll('a[href*="page="]')) {
    const box = a.closest('nav, [class*="pagination"]');
    if (box && !box.closest('header, footer') && box.offsetHeight > 0) end = Math.max(end, bottom(box) + 30);
  }
  const foot = document.querySelector('footer');
  const limit = foot ? foot.getBoundingClientRect().top + window.scrollY : document.documentElement.scrollHeight;
  return Math.min(end || limit, limit);
}"""


def collect_links(ctx, links):
    """Add the products shown on this page of the collection (lazy cards load while scrolling)."""
    ctx.prepare_full_page()
    for href in ctx.page.evaluate(PRODUCT_LINKS_JS):
        if href not in links:
            links.append(href)


def collection_page(ctx, url, max_pages=40, links=None):
    """A product collection: page 1 whole (footer too); every following page only down to the footer.

    links: a list that gets the address of every product of the collection, if given.
    """
    open_page(ctx, url)
    open_everything(ctx)
    if links is not None:
        collect_links(ctx, links)
    full_page(ctx, "page 1 full page", "urls")
    number, taken = 1, 1
    while number < max_pages:
        ctx.check_cancel()
        nxt = next_page_url(ctx.page, number + 1)
        if not nxt:
            break
        number += 1
        try:
            open_page(ctx, nxt)
            open_everything(ctx)
            close_modal(ctx)
            if links is not None:
                collect_links(ctx, links)
            ctx.prepare_full_page()  # lazy pictures
            end = ctx.page.evaluate(LISTING_END_JS)
            ctx.shot(f"page {number} product listing", "urls",
                     clip={"x": 0, "y": 0, "width": 1440, "height": int(end)})
            taken += 1
        except Exception as exc:
            ctx.record_error(f"{number} page of the collection", "urls", exc, url=nxt)
            break  # the next link comes from this page
    ctx.log(f"Collection: {taken} page(s) captured")


def product_page(ctx, href, collection_url=""):
    """One product: everything opened, its details noted for the CSV (if on), then the whole page."""
    open_page(ctx, href)
    open_everything(ctx)
    if ctx.setting_on("export_products", False):
        try:
            export.add_product(ctx, href, collection_url)
        except Exception as exc:  # the screenshot is still taken
            ctx.log(f"Product details not exported for {href}: {exc}", "WARNING")
    try:
        name = " ".join(ctx.page.locator("h1").first.inner_text(timeout=3000).split())
    except Exception:
        name = href.rstrip("/").rsplit("/", 1)[-1]
    full_page(ctx, f"product {name}", "products")


def collection_with_products(ctx, url):
    """The collection (every page), then every product on it, each as a full page."""
    links = []
    collection_page(ctx, url, links=links)
    ctx.log(f"{len(links)} product(s) on the collection")
    # the products go in a folder of the collection's name (outdoor-security-camera), the collection pages stay out
    ctx.subfolder = re.sub(r"[^a-z0-9._-]+", "-", url.split("?")[0].rstrip("/").rsplit("/", 1)[-1].lower()).strip("-.") or "products"
    try:
        _products_of(ctx, url, links)
    finally:
        ctx.subfolder = ""


def _products_of(ctx, url, links):
    for n, href in enumerate(links, 1):
        ctx.check_cancel()
        ctx.log(f"Product {n}/{len(links)}: {href}")
        name = url.rstrip("/").rsplit("/", 1)[-1].replace("-", " ")
        ctx.progress(n - 1, len(links), f"{name}: product {n} of {len(links)}")
        try:
            product_page(ctx, href, url)
        except RunCancelled:        # cancelling is not a fault of the page
            raise
        except Exception as exc:  # one product failing must not stop the others
            ctx.record_error(f"product {href.rsplit('/', 1)[-1]}", "urls", exc, url=href)


TAB_BUTTONS = 'button[class*="collection-nav-button"]'


def page_tabs(ctx):
    """The tab buttons of the page (e.g. Outdoor Cameras / Video Doorbell / ...), as (index, text)."""
    tabs = ctx.page.locator(TAB_BUTTONS).locator("visible=true")
    found = []
    for i in range(tabs.count()):
        text = " ".join(tabs.nth(i).inner_text().split())
        if text:
            found.append((i, text))
    return found


def standard_page(ctx, url):
    """Any other page: everything opened, then the whole page; once for every tab if the page has tabs."""
    open_page(ctx, url)
    open_everything(ctx)
    tabs = page_tabs(ctx)
    if not tabs:
        full_page(ctx, "full page", "urls")
        return
    ctx.log(f"{len(tabs)} tab(s): {[t for _, t in tabs]}")
    for i, text in tabs:
        ctx.check_cancel()
        try:
            button = ctx.page.locator(TAB_BUTTONS).locator("visible=true").nth(i)
            button.scroll_into_view_if_needed(timeout=5000)
            button.click(timeout=5000)
            ctx.page.wait_for_timeout(1500)
            open_everything(ctx)  # the tab may have sections of its own
            full_page(ctx, f"tab {text}", "urls")
        except Exception as exc:  # one tab failing must not stop the others
            ctx.record_error(f"tab {text}", "urls", exc, url=url)
