"""SimpliSafe pages: top banner, whole page, and every tab of every tabbed section."""
from urllib.parse import urlparse

from playwright.sync_api import Error as PWError

from ..base import RunCancelled
from . import export

# The site shows "Pardon the interruption..." over the page when it is not sure the visitor is a person.
# It is the site's own check: it is waited out, never worked around.
CHECK_JS = """() => [...document.querySelectorAll('h1')].some(h => /pardon the interruption/i.test(h.innerText)
                                                             && h.offsetWidth > 0)"""

# Tab groups: [role=tab] buttons, and a row of buttons that scrolls sideways (the "During an alarm" pills).
# Each group and tab gets a marker; the section (the nearest block around the group that is tall enough to hold
# a heading and a panel) is marked too, so it can be photographed. Returns [group, section heading, [tab texts]].
FIND_TABS_JS = """() => {
  const text = b => (b.innerText || b.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
  const visible = b => b.offsetWidth > 0 && b.offsetHeight > 0
    && !b.closest('#onetrust-consent-sdk, header, footer, nav');
  const groups = new Map();
  document.querySelectorAll('[role=tab], button').forEach(b => {
    if (!visible(b) || !text(b)) return;
    const p = b.parentElement;
    if (!p) return;
    const tabs = b.getAttribute('role') === 'tab';
    const pills = /overflow-x-(auto|scroll)/.test(p.className) && b.tagName === 'BUTTON';
    if (!tabs && !pills) return;
    if (!groups.has(p)) groups.set(p, []);
    groups.get(p).push(b);
  });
  const out = [];
  let g = 0;
  [...groups].filter(([p, bs]) => bs.length >= 2)
    .sort((a, b) => a[0].getBoundingClientRect().top - b[0].getBoundingClientRect().top)
    .forEach(([p, bs]) => {
      let sec = p;
      while (sec.parentElement && sec.parentElement !== document.body
             && (sec.getBoundingClientRect().height < 350 || !sec.querySelector('h2, h3'))) sec = sec.parentElement;
      sec.setAttribute('data-snap-section', String(g));
      bs.forEach((b, i) => { b.setAttribute('data-snap-tab', g + '-' + i); });
      const h = sec.querySelector('h2, h3');
      out.push([String(g), h ? h.innerText.trim().replace(/\\s+/g, ' ') : 'tabs ' + (g + 1), bs.map(text)]);
      g++;
    });
  return out;
}"""


def wait_out_check(ctx, seconds=None):
    """Wait while the site's "Pardon the interruption" check (Press & Hold) is on the page.

    It is meant to stop robots, so it is never solved by the tool. With the browser window shown, a person can press
    and hold the button and the run carries on (3 minutes are given). Hidden, nobody can: it stops sooner.
    """
    page = ctx.page
    try:
        if not page.evaluate(CHECK_JS):
            return
    except PWError:
        return
    hidden = ctx.setting_on("headless", True) and not ctx.settings.get("own_browser_url")
    seconds = seconds or (20 if hidden else 180)
    if hidden:
        ctx.log("The site's 'Press & Hold' check is on the page and the browser window is hidden, so nobody can "
                "pass it. Untick 'Hide the browser window' in the provider's settings, run this page again and "
                "press and hold the button yourself.", "WARNING")
    else:
        ctx.log(f"The site's 'Press & Hold' check is on the page: press and hold the button in the browser window "
                f"(waiting up to {seconds} seconds)", "WARNING")
    for _ in range(seconds):
        ctx.check_cancel()
        page.wait_for_timeout(1000)
        try:
            if not page.evaluate(CHECK_JS):
                ctx.log("The check cleared")
                return
        except PWError:      # the page is reloading
            continue
    raise RuntimeError(f"the site's 'Press & Hold' check was not passed in {seconds} seconds "
                       + ("(the browser window is hidden: untick 'Hide the browser window' and press and hold it yourself)"
                          if hidden else "(press and hold the button in the browser window while the run waits)"))


def open_page(ctx, url):
    ctx.goto(url, settle_ms=3000)
    try:
        ctx.page.wait_for_load_state("load", timeout=20000)
    except Exception:
        pass
    wait_out_check(ctx)
    ctx.page.wait_for_timeout(1500)


def banner_top(ctx):
    """The top part of the page as a visitor first sees it: the window, no scrolling."""
    ctx.page.evaluate("window.scrollTo(0, 0)")
    ctx.page.wait_for_timeout(600)
    ctx.shot("banner top", "banners", full_page=False)


