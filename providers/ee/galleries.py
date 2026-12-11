"""EE product galleries (all pages, brand filters), the Student Beans offers box and simple pages."""

import hashlib

from playwright.sync_api import Page

from . import bridge
from .bridge import log
from .home_mobile import (dismiss_popups, wait_for_page, slugify, plain_full_page,
                      scroll_through_page, build_output_path, stamp_url,
                      open_legal_bits, capture_legal_bit, capture_all_new_cards)
from .safer_sims import full_page, _click

# Page with the Student Beans offers box that scrolls on its own: accept every
# cookie banner (page + inside the box), full page, then scroll the box down a
# screen at a time and take a full page again each time, until nothing is hidden
SCROLL_BOX_PAGES = {"student_beans_offer"}

# Galleries with a "Load more" button: keep clicking it until every product is
# loaded, THEN one full-page screenshot. Then each brand checkbox one by one
# (fresh page each time), again loading everything before the screenshot.
LOAD_MORE_PAGES = {"tablets_gallery"}
LOAD_MORE_BUTTON = "button[data-testid='next_page']"
BRAND_CHECKBOXES = "input[type='checkbox'][name='Brands']"

# Click ALL of these FIRST (before the full-page screenshot), e.g. every
# "View all smart watches / ..." link
CLICK_FIRST = {
    "wearables_gallery": "a[data-content-id='view-all-button']",
}

# Brand filter buttons (Apple / Google / Samsung / Xplora ...): one at a time,
# each from a fresh gallery page -> click brand -> click every "View all" ->
# full-page screenshot
BRAND_FILTER_PAGES = {"wearables_gallery"}
BRAND_BUTTONS = "button.m38-search-carousel__item[data-name-id]"

# Pages that only get ONE full-page screenshot (no Next / Load more clicking)
FULL_PAGE_ONLY = {"wearables_gallery", "student_beans_offer", "help_call_abroad",
                  "travel_esim_uk"}

MAX_PAGES = 30  # safety limit

# The "more products" control: a pagination Next / Load more / Show more.
# Carousel arrows (inside a slider) and the menu/footer are never used.
FIND_NEXT = r"""() => {
    document.querySelectorAll('[data-ss-next]').forEach(e => e.removeAttribute('data-ss-next'));
    // EE pagination on its LAST page: the Next arrow becomes this disabled div
    const lastPage = document.querySelector("[data-testid='pagination_next_disabled']");
    if (lastPage && lastPage.offsetParent !== null) return '__LAST_PAGE__';
    const ok = el => el.offsetParent !== null
        && !el.closest("header, nav[aria-label='primary'], footer, [aria-roledescription='carousel'], .swiper")
        && !el.disabled && el.getAttribute('aria-disabled') !== 'true'
        && !/disabled/i.test(el.className || '');
    const all = [...document.querySelectorAll("a, button")].filter(ok);
    const text = el => (el.innerText || '').trim().toLowerCase();
    const label = el => (el.getAttribute('aria-label') || '').toLowerCase();
    const pick =
        // EE's pagination widget: "Next Page" arrow (on the last page it turns
        // into a disabled <div data-testid='pagination_next_disabled'> -> not found)
        all.find(el => el.getAttribute('data-testid') === 'pagination_next') ||
        all.find(el => el.getAttribute('rel') === 'next') ||
        all.find(el => /^(load|show|view|see) more/.test(text(el)) || /(load|show) more/.test(label(el))) ||
        all.find(el => /next( page)?$/.test(label(el)) || /^next( page)?$/.test(text(el)) || text(el) === '›' || text(el) === '>');
    if (!pick) return null;
    pick.setAttribute('data-ss-next', '1');
    return (pick.innerText || pick.getAttribute('aria-label') || 'Next').trim();
}"""


def _products_signature(page: Page) -> str:
    """Fingerprint of what's on the page now (address + visible text), to know
    whether clicking Next really showed something new."""
    text = page.evaluate("() => document.body.innerText")
    return hashlib.md5((page.url + "|" + text).encode("utf-8", "ignore")).hexdigest()


