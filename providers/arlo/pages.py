"""Arlo pages: the main banner on its own, the whole page with every collapsible section open, and every position of
every slider. The home page also gets every header menu; some page types do more."""
import re
import threading
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import Error as PWError

from ..base import RunCancelled
from ..simplisafe.pages import OPEN_ALL_JS
from . import export

# Cloudflare's "Just a moment... / Performing security verification" page
CHECK_JS = """() => /just a moment/i.test(document.title)
  || /performing security verification|verify you are human/i.test((document.body && document.body.innerText || '').slice(0, 600))"""


def wait_out_check(ctx):
    """Wait while the site's Cloudflare check is on the page. It is never solved or worked around by the tool: with
    the browser window shown it usually passes by itself (or a person can tick its box); hidden, it does not pass."""
    page = ctx.page
    hidden = ctx.setting_on("headless", True) and not ctx.settings.get("own_browser_url")
    seconds = 25 if hidden else 180
    for i in range(seconds):
        ctx.check_cancel()
        try:
            if not page.evaluate(CHECK_JS):
                if i:
                    ctx.log("The check cleared")
                return
        except PWError:      # the page is reloading
            pass
        if i == 8:
            ctx.log("The site's Cloudflare security check is on the page; waiting for it. If it shows a box to tick, "
                    "tick it in the browser window.", "WARNING")
        page.wait_for_timeout(1000)
    raise RuntimeError("the site's Cloudflare security check was not passed "
                       + ("(the browser window is hidden: untick 'Hide the browser window' in the provider's settings)"
                          if hidden else f"in {seconds} seconds (if it shows a box to tick, tick it while the run waits)"))


# Arlo puts pop-ups over the page after a while (log in, a promotion, "Sign up and Save 10%"); they would cover the
# pictures and block clicks. So would the "Need help choosing?" survey in the corner (Hotjar).
NO_POPUP_CSS = ('.react-dialog, .react-dialog__overlay, [class*="cmp-popup-"], [class*="hj-survey"], [id^="_hj"] '
                '{ display: none !important; }')


def open_page(ctx, url):
    ctx.goto(url, settle_ms=3000)
    wait_out_check(ctx)
    try:
        ctx.page.wait_for_load_state("load", timeout=20000)
    except Exception:
        pass
    ctx.dismiss_cookies(wait_ms=6000)
    ctx.page.add_style_tag(content=NO_POPUP_CSS)
    ctx.page.wait_for_timeout(1000)


# the header stays stuck to the top of the window and would lie over the section being photographed
HIDE_STUCK_JS = """el => document.querySelectorAll('body *').forEach(e => {
  if (el.contains(e) || e.contains(el)) return;
  if (['fixed', 'sticky'].includes(getComputedStyle(e).position)) {
    e.setAttribute('data-snap-stuck', e.style.visibility); e.style.visibility = 'hidden'; } })"""
SHOW_STUCK_JS = """() => document.querySelectorAll('[data-snap-stuck]').forEach(e => {
  e.style.visibility = e.getAttribute('data-snap-stuck'); e.removeAttribute('data-snap-stuck'); })"""

# where a section lies on the page: the full width of the page, from its top to its bottom. With band, the whole
# coloured band the section sits in (the nearest block around it that is as wide as the page), if it has one.
SECTION_JS = """(el, o) => {
  const width = document.documentElement.clientWidth;
  let box = el, pad = o.pad;
  if (o.band) {
    for (let p = el; p && p !== document.body; p = p.parentElement)
      if (p.getBoundingClientRect().width >= width - 2) {
        if (p.getBoundingClientRect().height <= el.getBoundingClientRect().height + 700) { box = p; pad = 0; }
        break;
      }
  }
  const r = box.getBoundingClientRect(), all = document.documentElement.scrollHeight;
  const top = Math.max(0, Math.floor(r.top + scrollY - pad));
  return {x: 0, y: top, width, height: Math.min(all, Math.ceil(r.bottom + scrollY + pad)) - top};
}"""