def full_page(ctx):
    ctx.page.evaluate("window.scrollTo(0, 0)")
    ctx.shot("full page", "homepage")


def tabs(ctx, url):
    """Every tab of every tabbed section: click it, then photograph the section."""
    page = ctx.page
    page.evaluate("window.scrollTo(0, 0)")
    groups = page.evaluate(FIND_TABS_JS)
    ctx.log(f"{len(groups)} tabbed section(s): {[(heading, names) for _, heading, names in groups]}")
    for group, heading, names in groups:
        section = page.locator(f'[data-snap-section="{group}"]').first
        for i, name in enumerate(names):
            ctx.check_cancel()
            label = f"{heading} - tab {name}"
            try:
                tab = page.locator(f'[data-snap-tab="{group}-{i}"]').first
                tab.scroll_into_view_if_needed(timeout=5000)
                tab.click(timeout=5000)
                page.wait_for_timeout(1500)       # the panel changes
                section.scroll_into_view_if_needed(timeout=5000)
                page.wait_for_timeout(500)
                ctx.shot(label, "urls", locator=section, url=url)
            except Exception as exc:  # one tab failing must not stop the others
                ctx.record_error(label, "urls", exc, url=url)


OPEN_ALL_JS = """() => {
  let n = 0;
  document.querySelectorAll('details:not([open])').forEach(d => { d.open = true; n++; });
  document.querySelectorAll('[aria-expanded="false"]').forEach(b => {
    if (b.closest('header, nav, footer, #onetrust-consent-sdk, [role=tablist]')) return;
    if (b.hasAttribute('aria-haspopup') || b.offsetWidth === 0 || !(b.innerText || '').trim()) return;
    try { b.click(); n++; } catch (e) {}
  });
  return n;
}"""


def open_everything(ctx):
    """Open every collapsible section of the page (FAQs and the like)."""
    n = ctx.page.evaluate(OPEN_ALL_JS)
    # accordions that do not say so in their markup (see ACCORDIONS_JS)
    for marker, _ in ctx.page.evaluate(ACCORDIONS_JS):
        try:
            ctx.page.locator(f'[data-snap-acc="{marker}"]').first.click(timeout=2000)
            n += 1
        except Exception:
            pass
    ctx.log(f"Opened {n} collapsible section(s)")
    ctx.page.wait_for_timeout(800)


def standard_page(ctx, url):
    """The whole page with everything opened, then every tab. The home page also gets its top banner and menus."""
    open_page(ctx, url)
    home = not urlparse(url).path.strip("/")
    if home:
        banner_top(ctx)         # the home page only
    open_everything(ctx)
    full_page(ctx)
    tabs(ctx, url)
    if home:
        menus(ctx)


# the "See details" links of the products on the shop page
PRODUCT_LINKS_JS = """() => [...new Set([...document.querySelectorAll('a[href*="/home-security-system-"]')]
    .filter(a => !a.closest('header, footer, nav, #onetrust-consent-sdk'))
    .map(a => a.href.split('?')[0].split('#')[0]))]"""


def product_page(ctx, href):
    """One product: everything opened, then the whole page."""
    open_page(ctx, href)
    open_everything(ctx)
    try:
        name = " ".join(ctx.page.locator("h1").locator("visible=true").first.inner_text(timeout=3000).split())
    except Exception:
        name = href.rstrip("/").rsplit("/", 1)[-1]
    ctx.page.evaluate("window.scrollTo(0, 0)")
    ctx.shot(f"product {name}", "products")


def shop_page(ctx, url):
    """The shop page (whole page, everything opened), then every product on it, each as a full page."""
    open_page(ctx, url)
    open_everything(ctx)
    ctx.prepare_full_page()     # lazy cards
    links = ctx.page.evaluate(PRODUCT_LINKS_JS)
    full_page(ctx)
    ctx.log(f"{len(links)} product(s) on the page")
    for n, href in enumerate(links, 1):
        ctx.check_cancel()
        ctx.log(f"Product {n}/{len(links)}: {href}")
        ctx.progress(n - 1, len(links), f"product {n} of {len(links)}")
        try:
            product_page(ctx, href)
        except RunCancelled:
            raise
        except Exception as exc:  # one product failing must not stop the others
            ctx.record_error(f"product {href.rsplit('/', 1)[-1]}", "urls", exc, url=href)