def capture_all_product_pages(page: Page, number: int, name: str) -> None:
    """Keep clicking Next / Load more; full-page screenshot after every click
    that shows new products. Stops when there is no such button any more, or
    clicking it no longer changes the page."""
    last = _products_signature(page)
    for n in range(2, MAX_PAGES + 2):
        dismiss_popups(page)
        label = page.evaluate(FIND_NEXT)
        if label == "__LAST_PAGE__":
            log("  Next Page arrow is disabled - this was the last page")
            return
        if not label:
            log("  No Next / Load more button - all products shown")
            return
        btn = page.locator("[data-ss-next='1']").first
        start_url = page.url
        _click(btn)
        log(f"  Clicked '{label}'")
        # wait for the new products (new page or more cards)
        try:
            page.wait_for_url(lambda u: u != start_url, timeout=5000)
        except Exception:
            pass
        page.wait_for_timeout(2500)
        for _ in range(2):  # EE's "Something's gone wrong" page: reloading usually fixes it
            if not bridge.is_error_page(page):
                break
            log("  EE showed its error page - reloading")
            page.reload(wait_until="domcontentloaded", timeout=60000)
            wait_for_page(page)
            page.wait_for_timeout(2500)
        now = _products_signature(page)
        if now == last:
            log("  Nothing new appeared - all products shown")
            return
        last = now
        turn_off_ee_offers(page)  # make sure it stayed OFF on the new page
        _show_all_brands(page)    # Brands 'Show more' -> every brand listed
        full_page(page, number, f"{name}_page_{n:02d}")
    log(f"  Stopped after {MAX_PAGES} pages (safety limit)")


# "Existing EE Mobile customer offers" switch: must be OFF before screenshots
EE_OFFERS_SWITCH = "[class*='ShowHideAtpProducts'] input[role='switch']"


def turn_off_ee_offers(page: Page) -> None:
    """If the page has the 'Existing EE Mobile customer offers' switch and it's
    ON, switch it OFF and wait for the products to update."""
    sw = page.locator(EE_OFFERS_SWITCH).first
    try:
        sw.wait_for(state="attached", timeout=8000)
    except Exception:
        return  # page doesn't have it
    if not sw.is_checked():
        log("  'Existing EE Mobile customer offers' already OFF")
        return
    dismiss_popups(page)
    label = page.locator(
        "[class*='ShowHideAtpProducts'] label.lc-Switch").first
    _click(label if label.count() else sw)
    for _ in range(30):  # up to ~6s for the switch to flip
        if not sw.is_checked():
            break
        page.wait_for_timeout(200)
    page.wait_for_timeout(2500)  # product list reloads
    log(f"  'Existing EE Mobile customer offers' switched "
          f"{'OFF' if not sw.is_checked() else 'ON (could not switch off!)'}")