def section_shot(ctx, element, label, section, url=None, pad=0, band=False):
    """A picture of one section of the page, the full width of the page."""
    page = ctx.page
    element.evaluate(HIDE_STUCK_JS)
    try:
        page.wait_for_timeout(300)
        clip = element.evaluate(SECTION_JS, {"pad": pad, "band": band})
        window = page.viewport_size["height"]
        if clip["height"] <= window:
            # it fits in the window: photographed as it stands. A full-page picture resizes the window for a
            # moment, and a slider then lays its cards out again, half a card off.
            scrolled = page.evaluate("y => (window.scrollTo(0, y), window.scrollY)",
                                     max(0, clip["y"] - (window - clip["height"]) // 2))
            page.wait_for_timeout(400)
            clip["y"] = max(0, clip["y"] - scrolled)
            ctx.shot(label, section, full_page=False, clip=clip, url=url)
        else:
            ctx.shot(label, section, clip=clip, url=url)
    finally:
        page.evaluate(SHOW_STUCK_JS)


def banner(ctx):
    """The main banner on its own."""
    ctx.page.evaluate("window.scrollTo(0, 0)")
    ctx.page.wait_for_timeout(600)
    hero = ctx.page.locator(".cmp-teaser:has(h1)").first
    if not hero.count():
        # some pages have a picture in a slider as their banner
        first = ctx.page.locator(".splide:visible").first
        box = first.bounding_box() if first.count() else None
        if box and box["y"] < 250 and box["height"] > 250:
            hero = first
    if hero.count():
        section_shot(ctx, hero, "main banner", "banners")
    else:
        ctx.log("The main banner was not found; photographing the top of the page instead", "WARNING")
        ctx.shot("main banner", "banners", full_page=False)


def full_page(ctx):
    n = ctx.page.evaluate(OPEN_ALL_JS)
    ctx.log(f"Opened {n} collapsible section(s)")
    ctx.page.wait_for_timeout(800)
    ctx.page.evaluate("window.scrollTo(0, 0)")
    ctx.shot("full page", "homepage")


# The slides that are wholly inside the slider's window are returned (by number); the ones cut off at its edge are
# hidden for the picture. If no slide fits whole, nothing is hidden.
WHOLE_SLIDES_JS = """box => {
  const t = (box.querySelector('.splide__track') || box).getBoundingClientRect();
  const slides = [...box.querySelectorAll('.splide__slide:not(.splide__slide--clone)')];
  const whole = [], cut = [];
  slides.forEach((s, i) => {
    const r = s.getBoundingClientRect();
    (r.left >= t.left - 4 && r.right <= t.right + 4 && r.top >= t.top - 4 && r.bottom <= t.bottom + 4
      ? whole : cut).push(i);
  });
  if (whole.length) box.querySelectorAll('.splide__slide').forEach(s => {
    if (!whole.includes(slides.indexOf(s))) { s.setAttribute('data-snap-cut', s.style.visibility); s.style.visibility = 'hidden'; }
  });
  return whole;
}"""
SHOW_SLIDES_JS = """box => box.querySelectorAll('[data-snap-cut]').forEach(s => {
  s.style.visibility = s.getAttribute('data-snap-cut'); s.removeAttribute('data-snap-cut'); })"""


def sliders(ctx, url):
    """Every slider with more than one position: photograph it, press Next, again, until Next is greyed out."""
    page = ctx.page
    boxes = page.locator(".splide:visible")
    for s in range(boxes.count()):
        box = boxes.nth(s)
        nxt = box.locator(".splide__arrow--next")
        prev = box.locator(".splide__arrow--prev")
        label = f"slider {s + 1}"
        try:
            if not nxt.count() or not nxt.first.is_visible():
                dots = box.locator(".splide__pagination__page:visible")
                count = dots.count()
                if count < 2:
                    continue        # everything fits; the full page already shows it
                box.evaluate("e => e.scrollIntoView({block: 'center'})")
                for d in range(count):      # no arrows: a slider with numbered dots
                    ctx.check_cancel()
                    dots.nth(d).click(timeout=3000)
                    page.mouse.move(5, 5)
                    page.wait_for_timeout(1200)
                    section_shot(ctx, box, f"{label} - position {d + 1}", "sliders", url, pad=24)
                continue
            box.evaluate("e => e.scrollIntoView({block: 'center'})")
            page.wait_for_timeout(800)
            for _ in range(30):     # start from the first position
                if not prev.count() or prev.first.is_disabled():
                    break
                prev.first.click(timeout=3000)
                page.wait_for_timeout(700)
                if "splide--loop" in (box.get_attribute("class") or ""):
                    break
            loops = "splide--loop" in (box.get_attribute("class") or "")
            if nxt.first.is_disabled() and not loops:
                continue            # only one position: not really a slider
            slides = box.locator(".splide__slide:not(.splide__slide--clone)").count()
            position, taken, seen = 1, 0, set()
            while position <= 30:
                ctx.check_cancel()
                page.mouse.move(5, 5)
                page.wait_for_timeout(900)      # the slide finishes moving
                whole = set(box.evaluate(WHOLE_SLIDES_JS))
                last = nxt.first.is_disabled() or (loops and position >= slides)
                new = whole - seen
                try:
                    # a picture when a whole row of new cards is in view, and at the end for the cards left over
                    if not whole or not seen or (new and (min(whole) > max(seen) or last)):
                        taken += 1
                        section_shot(ctx, box, f"{label} - position {taken}", "sliders", url, pad=24)
                    seen |= whole
                finally:
                    box.evaluate(SHOW_SLIDES_JS)
                if last:
                    break
                nxt.first.click(timeout=3000)
                position += 1
        except Exception as exc:  # one slider failing must not stop the others
            if isinstance(exc, RunCancelled):
                raise
            ctx.record_error(label, "sliders", exc, url=url)


def menus(ctx):
    """Every header menu that opens: one window picture each. The country / language list is not wanted."""
    page = ctx.page
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(800)
    items = page.locator("button.cmp-header__primary-link--level-0:visible")
    count = items.count()
    if not count:
        ctx.log("No header menu was found", "WARNING")
    for i in range(count):
        ctx.check_cancel()
        item = items.nth(i)
        label = f"menu {' '.join(item.inner_text().split())}"
        try:
            page.mouse.move(1000, 880)
            page.wait_for_timeout(700)
            item.hover(timeout=3000)
            page.wait_for_timeout(600)
            if item.get_attribute("aria-expanded") != "true":
                item.click(timeout=3000)
            page.wait_for_timeout(1500)     # the panel slides open and its pictures load
            ctx.shot(label, "menu", full_page=False)
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
        except Exception as exc:
            if isinstance(exc, RunCancelled):
                raise
            ctx.record_error(label, "menu", exc, url=page.url)


def standard_page(ctx, url):
    open_page(ctx, url)
    home = urlparse(url).path.strip("/").lower() in ("", "en_gb", "en_gb/home")
    banner(ctx)
    full_page(ctx)
    sliders(ctx, url)
    if home:
        menus(ctx)


# the four states of the "Choose your plan now" section: (label, billing option, cameras option of the Secure plan)
PLAN_STATES = [("monthly - single camera", 0, 0), ("monthly - multi cameras", 0, 1),
               ("annually - single camera", 1, 0), ("annually - multi cameras", 1, 1)]


def plans(ctx, url):
    """"Choose your plan now", photographed for both billing periods, each with one and with several cameras."""
    page = ctx.page
    section = page.locator(".cmp-sec-plans-compare").first
    if not section.count():
        raise RuntimeError('the "Choose your plan now" section was not found on the page')
    for name, billing, cameras in PLAN_STATES:
        ctx.check_cancel()
        label = f"choose your plan - {name}"
        try:
            section.evaluate("e => e.scrollIntoView()")
            page.wait_for_timeout(500)
            for group, option in (("secure-plans-billing", billing), ("coverage-Secure", cameras)):
                choice = f"{group}-opt-{option}"
                page.locator(f'label[for="{choice}"]').first.click(timeout=5000)
                page.wait_for_timeout(900)
                if not page.locator(f"#{choice}").is_checked():
                    raise RuntimeError(f"the option {choice} did not switch on")
            page.mouse.move(5, 5)
            page.wait_for_timeout(900)
            section_shot(ctx, section, label, "plans", url, band=True)
        except Exception as exc:  # one state failing must not stop the others
            if isinstance(exc, RunCancelled):
                raise
            ctx.record_error(label, "plans", exc, url=url)


def plans_page(ctx, url):
    """The service plans page: its banner, the whole page, every slider, then the plans in each state."""
    open_page(ctx, url)
    banner(ctx)
    full_page(ctx)
    sliders(ctx, url)
    plans(ctx, url)


# every link to a product's own page, the product cards first (their links carry the colour and the pack)
PRODUCT_LINKS_JS = """() => {
  const links = [...document.querySelectorAll('a[href]')]
    .filter(a => !a.closest('header, footer, nav, #onetrust-consent-sdk, .react-dialog'));
  const cards = links.filter(a => a.closest('.cmp-prod-card'));
  return cards.concat(links.filter(a => !a.closest('.cmp-prod-card'))).map(a => a.href);
}"""


def product_links(hrefs):
    """One link per item. The same product in another pack (t=two.camera.kit) is another item; a plain link to a
    product that is already in the list (a banner, the comparison table, an FAQ) is not."""
    out, items, paths = [], set(), set()
    for href in hrefs:
        u = urlparse(href)
        if not u.netloc.endswith("arlo.com") or not re.fullmatch(r"/en_gb/(doorbells|cameras|bundles)/[^/]+/?", u.path):
            continue
        path = u.path.rstrip("/")
        item = (path, (parse_qs(u.query).get("t") or [""])[0])
        if item in items or (not u.query and path in paths):
            continue
        items.add(item)
        paths.add(path)
        out.append(href)
    return out


# the choices under "Select your secure plan" (Secure Lite Monthly, Cameras Only, ...), by name
PLAN_OPTIONS_JS = """() => [...document.querySelectorAll('.cmp-sec-plan-select__plan-item')].map((e, i) => {
  const t = e.querySelector('.cmp-sec-plan-select__plan-title') || e.querySelector('.cmp-sec-plan-select__btn') || e;
  return (t.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 60) || 'option ' + (i + 1);
})"""

# press the header of the "Product Description" section if it is closed
OPEN_DESCRIPTION_JS = """() => {
  const root = document.querySelector('.cmp-prod-info__accordion') || document;
  const head = [...root.querySelectorAll('[aria-expanded], summary, button')]
    .find(e => /^product description$/i.test((e.textContent || '').replace(/\\s+/g, ' ').trim()));
  if (!head) return;
  if (head.tagName === 'SUMMARY') { head.parentElement.open = true; return; }
  if (head.getAttribute('aria-expanded') === 'false') head.click();
}"""

# where the product's own section (pictures, options, price, description) ends and the next one starts
PRODUCT_END_JS = """() => {
  const info = document.querySelector('.cmp-prod-info__info');
  const width = document.documentElement.clientWidth;
  let box = info;
  for (let p = info; p && p !== document.body; p = p.parentElement)
    if (p.getBoundingClientRect().width >= width - 2) {
      if (p.getBoundingClientRect().height <= info.getBoundingClientRect().height + 500) box = p;
      break;
    }
  return {x: 0, y: 0, width, height: Math.ceil(box.getBoundingClientRect().bottom + scrollY + (box === info ? 40 : 0))};
}"""


def choose_option(ctx, index):
    """Select one of the plan options, with the product description open."""
    page = ctx.page
    item = page.locator(".cmp-sec-plan-select__plan-item").nth(index)
    selected = "e => e.classList.contains('selected') || !!e.querySelector('input:checked')"
    if not item.evaluate(selected):
        button = item.locator(".cmp-sec-plan-select__btn")
        (button.first if button.count() else item).click(timeout=5000)
        page.wait_for_timeout(1200)
        if not item.evaluate(selected):
            raise RuntimeError(f"option {index + 1} did not get selected")
    page.evaluate(OPEN_DESCRIPTION_JS)
    page.wait_for_timeout(700)
    page.mouse.move(5, 5)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(400)


# The choices under "Select your camera kit" (2 Camera Kit, Add On Cam, ...). Each kit is a product of its own, with
# its own SKU and price: [[sku, name], ...], empty for a product that has no kits.
KITS_JS = """() => [...document.querySelectorAll('.cmp-kit-selector__input')].map(i => [
  i.id.replace(/^kit-/, ''),
  ((document.querySelector('label[for="' + i.id + '"]') || {}).textContent || '').replace(/\\s+/g, ' ').trim()])"""

SKU_JS = """() => ((document.querySelector('.cmp-prod-info__prod-pretitle--sku') || {}).textContent || '')
  .replace(/[()\\s]/g, '')"""

# What this run has photographed already, shared by all its browsers: run folder -> {"skus": ..., "paths": ...}.
# The same product is on several listings, and a link can open another kit than the one it names, so a product
# is known by its SKU and not by its address. "paths" are the products whose every kit is done.
_TAKEN = {}
_TAKEN_LOCK = threading.Lock()


def _taken(ctx):
    with _TAKEN_LOCK:
        return _TAKEN.setdefault(ctx.out_dir, {"skus": set(), "paths": set()})


def _claim(taken, sku):
    """True for the first one to ask for this SKU; it is then theirs to photograph."""
    with _TAKEN_LOCK:
        if sku in taken["skus"]:
            return False
        taken["skus"].add(sku)
        return True


def _release(taken, sku):
    with _TAKEN_LOCK:
        taken["skus"].discard(sku)


def select_kit(ctx, sku):
    """Press the kit's button, then load the page it leads to, so it is as a visitor opening it sees it."""
    page = ctx.page
    page.locator(f'label[for="kit-{sku}"]').first.click(timeout=5000)
    page.wait_for_function(f"sku => ({SKU_JS})() === sku", arg=sku, timeout=15000)
    open_page(ctx, page.url)
    if page.evaluate(SKU_JS) != sku:
        raise RuntimeError(f"the page did not open the kit {sku}")


def variant_shots(ctx, name):
    """The product as it is on screen (one kit): the whole page with everything opened and the first plan option
    selected, then every other option from the top of the page down to the end of the product's section."""
    page = ctx.page
    url = page.url
    n = page.evaluate(OPEN_ALL_JS)
    ctx.log(f"Opened {n} collapsible section(s)")
    page.wait_for_timeout(800)
    options = page.evaluate(PLAN_OPTIONS_JS)
    first = name
    if len(options) > 1:
        ctx.log(f"Options: {', '.join(options)}")
        try:
            choose_option(ctx, 0)       # opening everything has pressed the options too
            first = f"{name} - {options[0]}"
        except Exception as exc:
            ctx.log(f"The first option could not be selected: {str(exc).splitlines()[0]}", "WARNING")
    else:
        page.evaluate(OPEN_DESCRIPTION_JS)
    page.evaluate("window.scrollTo(0, 0)")
    ctx.shot(first, "products", url=url)
    export.add_product(ctx, url)
    for i, option in enumerate(options[1:], 1):
        ctx.check_cancel()
        label = f"{name} - {option}"
        try:
            choose_option(ctx, i)
            ctx.shot(label, "products", clip=page.evaluate(PRODUCT_END_JS), url=url)
        except RunCancelled:
            raise
        except Exception as exc:  # one option failing must not stop the others
            ctx.record_error(label, "products", exc, url=url)


def product_page(ctx, href):
    """One product link: every camera kit of the product that this run has not photographed yet."""
    path = urlparse(href).path.rstrip("/")
    slug = path.rsplit("/", 1)[-1]
    taken = _taken(ctx)
    if path in taken["paths"]:
        ctx.log(f"{slug}: already captured in this run, skipped")
        return
    open_page(ctx, href)
    page = ctx.page
    kits = page.evaluate(KITS_JS) or [[page.evaluate(SKU_JS) or path, ""]]
    complete = True
    for sku, kit in kits:
        ctx.check_cancel()
        name = f"product {slug}" + (f" - {kit}" if kit else "")
        if not _claim(taken, sku):
            ctx.log(f"{name} ({sku}): already captured in this run, skipped")
            continue
        try:
            if len(kits) > 1 and page.evaluate(SKU_JS) != sku:
                select_kit(ctx, sku)
            variant_shots(ctx, name)
        except RunCancelled:
            _release(taken, sku)
            raise
        except Exception as exc:  # one kit failing must not stop the others
            _release(taken, sku)    # a later link to it may try again
            complete = False
            ctx.record_error(name, "products", exc, url=href)
    if complete:
        taken["paths"].add(path)


def listing_page(ctx, url):
    """A product listing: the whole page and its sliders, then every item's own page, in a folder named after the listing."""
    open_page(ctx, url)
    full_page(ctx)
    links = product_links(ctx.page.evaluate(PRODUCT_LINKS_JS))
    sliders(ctx, url)
    if not links:
        raise RuntimeError("no product links were found on the listing page")
    ctx.log(f"{len(links)} product page(s) to capture")
    folder = re.sub(r"[^a-z0-9._-]+", "-", urlparse(url).path.rstrip("/").rsplit("/", 1)[-1].lower()).strip("-.")
    ctx.subfolder = folder or "products"
    try:
        for n, href in enumerate(links, 1):
            ctx.check_cancel()
            ctx.log(f"Product {n}/{len(links)}: {href}")
            ctx.progress(n - 1, len(links), f"product {n} of {len(links)}")
            try:
                product_page(ctx, href)
            except RunCancelled:
                raise
            except Exception as exc:  # one product failing must not stop the others
                ctx.record_error(f"product {urlparse(href).path.rsplit('/', 1)[-1]}", "products", exc, url=href)
    finally:
        ctx.subfolder = ""
    ctx.progress(len(links), len(links), "")