# ---- main menu ---------------------------------------------------------------------------------------------
# Top-level items of the header bar, marked data-snap-menu="<i>". Items that are only a link (no button, nothing
# that expands) are hovered, not clicked.
MENU_ITEMS_JS = """() => {
  const seen = new Set(), out = [];
  document.querySelectorAll('header a, header button, nav a, nav button').forEach(e => {
    const r = e.getBoundingClientRect(), t = (e.innerText || e.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
    if (!t || t.length > 40 || r.width < 20 || r.top < 0 || r.top > 140 || seen.has(t)) return;
    if (e.closest('#onetrust-consent-sdk')) return;
    seen.add(t);
    e.setAttribute('data-snap-menu', String(out.length));
    out.push([String(out.length), t, e.tagName === 'BUTTON' || e.getAttribute('aria-expanded') !== null
                                      || e.getAttribute('aria-haspopup') !== null]);
  });
  return out;
}"""

# Things inside an open menu that open a submenu of their own.
SUBMENU_ITEMS_JS = """() => {
  const out = [];
  document.querySelectorAll('[aria-expanded="false"], [aria-haspopup]:not([aria-haspopup="false"])').forEach(e => {
    const r = e.getBoundingClientRect(), t = (e.innerText || e.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
    if (!t || t.length > 40 || r.width < 20 || r.height < 10 || r.top < 60 || r.top > innerHeight
        || e.hasAttribute('data-snap-menu') || e.closest('#onetrust-consent-sdk')) return;
    e.setAttribute('data-snap-sub', String(out.length));
    out.push([String(out.length), t]);
  });
  return out;
}"""


def _look(page):
    """A fingerprint of what is on screen, to tell whether a menu opened."""
    import hashlib
    return hashlib.md5(page.screenshot(timeout=15000)).hexdigest()


def _rest(page):
    page.keyboard.press("Escape")
    page.mouse.move(720, 880)
    page.wait_for_timeout(700)


def menus(ctx):
    """Every item of the main menu that opens a dropdown, and every submenu inside it: one window picture each.
    Items that open nothing are only logged."""
    page = ctx.page
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(500)
    items = page.evaluate(MENU_ITEMS_JS)
    ctx.log(f"Main menu: {[i[1] for i in items]}")
    for marker, text, clickable in items:
        ctx.check_cancel()
        try:
            _rest(page)
            base = _look(page)
            item = page.locator(f'[data-snap-menu="{marker}"]').first
            item.hover(timeout=3000)
            page.wait_for_timeout(1000)
            if _look(page) == base and clickable:
                item.click(timeout=3000)       # some menus open on a click
                page.wait_for_timeout(1000)
            opened = _look(page)
            if opened == base:
                ctx.log(f"Menu '{text}': no dropdown")
                continue
            ctx.shot(f"menu {text}", "menu", full_page=False)
            subs = page.evaluate(SUBMENU_ITEMS_JS)
            for sub_marker, sub_text in subs:
                ctx.check_cancel()
                try:
                    sub = page.locator(f'[data-snap-sub="{sub_marker}"]').first
                    sub.hover(timeout=3000)
                    page.wait_for_timeout(900)
                    if _look(page) == opened:
                        sub.click(timeout=3000)
                        page.wait_for_timeout(900)
                    if _look(page) != opened:
                        ctx.shot(f"menu {text} - {sub_text}", "menu", full_page=False)
                except Exception as exc:
                    ctx.record_error(f"menu {text} - {sub_text}", "menu", exc)
        except Exception as exc:
            ctx.record_error(f"menu {text}", "menu", exc)
    _rest(page)
    page.evaluate("window.scrollTo(0, 0)")


# ---- products of a page that adds them to the cart -----------------------------------------------------------
# The first "Add to cart" button of every product, and the product's name (its card is the nearest block around the
# button that has a heading or more than one button). Marked data-snap-item="<i>".
ITEMS_JS = """() => {
  const out = [];
  [...document.querySelectorAll('button')].filter(b => /^add to (cart|basket)$/i.test(b.innerText.trim()) && b.offsetWidth > 0
      && !b.closest('header, footer, nav, #onetrust-consent-sdk')).forEach((b, i) => {
    let card = b;
    while (card.parentElement && card.parentElement !== document.body
           && !(card.querySelector('h1, h2, h3, h4') && card.getBoundingClientRect().height > 150)) card = card.parentElement;
    const h = card.querySelector('h1, h2, h3, h4');
    const details = [...card.querySelectorAll('button, a')].find(x => /^see details$/i.test(x.innerText.trim()) && x.offsetWidth > 0);
    b.setAttribute('data-snap-add', String(i));
    if (details) details.setAttribute('data-snap-details', String(i));
    out.push([String(i), h ? h.innerText.trim().replace(/\\s+/g, ' ') : 'item ' + (i + 1), !!details]);
  });
  return out;
}"""