def click_first(page: Page, name: str) -> None:
    """Click EVERY matching link/button (e.g. all the 'View all ...' links, one
    per section) before the screenshot. Each one is clicked once, by its text;
    the list is re-read after every click because the page re-renders."""
    sel = CLICK_FIRST.get(name)
    if not sel:
        return
    # the "View all" links sit in sections that only render once scrolled to
    scroll_through_page(page)
    try:
        page.locator(sel).first.wait_for(state="attached", timeout=15000)
    except Exception:
        log(f"  '{sel}' not found - taking the page as it is")
        return
    done = set()
    for _ in range(20):  # safety limit
        scroll_through_page(page)
        links = page.locator(sel)
        target = None
        for i in range(links.count()):
            t = links.nth(i).inner_text().strip()
            if t not in done:
                target, text = links.nth(i), t
                break
        if target is None:
            break
        done.add(text)
        start_url = page.url
        dismiss_popups(page)
        _click(target)
        try:
            page.wait_for_url(lambda u: u != start_url, timeout=8000)
        except Exception:
            pass
        page.wait_for_load_state("domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        log(f"  Clicked '{text}' -> {page.url}")
    log(f"  Clicked {len(done)} 'view all' link(s)")


def capture_brands(page: Page, number: int, name: str, url: str) -> None:
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    wait_for_page(page)
    dismiss_popups(page)
    btns = page.locator(BRAND_BUTTONS)
    try:
        btns.first.wait_for(state="attached", timeout=15000)
    except Exception:
        log("  Brand filter buttons not found - skipping")
        return
    brands = [btns.nth(i).get_attribute("data-name-id")
              for i in range(btns.count())]
    brands = [b for i, b in enumerate(brands) if b and b not in brands[:i]]
    log(f"  Brands: {brands}")

    for brand in brands:
        # fresh page each time, so only ONE brand filter is on
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        wait_for_page(page)
        dismiss_popups(page)
        btn = page.locator(f"{BRAND_BUTTONS}[data-name-id='{brand}']").first
        if not btn.count():
            log(f"  Brand '{brand}' not found - skipping")
            continue
        start_url = page.url
        _click(btn)
        try:
            page.wait_for_url(lambda u: u != start_url, timeout=8000)
        except Exception:
            pass
        page.wait_for_load_state("domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)  # product list filters
        log(f"  Brand '{brand}' -> {page.url}")
        click_first(page, name)      # every "View all ..." link
        turn_off_ee_offers(page)
        _show_all_brands(page)       # Brands 'Show more' (if this page has it)
        full_page(page, number, f"{name}_brand_{slugify(brand)}")


def open_from_secondary_menu(page: Page, label: str) -> None:
    """Click a link in the secondary menu (e.g. 'Smartwatches without data')."""
    link = page.locator(
        f"a[data-testid='secondary-link-item'][aria-label='{label}']").first
    link.wait_for(state="attached", timeout=15000)
    href = link.get_attribute("href")
    page.evaluate("window.scrollTo(0, 0)")
    dismiss_popups(page)
    try:
        _click(link)
        page.wait_for_url(lambda u: u.rstrip(
            "/") != "" and href.split("?")[0].rstrip("/") in u, timeout=30000)
        log(f"  Clicked '{label}' -> {page.url}")
    except Exception:
        log(f"  Couldn't click '{label}' - opening {href}")
        page.goto(href, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_load_state("domcontentloaded", timeout=60000)


def load_everything(page: Page) -> None:
    """Click 'Load more' until it's gone (or nothing new loads)."""
    for i in range(50):  # safety limit
        dismiss_popups(page)
        btn = page.locator(f"{LOAD_MORE_BUTTON}:visible").first
        if not btn.count() or btn.is_disabled():
            log(f"  All products loaded ({i} x 'Load more')")
            return
        before = _products_signature(page)
        _click(btn)
        page.wait_for_timeout(2500)
        log(f"  Load more ({i + 1}) -> {page.url}")
        if _products_signature(page) == before:
            page.wait_for_timeout(3000)  # slow load - give it another moment
            if _products_signature(page) == before:
                log("  'Load more' didn't add anything - stopping")
                return
    log("  Stopped clicking 'Load more' (safety limit)")


_OPEN_FILTER_SHOW_MORE_JS = """
() => {
  // every 'Show more' link/button that belongs to a filter list (a checkbox
  // list within 5 parent levels): Brands, Capacity, Monthly price ...
  const hits = [];
  const els = document.querySelectorAll('a, button, [role="button"]');
  els.forEach((el, i) => {
    const t = (el.innerText || '').trim().toLowerCase();
    if (!t.startsWith('show more')) return;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return;
    // skip buttons inside a CLOSED accordion (0-height panel hides them)
    for (let a = el.parentElement; a && a !== document.body; a = a.parentElement) {
      const cs = getComputedStyle(a);
      if (a.clientHeight < 2 && cs.overflow !== 'visible') return;
    }
    let p = el, ok = false;
    for (let k = 0; k < 6 && p; k++, p = p.parentElement) {
      if (p.querySelector && p.querySelector("input[type='checkbox']")) { ok = true; break; }
    }
    if (ok) { el.setAttribute('data-ss-showmore', String(i)); hits.push(String(i)); }
  });
  return hits;
}
"""


_UNCLIP_OPEN_FILTERS_JS = """
() => {
  // 1. open filter accordions keep an old fixed height -> let them grow
  if (!document.getElementById('ss-unclip-filters')) {
    const st = document.createElement('style');
    st.id = 'ss-unclip-filters';
    st.textContent =
      '.lc-AccordionEE--expanded > .lc-AccordionEE-panelContainer' +
      '{ height: auto !important; max-height: none !important; overflow: visible !important; }';
    document.head.appendChild(st);
  }
  // 2. the filter sidebar itself is a sticky box with its own scroll bar ->
  //    make it a normal, full-height block so the screenshot shows all of it
  const roots = document.querySelectorAll(
    "[data-testid='filter-container'], [class*='filterWrapper'], [class*='FiltersContainer']");
  const fix = (el) => {
    const cs = getComputedStyle(el);
    if (el.clientHeight < 2) return;                 // a CLOSED accordion: leave it
    if (cs.position === 'sticky' || cs.position === 'fixed')
      el.style.setProperty('position', 'static', 'important');
    if (cs.overflowY !== 'visible' || cs.maxHeight !== 'none') {
      el.scrollTop = 0;
      el.style.setProperty('overflow', 'visible', 'important');
      el.style.setProperty('max-height', 'none', 'important');
      if (el.scrollHeight > el.clientHeight + 2)
        el.style.setProperty('height', 'auto', 'important');
    }
  };
  roots.forEach(root => {
    fix(root);
    root.querySelectorAll('*').forEach(fix);
    for (let p = root.parentElement; p && p !== document.body; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.position === 'sticky') p.style.setProperty('position', 'static', 'important');
      if (cs.overflowY !== 'visible' && p.scrollHeight > p.clientHeight + 2) {
        p.scrollTop = 0;
        p.style.setProperty('overflow', 'visible', 'important');
        p.style.setProperty('max-height', 'none', 'important');
        p.style.setProperty('height', 'auto', 'important');
      }
    }
  });
  return roots.length;
}
"""


def _show_all_brands(page: Page) -> None:
    """Open EVERY filter list's 'Show more' (Brands, Capacity, Monthly price ...)
    so all options are listed in the screenshot. Repeats until none is left."""
    opened = 0
    for _ in range(3):
        ids = page.evaluate(_OPEN_FILTER_SHOW_MORE_JS)
        if not ids:
            break
        for i in ids:
            el = page.locator(f"[data-ss-showmore='{i}']").first
            try:
                el.scroll_into_view_if_needed(timeout=3000)
                el.click(timeout=4000)
            except Exception:
                try:
                    el.evaluate("e => e.click()")
                except Exception:
                    continue
            opened += 1
            page.wait_for_timeout(600)
        page.evaluate("() => document.querySelectorAll('[data-ss-showmore]')"
                      ".forEach(e => e.removeAttribute('data-ss-showmore'))")
        page.wait_for_timeout(600)
    if opened:
        log(f"  Filters: 'Show more' clicked x{opened} - all options listed")
    # ALWAYS (also when the list was already open, e.g. page 2, 3 ...): the
    # sidebar and open accordions must not cut the lists off in the screenshot
    try:
        if page.evaluate(_UNCLIP_OPEN_FILTERS_JS):
            log("  Filters sidebar: shown in full")
    except Exception:
        pass
    page.wait_for_timeout(800)
    page.evaluate("window.scrollTo(0, 0)")


def capture_load_more_gallery(page: Page, number: int, name: str, url: str) -> None:
    # 1. everything loaded -> full page
    turn_off_ee_offers(page)
    load_everything(page)
    _show_all_brands(page)      # all brands listed in the full page
    full_page(page, number, name)
    capture_all_new_cards(page, number, name)   # every carousel on the page

    # 2. brands one by one
    try:
        page.locator(BRAND_CHECKBOXES).first.wait_for(
            state="attached", timeout=15000)
    except Exception:
        log("  Brand filters not found - skipping")
        return
    brands = page.eval_on_selector_all(
        BRAND_CHECKBOXES, "els => els.map(e => e.value)")
    brands = [b for i, b in enumerate(brands) if b and b not in brands[:i]]
    log(f"  Brands: {brands}")
    for brand in brands:
        page.goto(url, wait_until="domcontentloaded",
                  timeout=60000)  # only ONE brand on
        wait_for_page(page)
        dismiss_popups(page)
        _show_all_brands(page)
        box = page.locator(f"{BRAND_CHECKBOXES}[value='{brand}']").first
        if not box.count():
            log(f"  Brand '{brand}' not found - skipping")
            continue
        label = page.locator(f"label[for='{box.get_attribute('id')}']").first
        _click(label if label.count() and label.is_visible() else box)
        page.wait_for_timeout(2500)  # list filters
        # some filter panels need an Apply / Show results click
        apply = page.locator(
            "button:visible:has-text('Apply'), button:visible:has-text('Show results')").first
        if apply.count():
            _click(apply)
            page.wait_for_timeout(2500)
        log(
            f"  Brand '{brand}' {'ticked' if box.is_checked() else '(could not confirm tick)'} -> {page.url}")
        turn_off_ee_offers(page)
        load_everything(page)
        _show_all_brands(page)  # list can collapse again after filtering
        full_page(page, number, f"{name}_brand_{slugify(brand)}")


ACCEPT_COOKIES = ("#onetrust-accept-btn-handler, button:has-text('Accept all cookies'), "
                  "button:has-text('Accept all'), button:has-text('Allow all'), "
                  "button:has-text('Accept cookies'), button:has-text('Accept')")

# finds the offers box's scrolling element inside a frame and tags it
FIND_SCROLL_BOX = r"""() => {
    const scrollable = e => e && e.scrollHeight > e.clientHeight + 5 &&
        ['auto', 'scroll'].includes(getComputedStyle(e).overflowY);
    const btn = document.querySelector("[data-testid='page-button']");
    if (!btn) return 'none';
    let el = btn.parentElement;
    while (el && el !== document.body && !scrollable(el)) el = el.parentElement;
    if (el && el !== document.body) { el.setAttribute('data-ss-scrollbox', '1'); return 'element'; }
    // the box is an iframe whose whole page scrolls
    const doc = document.scrollingElement;
    if (doc && doc.scrollHeight > window.innerHeight + 5) return 'document';
    return 'fits';
}"""


def accept_all_cookies(page: Page) -> None:
    """Accept cookies on the page AND inside any embedded frame (offers box)."""
    for frame in page.frames:
        try:
            btn = frame.locator(ACCEPT_COOKIES).first
            if btn.count() and btn.is_visible():
                btn.click(timeout=3000)
                log(
                    f"  Cookies accepted{' (inside the offers box)' if frame != page.main_frame else ''}")
                page.wait_for_timeout(1000)
        except Exception:
            pass


def tall_window_shot(page: Page, number: int, file_name: str) -> None:
    """Full-page picture taken by making the WINDOW as tall as the page.
    Chrome's normal full-page screenshot leaves embedded boxes from other sites
    (like the Student Beans offers frame) blank when they are off-screen; with a
    window this tall everything is on screen, so the box is drawn too."""
    original = page.viewport_size or {"width": 1440, "height": 900}
    dismiss_popups(page)
    scroll_through_page(page)
    open_legal_bits(page)           # 'The legal bit' open in the full page
    out = None
    try:
        h = page.evaluate("document.documentElement.scrollHeight")
        page.set_viewport_size({"width": original["width"],
                                "height": min(max(h, original["height"]), 15000)})
        page.evaluate("window.scrollTo(0, 0)")
        # let the embedded box redraw at the new size
        page.wait_for_timeout(3000)
        page.mouse.move(5, 5)
        out = build_output_path(number, file_name)
        page.screenshot(path=str(out), animations="disabled")
        stamp_url(out, page.url)
        log(f"  Saved -> {out}")
    finally:
        page.set_viewport_size(original)
        page.wait_for_timeout(800)


def wait_for_offers_box(page: Page, timeout_s: int = 45) -> bool:
    """The Student Beans box loads late (often in its own frame, after cookies
    are accepted). Wait until its offer buttons and their images are there."""
    wait_for_page(page)
    for sec in range(timeout_s):
        accept_all_cookies(page)
        if sec % 5 == 0:
            # lazy-loaded frames only start when scrolled to
            scroll_through_page(page)
        for frame in page.frames:
            try:
                n = frame.locator("[data-testid='page-button']").count()
            except Exception:
                continue
            if n:
                try:
                    frame.wait_for_load_state("networkidle", timeout=10000)
                except Exception:
                    pass
                try:
                    frame.wait_for_function(
                        "() => [...document.images].every(i => i.complete)", timeout=10000)
                except Exception:
                    pass
                page.wait_for_timeout(1500)
                log(f"  Offers box loaded ({n} offers) after ~{sec}s")
                return True
        page.wait_for_timeout(1000)
    log(
        f"  Offers box didn't load within {timeout_s}s - taking the page as it is")
    return False


def capture_scroll_box(page: Page, number: int, name: str) -> None:
    """Scroll the offers box a screen at a time; full page after each scroll."""
    accept_all_cookies(page)
    target = None
    for frame in page.frames:
        try:
            kind = frame.evaluate(FIND_SCROLL_BOX)
        except Exception:
            continue
        if kind in ("element", "document"):
            target = (frame, kind)
            break
        if kind == "fits":
            log("  Offers box shows everything already - nothing to scroll")
            return
    if not target:
        log("  Offers box not found - skipping the scrolling")
        return
    frame, kind = target
    el = "document.querySelector('[data-ss-scrollbox]')" if kind == "element" else "document.scrollingElement"
    view = "e.clientHeight" if kind == "element" else "window.innerHeight"
    log(
        f"  Offers box found ({'scrolling box' if kind == 'element' else 'scrolling frame'})")
    for step in range(2, 30):
        at_end = frame.evaluate(f"""() => {{
            const e = {el};
            const before = e.scrollTop;
            e.scrollTop = before + {view} - 60;    // a screen, with a little overlap
            return e.scrollTop === before;          // didn't move -> at the bottom
        }}""")
        if at_end:
            log("  Offers box: reached the bottom")
            return
        page.wait_for_timeout(1200)
        accept_all_cookies(page)
        tall_window_shot(page, number, f"{name}_scrolled_{step:02d}")


def capture_page(page: Page, number: int, name: str, url: str) -> None:
    log(f"[{number}] {name}: {url}")
    if url.startswith("sub:"):
        open_from_secondary_menu(page, url[4:])
        url = page.url
    else:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
    if name in LOAD_MORE_PAGES:
        capture_load_more_gallery(page, number, name, url)
        return
    # 0. always accept cookies
    accept_all_cookies(page)
    if name in SCROLL_BOX_PAGES:
        wait_for_offers_box(page)  # box fully loaded first
    # 0. e.g. "View all smart watches"
    click_first(page, name)
    turn_off_ee_offers(page)  # EE customer offers OFF
    if name in SCROLL_BOX_PAGES:
        # 1. whole page, box drawn
        tall_window_shot(page, number, name)
    else:
        _show_all_brands(page)                        # Brands 'Show more'
        full_page(page, number, name)                 # 1. whole page (no FAQs)
    # every carousel on the page (found automatically, never twice in a run)
    capture_all_new_cards(page, number, name)
    if name in BRAND_FILTER_PAGES:
        # 2. each brand, one by one
        capture_brands(page, number, name, url)
    if name in SCROLL_BOX_PAGES:
        # 2. scroll the offers box
        capture_scroll_box(page, number, name)
    if name in FULL_PAGE_ONLY:
        return
    capture_all_product_pages(page, number, name)     # 2. Next / Load more ...