# a window-sized box on top of the page (the details pop-up, the "added to cart" modal)
DIALOG_JS = """() => [...document.querySelectorAll('*')].some(e => {
  if (e.closest('#onetrust-consent-sdk')) return false;
  const s = getComputedStyle(e), r = e.getBoundingClientRect();
  return (s.position === 'fixed' || e.getAttribute('role') === 'dialog' || e.getAttribute('aria-modal') === 'true')
    && r.width > 250 && r.height > 200 && s.visibility !== 'hidden' && s.display !== 'none' && Number(s.opacity) > 0.5;
})"""


def _click_text(page, pattern, scope="body", timeout=5000):
    """Click the first visible button or link whose text matches; False if there is none."""
    import re
    loc = page.locator(f"{scope} :is(button, a, [role=button])").filter(has_text=re.compile(pattern, re.I))
    loc = loc.locator("visible=true")
    if not loc.count():
        return False
    loc.first.click(timeout=timeout)
    return True


def _close_dialog(page):
    page.keyboard.press("Escape")
    page.wait_for_timeout(700)
    if page.evaluate(DIALOG_JS):
        try:
            page.locator('[aria-label*="lose" i], button:has-text("Close"), button:has-text("×")').locator(
                "visible=true").first.click(timeout=2000)
        except Exception:
            pass
        page.wait_for_timeout(700)


def cart_items(ctx, url):
    """The page whole (everything opened); then, for every product: its "See details" pop-up, "Add to cart" and the
    modal that opens, "Checkout", the cart page, and the item taken out of the cart again."""
    open_page(ctx, url)
    open_everything(ctx)
    full_page(ctx)
    items = ctx.page.evaluate(ITEMS_JS)
    ctx.log(f"{len(items)} product(s) with an Add to cart button: {[i[1] for i in items]}")
    for n, (marker, name, has_details) in enumerate(items):
        ctx.check_cancel()
        ctx.progress(n, len(items), f"{name}: item {n + 1} of {len(items)}")
        try:
            if n:       # a fresh page for each product, so that the last one's cart does not get in the way
                open_page(ctx, url)
                open_everything(ctx)
                ctx.page.evaluate(ITEMS_JS)
            cart_item(ctx, url, name, marker, has_details)
        except RunCancelled:
            raise
        except Exception as exc:  # one product failing must not stop the others
            ctx.record_error(f"item {name}", "urls", exc, url=url)
            try:
                empty_cart(ctx)
            except Exception:
                pass


def cart_item(ctx, url, name, marker, has_details):
    page = ctx.page
    if has_details:
        page.locator(f'[data-snap-details="{marker}"]').first.click(timeout=5000)
        page.wait_for_timeout(2000)
        open_everything(ctx)
        export.add_product(ctx, name, f'[data-snap-details="{marker}"]')
        ctx.shot(f"{name} details", "urls", full_page=False, url=url)
        _close_dialog(page)
    else:
        export.add_product(ctx, name, f'[data-snap-add="{marker}"]')
    add = page.locator(f'[data-snap-add="{marker}"]').first
    add.scroll_into_view_if_needed(timeout=5000)
    add.click(timeout=5000)
    page.wait_for_timeout(2500)
    ctx.shot(f"{name} added to cart", "urls", full_page=False, url=url)
    if not _click_text(page, r"^\s*(go to )?(checkout|basket|cart|view (cart|basket))"):
        raise RuntimeError("no Checkout button after Add to cart")
    try:
        page.wait_for_load_state("load", timeout=20000)
    except Exception:
        pass
    page.wait_for_timeout(2500)
    wait_out_check(ctx)
    open_everything(ctx)
    ctx.shot(f"{name} cart page", "urls", url=page.url)
    empty_cart(ctx)


def empty_cart(ctx):
    """Take every item out of the cart (the "Remove" button of the cart page)."""
    page = ctx.page
    removed = 0
    while removed < 20 and _click_text(page, r"^\s*(remove|delete)\b", timeout=4000):
        removed += 1
        page.wait_for_timeout(1800)
    ctx.log(f"Removed {removed} item(s) from the cart")


# ---- a build page: accordions and "See details" on every product ----------------------------------------------
# Closed accordions: <details>, buttons that say they are collapsed, and the usual accordion/collapse widgets.
# Each gets a marker data-snap-acc="<i>"; the block around it (tall enough to show its content) is photographed.
ACCORDIONS_JS = """() => {
  const skip = e => e.closest('header, footer, nav, #onetrust-consent-sdk, [role=tablist]');
  const found = new Set();
  document.querySelectorAll('details:not([open]) > summary').forEach(e => found.add(e));
  document.querySelectorAll('[aria-expanded="false"]').forEach(e => {
    if (!e.hasAttribute('aria-haspopup') && !/sort/i.test(e.innerText || '')) found.add(e);
  });
  document.querySelectorAll('[data-state="closed"] > button, button[data-state="closed"], '
      + '[class*="accordion" i] button, [class*="accordion" i] [role="button"], [class*="collapse" i] > button').forEach(e => {
    if (e.getAttribute('aria-expanded') !== 'true') found.add(e);
  });
  const out = [];
  [...found].filter(e => !skip(e) && e.offsetWidth > 0 && e.offsetHeight > 0)
    .sort((a, b) => a.getBoundingClientRect().top + scrollY - b.getBoundingClientRect().top - scrollY)
    .forEach(e => {
      const t = (e.innerText || e.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 50);
      e.setAttribute('data-snap-acc', String(out.length));
      out.push([String(out.length), t || 'accordion ' + (out.length + 1)]);
    });
  return out;
}"""

# every "See details" button, with the name of the product it belongs to
DETAIL_BUTTONS_JS = """() => {
  const out = [];
  [...document.querySelectorAll('button, a')].filter(b => /^see details$/i.test(b.innerText.trim()) && b.offsetWidth > 0
      && !b.closest('header, footer, nav, #onetrust-consent-sdk')).forEach((b, i) => {
    let card = b;
    while (card.parentElement && card.parentElement !== document.body
           && !(card.querySelector('h1, h2, h3, h4') && card.getBoundingClientRect().height > 100)) card = card.parentElement;
    const h = card.querySelector('h1, h2, h3, h4');
    b.setAttribute('data-snap-details', String(i));
    out.push([String(i), h ? h.innerText.trim().replace(/\\s+/g, ' ') : 'item ' + (i + 1)]);
  });
  return out;
}"""


def build_page(ctx, url):
    """The page whole as it opens; then every accordion opened and photographed; then "See details" of every product."""
    open_page(ctx, url)
    full_page(ctx)
    page = ctx.page
    accordions = page.evaluate(ACCORDIONS_JS)
    if accordions:
        ctx.log(f"{len(accordions)} accordion(s): {[a[1] for a in accordions]}")
    else:
        ctx.log("No accordion found on the page", "WARNING")
    for marker, title in accordions:
        ctx.check_cancel()
        label = f"accordion {title}"
        try:
            toggle = page.locator(f'[data-snap-acc="{marker}"]').first
            toggle.scroll_into_view_if_needed(timeout=5000)
            toggle.click(timeout=5000)
            page.wait_for_timeout(1200)
            # the block around the toggle that now shows its content
            block = toggle.locator("xpath=ancestor::*[self::section or self::li or self::details or self::div]"
                                   "[.//h2 or .//h3 or string-length(normalize-space(.)) > 200][1]")
            ctx.shot(label, "urls", locator=block if block.count() else toggle, url=url)
        except Exception as exc:  # one accordion failing must not stop the others
            ctx.record_error(label, "urls", exc, url=url)
    details_of_products(ctx, url)


def details_of_products(ctx, url):
    """Click "See details" on every product and photograph the pop-up."""
    page = ctx.page
    page.evaluate("window.scrollTo(0, 0)")
    buttons = page.evaluate(DETAIL_BUTTONS_JS)
    ctx.log(f"{len(buttons)} product(s) with See details: {[b[1] for b in buttons]}")
    for n, (marker, name) in enumerate(buttons):
        ctx.check_cancel()
        ctx.progress(n, len(buttons), f"{name}: details {n + 1} of {len(buttons)}")
        try:
            button = page.locator(f'[data-snap-details="{marker}"]').first
            button.scroll_into_view_if_needed(timeout=5000)
            button.click(timeout=5000)
            page.wait_for_timeout(2000)
            open_everything(ctx)
            export.add_product(ctx, name, f'[data-snap-details="{marker}"]')
            ctx.shot(f"{name} details", "urls", full_page=False, url=url)
            _close_dialog(page)
        except Exception as exc:  # one product failing must not stop the others
            ctx.record_error(f"{name} details", "urls", exc, url=url)
            _close_dialog(page)
