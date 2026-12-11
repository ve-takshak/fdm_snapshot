"""EE homepage, menus, Mobile page and the phone journey (options, deals, plans, checkout, basket).

Also holds the helpers the other EE modules use.
"""

import re
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Page, TimeoutError as PWTimeout

from ..urlbar import add_url_bar
from . import bridge
from .bridge import log

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
PAGES = [
    # (number, page name, url)
    (1, "homepage", "https://ee.co.uk/"),
    (2, "mobile", "https://ee.co.uk/mobile"),   # full page, FAQ opened
]

# Pages that have the sliding hero banner -> each slide gets its own screenshot
HERO_CAROUSEL_PAGES = {"homepage"}
# (the page has several carousels, so target the hero one specifically)
HERO_NAV = ".lc-Carousel-navigation:has(button[aria-controls='hero-carousel'])"

# Pages with the big "hero-carousel-banner" slider (e.g. /mobile) ->
# screenshot each banner one by one, clicking that banner's own Next button
SLIDE_BANNER_PAGES = {"mobile"}

# Tabbed sections that also have the "Show existing customer discount" switch.
# For each tab: click tab -> screenshot -> switch discount on -> screenshot.
#   page name -> list of (section heading text, short name for files)
# Secondary menu (the row under the main menu, e.g. "Explore Phones",
# "Pay monthly phones" ...). After everything else on the page is captured,
# click these items in order and capture what's listed for each.
#   page name -> list of {"label": menu text, "name": short name for files,
#                         "slide_banner": True -> every hero banner one by one}
SECONDARY_NAV = {
    "mobile": [
        {
            "label": "Pay monthly phones",
            "name": "pay_monthly_phones",
            "slide_banner": True,
            # then one screenshot of each of these sections (by heading), FAQs opened,
            # after clicking "Load more" until every phone is showing
            "sections": [("Pay monthly phone deals", "phone_deals")],
            # then tick each of these Brands filters (one at a time) and screenshot again
            "brand_filters": ["Apple"],
        },
    ],
}
# What is chosen on a phone page (page type "Phone journey")
PHONE = {
    "name": "journey",
    "colour": "Black",              # value in "Choose colour"
    "storage": "256GB",             # value in "Choose storage"
    "contract_months": ["12", "24", "36", "48"],
    "upfront_steps": [50, 100],     # upfront £ amounts to screenshot after the default
    "deals": True,                  # open each "Deals & offers" popup
    "plans": True,                  # "Continue to choose your plan" -> each data amount
    "data_exclude": [],
    "plan_sort": "priceAsc",        # "priceAsc" = low to high, "priceDsc" = high to low
    "checkout": True,               # product tabs, a plan, the extras, the basket
}
SECONDARY_NAV_LINKS = "nav[aria-label='secondary'] a[data-testid='secondary-link-item']"

TABS_WITH_TOGGLE = {
    "mobile": [("Mobile phone deals", "phone_deals")],
}

# Top navigation menus: hover each one and screenshot (skip the ones listed)
MENU_PAGES = {"homepage"}
MENU_SKIP = {"insurance"}          # menu names to leave out (lower case)
NAV_LINKS = "nav[aria-label='primary'] a[data-testid='primary-link-item']"

# ---- Carousel groups ------------------------------------------------------
# A group = one or more carousel sections captured TOGETHER in one image.
# Each step: screenshot the group, click Next on every carousel in it, repeat
# until every card in every carousel has been captured.
#   "name"     -> used in the file name
#   "sections" -> heading text of each section (exactly as on the page)
#   "crop"     -> what each screenshot covers:
#       "section"              just the section(s)
#       "page_top_to_section"  top of the page down to the end of the last section
#       "section_to_page_end"  start of the first section down to the page end
#       "full_page"            the entire page

# Menu items to CLICK instead of hover, and what to capture on the page they open:
#   "full_page"       -> full-page screenshot right after opening (FAQs all open)
#   "carousel_groups" -> carousel groups to step through (see above)
#   "faqs_one_by_one" -> at the end, open FAQs one at a time, screenshot each
MENU_CLICK = {
    "brands": {"full_page": True},
    "black friday": {
        "full_page": False,
        "carousel_groups": [
            {
                "name": "categories_and_mobile_deals",
                "sections": [
                    "Deals by category",
                    "Our top mobile, SIM-only and watch deals",
                ],
                "crop": "page_top_to_section",
            },
            {
                "name": "broadband_tech_and_reasons",
                "sections": [
                    "Our top Broadband + TV deals",
                    "Our top Tech + Gaming deals",
                    "Reasons to choose EE",
                ],
                "crop": "section_to_page_end",
            },
        ],
        "faqs_one_by_one": True,
        # After the Black Friday page, go to these pages and do the same kind of steps
        "then_visit": [
            {
                "name": "mobile",
                "url": "https://ee.co.uk/black-friday/mobile",
                "full_page": False,
                "carousel_groups": [
                    {
                        "name": "all_deals",
                        "sections": [
                            "Black Friday iPhone deals",
                            "Black Friday Samsung deals",
                            "Black Friday Google Pixel deals",
                            "Black Friday SIM-only deals",
                            "Black Friday watch and tablet deals",
                            "Reasons to choose EE",
                        ],
                        "crop": "full_page",
                    },
                ],
                "faqs_one_by_one": True,
            },
        ],
    },
}

# Carousel groups on the starting pages themselves (by page name)
CAROUSEL_GROUPS = {
    "homepage": [
        {"name": "ee_for_everyone", "sections": [
            "EE for everyone"], "crop": "section"},
    ],
    "mobile": [
        {"name": "ee_does_more", "sections": [
            "EE Does more"], "crop": "section"},
    ],
}

# On EVERY page the scripts visit, every carousel (any section with Previous /
# Next buttons, e.g. "Trending now across EE", or any new one EE adds later) is
# found automatically and stepped through: Next until every card has been shown.
# Sections a page already handles itself (hero, deals tabs, CAROUSEL_GROUPS,
# tab sections) are skipped, and a carousel is never captured twice in a run.

# Pages with the tabbed deals section -> each tab gets its own screenshot
DEALS_TABS_PAGES = {"homepage"}
DEALS_HEADING = "Phones, broadband and tech deals"

# Put the page URL in a bar across the top of every screenshot (needs Pillow)
STAMP_URL = True

VIEWPORT = {"width": 1440, "height": 900}

# Buttons that accept cookies or close popups (tried in order, first visible wins)
DISMISS_BUTTONS = [
    "#onetrust-accept-btn-handler",
    "button:has-text('Accept all cookies')",
    "button:has-text('Accept all')",
    "button:has-text('Accept cookies')",
    "button:has-text('No thanks')",
    "button:has-text('Not now')",
    "button:has-text('Maybe later')",
    "[role='dialog'] button[aria-label*='close' i]",
    "[aria-modal='true'] button[aria-label*='close' i]",
    "[role='dialog'] button:has-text('Close')",
    "button[aria-label='Close']",
    "button[class*='close' i]:visible",
]

# Known overlay containers that are safe to delete from the DOM
REMOVE_SELECTORS = [
    "#onetrust-consent-sdk",
    "#onetrust-banner-sdk",
    ".onetrust-pc-dark-filter",
    "[id^='QSIFeedback']",
    "[class*='QSIWebResponsive']",
    "[class*='QSIPopOver']",
    "[id*='usabilla' i]",
    "[class*='modal-backdrop']",
    "[class*='overlay-backdrop']",
    "iframe[title*='chat' i]",
    "[id*='chat-widget' i]",
    "[class*='chat-widget' i]",
    "[id*='livechat' i]",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def build_output_path(number: int, page_name: str) -> Path:
    return bridge.new_path(page_name)


def stamp_url(path: Path, url: str) -> None:
    """Called after every screenshot: adds the URL bar and puts the file in the run."""
    _draw_url_bar(path, url)
    bridge.saved(path, url)


def _draw_url_bar(path: Path, url: str) -> None:
    """Add a light-green bar with the page URL across the top of the image."""
    if STAMP_URL:
        add_url_bar(path, url, log)


def dismiss_popups(page: Page) -> None:
    """Click any accept/close buttons, then strip leftover overlays from the DOM."""
    for selector in DISMISS_BUTTONS:
        try:
            btn = page.locator(selector).first
            if btn.is_visible(timeout=300):
                btn.click(timeout=2000)
                page.wait_for_timeout(400)
        except Exception:
            pass  # not present / not clickable -> move on

    try:
        page.evaluate(
            """(selectors) => {
                // 1. Remove known popup containers
                selectors.forEach(sel =>
                    document.querySelectorAll(sel).forEach(el => el.remove()));

                // 2. Remove any visible modal dialogs
                document.querySelectorAll("[role='dialog'], [aria-modal='true']").forEach(el => {
                    const r = el.getBoundingClientRect();
                    if (r.width > 0 && r.height > 0) el.remove();
                });

                // 3. Generic catch-all: big fixed/sticky layers with high z-index
                //    that are not the site header/nav
                const vw = window.innerWidth, vh = window.innerHeight;
                document.querySelectorAll('body *').forEach(el => {
                    const cs = getComputedStyle(el);
                    if (cs.position !== 'fixed') return;
                    if (el.closest('header, nav')) return;
                    const z = parseInt(cs.zIndex, 10) || 0;
                    const r = el.getBoundingClientRect();
                    const coverage = (r.width * r.height) / (vw * vh);
                    if (z >= 1000 && coverage > 0.3) el.remove();
                });

                // 4. Undo scroll-locking that modals put on <html>/<body>
                [document.documentElement, document.body].forEach(el => {
                    if (!el) return;   // page still loading
                    el.style.setProperty('overflow', 'visible', 'important');
                    el.style.setProperty('position', 'static', 'important');
                    el.classList.remove('modal-open', 'no-scroll', 'overflow-hidden');
                });
            }""",
            REMOVE_SELECTORS,
        )
    except Exception as e:
        # happens if the page is navigating right now - harmless, skip this sweep
        log(f"  (popup cleanup skipped: {str(e).splitlines()[0][:80]})")


def register_popup_handlers(page: Page) -> None:
    """Auto-dismiss popups that appear unexpectedly while Playwright is acting."""

    def accept_cookies(*_):
        try:
            page.locator("#onetrust-accept-btn-handler").click(timeout=2000)
        except Exception:
            page.evaluate(
                "document.querySelector('#onetrust-consent-sdk')?.remove()")

    page.add_locator_handler(page.locator(
        "#onetrust-banner-sdk"), accept_cookies)
    resume_dialog_handler(page)


_DIALOG_HANDLER = bridge.PerBrowserDict(locator=None)


def _close_dialog_handler(page: Page):
    def close_dialog(*_):
        dismiss_popups(page)
    return close_dialog


def pause_dialog_handler(page: Page) -> None:
    """Stop auto-closing dialogs (needed when WE open a popup on purpose)."""
    loc = _DIALOG_HANDLER["locator"]
    if loc is not None:
        try:
            page.remove_locator_handler(loc)
        except Exception:
            pass
        _DIALOG_HANDLER["locator"] = None


def resume_dialog_handler(page: Page) -> None:
    """Auto-close unexpected dialogs / surveys again."""
    if _DIALOG_HANDLER["locator"] is None:
        loc = page.locator("[aria-modal='true'], [id^='QSIFeedback']").first
        page.add_locator_handler(loc, _close_dialog_handler(page))
        _DIALOG_HANDLER["locator"] = loc


def scroll_through_page(page: Page) -> None:
    """Scroll to the bottom in steps so lazy-loaded images/sections render."""
    page.evaluate(
        """async () => {
            const sleep = ms => new Promise(r => setTimeout(r, ms));
            let last = -1;
            while (window.scrollY !== last) {
                last = window.scrollY;
                window.scrollBy(0, window.innerHeight * 0.8);
                await sleep(350);
            }
            window.scrollTo(0, 0);
        }"""
    )
    page.wait_for_timeout(800)


def wait_for_all_images(page: Page, timeout_ms: int = 20000) -> None:
    """Slow scroll (so lazy images start), force lazy images to load, then wait
    until every visible <img> has finished loading (or the timeout passes)."""
    page.evaluate(
        "document.querySelectorAll('img[loading=lazy]').forEach(i => i.loading = 'eager')")
    page.evaluate(
        """async () => {
            const sleep = ms => new Promise(r => setTimeout(r, ms));
            let last = -1;
            while (window.scrollY !== last) {
                last = window.scrollY;
                window.scrollBy(0, window.innerHeight * 0.5);
                await sleep(600);
            }
        }"""
    )
    try:
        page.wait_for_function(
            """() => [...document.images]
                    .filter(i => i.offsetParent !== null)
                    .every(i => i.complete && i.naturalWidth > 0)""",
            timeout=timeout_ms,
        )
    except PWTimeout:
        log("  (some images still loading - continuing)")
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(2000)


def expand_all_faqs(page: Page) -> None:
    """Open every FAQ/accordion item on the page."""
    # Mark collapsed FAQ toggles (outside the header/nav so menus aren't opened)
    count = page.evaluate(
        """() => {
            document.querySelectorAll('details').forEach(d => d.open = true);

            const isFaqArea = el => {
                const box = el.closest(
                    "[class*='faq' i], [id*='faq' i], [class*='accordion' i], " +
                    "[id*='accordion' i], [data-testid*='faq' i], [data-testid*='accordion' i]"
                );
                if (box) return true;
                // Section whose heading says FAQ / Frequently asked
                const section = el.closest('section, [class*="section" i]');
                const h = section?.querySelector('h1,h2,h3,h4');
                return !!h && /faq|frequently asked|questions/i.test(h.textContent);
            };

            let n = 0;
            document.querySelectorAll("[aria-expanded='false']").forEach(el => {
                if (el.closest('header, nav, footer')) return;
                if (!isFaqArea(el)) return;
                el.setAttribute('data-ss-faq', String(n++));
            });
            return n;
        }"""
    )
    log(f"  Found {count} collapsed FAQ item(s)")

    # Click them like a real user
    for i in range(count):
        toggle = page.locator(f"[data-ss-faq='{i}']")
        try:
            if toggle.get_attribute("aria-expanded") == "false":
                toggle.scroll_into_view_if_needed(timeout=2000)
                toggle.click(timeout=2000)
                page.wait_for_timeout(250)
        except Exception:
            pass

    # Fallback: force panels open (handles "only one open at a time" accordions)
    page.evaluate(
        """() => {
            document.querySelectorAll('[data-ss-faq]').forEach(t => {
                t.setAttribute('aria-expanded', 'true');
                const id = t.getAttribute('aria-controls');
                const panel = id ? document.getElementById(id) : t.nextElementSibling;
                if (!panel) return;
                panel.removeAttribute('hidden');
                panel.setAttribute('aria-hidden', 'false');
                panel.style.setProperty('display', 'block', 'important');
                panel.style.setProperty('height', 'auto', 'important');
                panel.style.setProperty('max-height', 'none', 'important');
                panel.style.setProperty('overflow', 'visible', 'important');
                panel.style.setProperty('visibility', 'visible', 'important');
                panel.style.setProperty('opacity', '1', 'important');
            });
        }"""
    )
    page.wait_for_timeout(500)


# ---------------------------------------------------------------------------
# Hero carousel (sliding banner)
# ---------------------------------------------------------------------------
def get_slide_position(page: Page):
    """Read the '4 of 7' counter -> (4, 7)."""
    label = page.locator(f"{HERO_NAV} span[aria-label*=' of ']").first.get_attribute(
        "aria-label", timeout=3000
    )
    m = re.search(r"(\d+)\s+of\s+(\d+)", label or "")
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def click_and_wait_for_slide(page: Page, button, expected: int) -> None:
    """Click Prev/Next and wait until the counter shows the expected slide."""
    button.click(timeout=3000)
    for _ in range(30):  # up to ~3s
        current, _total = get_slide_position(page)
        if current == expected:
            break
        page.wait_for_timeout(100)
    page.wait_for_timeout(1000)  # let the slide animation finish


def capture_hero_banners(page: Page, number: int, name: str) -> list:
    nav = page.locator(HERO_NAV).first
    try:
        nav.wait_for(state="visible", timeout=10000)
    except PWTimeout:
        log("  Hero carousel not found - skipping banner screenshots")
        return []

    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(500)

    # 1. Stop autoplay so the slide doesn't change mid-screenshot
    pause_btn = nav.locator("button[aria-label='Pause']")
    if pause_btn.count() and pause_btn.is_visible():
        pause_btn.click()
        page.wait_for_timeout(300)

    # 2. Mark the whole banner (slides + nav controls) so we can screenshot just it
    page.evaluate(
        """(sel) => {
            const nav = document.querySelector(sel);
            const slides = document.getElementById('hero-carousel');
            let el = nav;
            while (el && slides && !el.contains(slides)) el = el.parentElement;
            (el || slides || nav.parentElement).setAttribute('data-ss-hero', '1');
        }""",
        HERO_NAV,
    )
    banner = page.locator("[data-ss-hero='1']")

    prev_btn = nav.locator("button[aria-label='Previous']")
    next_btn = nav.locator("button[aria-label='Next']")

    current, total = get_slide_position(page)
    if not total:
        log("  Couldn't read slide counter - skipping banner screenshots")
        return []
    log(f"  Hero carousel: {total} banner(s), currently on {current}")

    # 3. Rewind to slide 1
    while current != 1:
        click_and_wait_for_slide(page, prev_btn, current - 1)
        current, _ = get_slide_position(page)

    # 4. Screenshot each slide, clicking Next between them
    saved = []
    for i in range(1, total + 1):
        if i > 1:
            click_and_wait_for_slide(page, next_btn, i)

        # wait for this slide's images to finish loading
        try:
            page.wait_for_function(
                """() => [...document.querySelectorAll("[data-ss-hero='1'] img")]
                        .every(img => img.complete)""",
                timeout=5000,
            )
        except PWTimeout:
            pass

        dismiss_popups(page)
        out = build_output_path(number, f"{name}_banner_{i:02d}")
        banner.screenshot(path=str(out), animations="disabled")
        stamp_url(out, page.url)
        log(f"  Banner {i}/{total} -> {out}")
        saved.append(out)

    return saved


# ---------------------------------------------------------------------------
# Tabbed deals section ("Phones, broadband and tech deals")
# ---------------------------------------------------------------------------
def slugify(text: str) -> str:
    text = text.strip().lower().replace("&", "and")
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def capture_deals_tabs(page: Page, number: int, name: str) -> list:
    # Mark the section that holds the heading + tabs + cards
    found = page.evaluate(
        """(headingText) => {
            let section = null;
            const heading = [...document.querySelectorAll('h1,h2,h3')]
                .find(h => h.textContent.trim().toLowerCase() === headingText.toLowerCase());
            if (heading) section = heading.closest('.lc-Container--section') || heading.parentElement;
            if (!section || !section.querySelector("[role='tablist']")) {
                // fallback: first tab list on the page outside header/nav
                const tl = [...document.querySelectorAll("[role='tablist']")]
                    .find(t => !t.closest('header, nav'));
                if (!tl) return false;
                section = tl.closest('.lc-Container--section') || tl.closest('section') || tl.parentElement;
            }
            section.setAttribute('data-ss-deals', '1');
            return true;
        }""",
        DEALS_HEADING,
    )
    if not found:
        log("  Deals tabs section not found - skipping")
        return []

    section = page.locator("[data-ss-deals='1']")
    tabs = section.locator("[role='tab']")
    total = tabs.count()
    log(f"  Deals section: {total} tab(s)")

    saved = []
    for i in range(total):
        tab = tabs.nth(i)
        label = tab.inner_text().strip()

        # Scroll so the section sits below the sticky header, then click the tab
        section.evaluate(
            "el => { el.scrollIntoView({block: 'start'}); window.scrollBy(0, -120); }")
        page.wait_for_timeout(400)
        tab.click(timeout=3000)

        # Wait until this tab is selected and its panel is showing
        try:
            page.wait_for_function(
                "el => el.getAttribute('aria-selected') === 'true'",
                arg=tab.element_handle(),
                timeout=3000,
            )
            panel_id = tab.get_attribute("aria-controls")
            if panel_id:
                page.locator(f"[id='{panel_id}']").wait_for(
                    state="visible", timeout=3000)
                # lazy-loaded card images in this panel
                page.wait_for_function(
                    """(id) => [...document.getElementById(id).querySelectorAll('img')]
                            .every(img => img.complete && img.naturalWidth > 0)""",
                    arg=panel_id,
                    timeout=6000,
                )
        except PWTimeout:
            pass
        page.wait_for_timeout(700)  # tab/carousel animation

        dismiss_popups(page)
        out = build_output_path(
            number, f"{name}_deals_{i + 1:02d}_{slugify(label)}")
        section.screenshot(path=str(out), animations="disabled")
        stamp_url(out, page.url)
        log(f"  Tab {i + 1}/{total} '{label}' -> {out}")
        saved.append(out)

    return saved


# ---------------------------------------------------------------------------
# Card carousels with Previous / Next arrows (e.g. "EE for everyone")
# ---------------------------------------------------------------------------
def screenshot_sections(page: Page, sections: list, out: Path, crop: str = "section") -> None:
    """One screenshot covering all the given sections (top of the first to the
    bottom of the last), optionally stretched to the page top or page end."""
    boxes = [
        s.evaluate(
            """el => {
                const r = el.getBoundingClientRect();
                return { top: r.top + window.scrollY, bottom: r.bottom + window.scrollY };
            }"""
        )
        for s in sections
    ]
    top = min(b["top"] for b in boxes)
    bottom = max(b["bottom"] for b in boxes)
    page_h = page.evaluate("document.documentElement.scrollHeight")
    page_w = page.evaluate("document.documentElement.clientWidth")

    if crop == "section":
        y, h = top, bottom - top
    elif crop == "page_top_to_section":
        y, h = 0, bottom
    elif crop == "section_to_page_end":
        y, h = top, page_h - top
    elif crop == "full_page":
        y, h = 0, page_h
    else:
        raise ValueError(f"Unknown crop option: {crop}")

    # Scroll to top so the sticky header sits at the top of the page image,
    # and park the mouse so nothing is hovered
    page.evaluate("window.scrollTo(0, 0)")
    vp = page.viewport_size or VIEWPORT
    page.mouse.move(vp["width"] // 2, vp["height"] - 5)
    page.wait_for_timeout(400)

    safe_screenshot(page, out, clip={
                    "x": 0, "y": y, "width": page_w, "height": h})
    stamp_url(out, page.url)


# Chrome can't draw one picture taller than ~16,000 px: very long pages come out
# with the top of the page repeated at the bottom. So tall pages are captured
# in slices of this height and stitched back together.
SLICE_PX = 8000


def _has_embedded_frame(page: Page, top: float, bottom: float) -> bool:
    """Is there a visible <iframe> (video, offers box ...) inside this area?"""
    return page.evaluate(
        """([top, bottom]) => [...document.querySelectorAll('iframe')].some(f => {
            const r = f.getBoundingClientRect();
            const y = r.top + window.scrollY;
            return r.width > 80 && r.height > 80 && f.offsetParent !== null
                   && y < bottom && y + r.height > top;
        })""",
        [top, bottom],
    )


def _screen_by_screen(page: Page, path, clip: dict) -> None:
    """Scroll through the area one screen at a time, take a normal screenshot of
    each screen (everything on screen gets drawn, embedded frames included) and
    stitch them. Sticky/fixed bars are hidden after the first screen (and from
    the start when the area doesn't begin at the top) so they don't repeat."""
    from io import BytesIO
    from PIL import Image
    vh = (page.viewport_size or VIEWPORT)["height"]
    hide = """() => document.querySelectorAll('body *').forEach(e => {
        const p = getComputedStyle(e).position;
        if ((p === 'fixed' || p === 'sticky') && e.style.visibility !== 'hidden') {
            e.setAttribute('data-ss-hidden', e.style.visibility || '-');
            e.style.visibility = 'hidden';
        }
    })"""
    unhide = """() => document.querySelectorAll('[data-ss-hidden]').forEach(e => {
        const v = e.getAttribute('data-ss-hidden');
        e.style.visibility = v === '-' ? '' : v;
        e.removeAttribute('data-ss-hidden');
    })"""
    pieces, y, end, first = [], clip["y"], clip["y"] + clip["height"], True
    try:
        if clip["y"] > 0:
            page.evaluate(hide)
        while y < end - 1:
            page.evaluate(f"window.scrollTo(0, {y})")
            page.wait_for_timeout(1500 if first else 600)  # frames/images draw
            if not first:
                page.evaluate(hide)
            sy = page.evaluate("window.scrollY")
            # > 0 when the page can't scroll further
            offset = int(round(y - sy))
            take = int(min(vh - offset, end - y))
            if take <= 0:
                break
            img = Image.open(BytesIO(page.screenshot(
                animations="disabled"))).convert("RGB")
            pieces.append(img.crop((int(clip["x"]), offset,
                                    int(clip["x"] + clip["width"]), offset + take)))
            y += take
            first = False
    finally:
        page.evaluate(unhide)
        page.evaluate("window.scrollTo(0, 0)")
    out = Image.new("RGB", (pieces[0].width, sum(
        p_.height for p_ in pieces)), "white")
    top = 0
    for p_ in pieces:
        out.paste(p_, (0, top))
        top += p_.height
    out.save(str(path))


def safe_screenshot(page: Page, path, clip: dict = None) -> None:
    """Full-page (or clipped) screenshot that also works for very tall pages."""
    page_w = page.evaluate("document.documentElement.clientWidth")
    page_h = page.evaluate("document.documentElement.scrollHeight")
    if clip is None:
        clip = {"x": 0, "y": 0, "width": page_w, "height": page_h}
    if _has_embedded_frame(page, clip["y"], clip["y"] + clip["height"]):
        # embedded videos/boxes from other sites (e.g. the YouTube video on the
        # iPhone 'Features' tab) come out BLANK in Chrome's full-page capture
        # -> capture screen by screen instead, so they are really drawn
        _screen_by_screen(page, path, clip)
        return
    if clip["height"] <= SLICE_PX:
        page.screenshot(path=str(path), full_page=True,
                        clip=clip, animations="disabled")
        return
    from PIL import Image
    parts, y, end, n = [], clip["y"], clip["y"] + clip["height"], 0
    while y < end:
        h = min(SLICE_PX, end - y)
        part = Path(str(path) + f".part{n}.png")
        page.screenshot(path=str(part), full_page=True, animations="disabled",
                        clip={"x": clip["x"], "y": y, "width": clip["width"], "height": h})
        parts.append(part)
        y += h
        n += 1
    imgs = [Image.open(p_).convert("RGB") for p_ in parts]
    out = Image.new("RGB", (imgs[0].width, sum(
        i.height for i in imgs)), "white")
    top = 0
    for im in imgs:
        out.paste(im, (0, top))
        top += im.height
    out.save(str(path))
    for im, p_ in zip(imgs, parts):
        im.close()
        p_.unlink(missing_ok=True)


def scroll_into_view_below_header(locator) -> None:
    locator.evaluate(
        "el => { el.scrollIntoView({block: 'start'}); window.scrollBy(0, -150); }")


def find_carousel(page: Page, heading: str):
    """Find the section with this heading and ONLY the Prev/Next buttons that
    sit inside it and control its own carousel."""
    marker = f"carousel-{slugify(heading)}"
    carousel_id = page.evaluate(
        """([headingText, marker]) => {
            const heading = [...document.querySelectorAll('.lc-Heading, h1, h2, h3, h4')]
                .find(h => h.textContent.trim().toLowerCase() === headingText.toLowerCase());
            if (!heading) return null;
            const section = heading.closest('.lc-Container--section') || heading.parentElement;
            const carousel = section.querySelector("[aria-roledescription='carousel']");
            if (!carousel || !carousel.id) return null;
            section.setAttribute('data-ss-section', marker);
            return carousel.id;
        }""",
        [heading, marker],
    )
    if not carousel_id:
        log(f"  '{heading}' carousel not found - skipping it")
        return None

    section = page.locator(f"[data-ss-section='{marker}']")
    next_btn = section.locator(
        f"button[aria-label='Next'][aria-controls='{carousel_id}']")
    prev_btn = section.locator(
        f"button[aria-label='Previous'][aria-controls='{carousel_id}']")
    if next_btn.count() != 1:
        log(
            f"  Expected 1 Next button in '{heading}', found {next_btn.count()} - skipping it")
        return None
    log(f"  '{heading}': using buttons for #{carousel_id}")
    return {"heading": heading, "id": carousel_id, "section": section,
            "next": next_btn, "prev": prev_btn, "seen": set(), "total": 0}


def advance_carousel(page: Page, c: dict) -> None:
    """Click Next until the first not-yet-captured card is the left-most one
    (or the carousel can't move further) -> no repeated cards."""
    scroll_into_view_below_header(c["section"])
    page.wait_for_timeout(400)
    first_unseen = min(set(range(1, c["total"] + 1)) - c["seen"])
    for _ in range(c["total"]):
        if c["next"].is_disabled():
            break
        c["next"].click(timeout=3000)
        page.wait_for_timeout(600)
        now_visible = get_visible_slides(page, c["id"])["visible"]
        if now_visible and min(now_visible) >= first_unseen:
            break


def capture_carousel_group(page: Page, number: int, name: str, group: dict) -> list:
    """Screenshot several carousels together; click Next on each between shots."""
    carousels = [c for c in (find_carousel(page, h)
                             for h in group["sections"]) if c]
    if not carousels:
        return []

    # Rewind each carousel to its first card
    for c in carousels:
        scroll_into_view_below_header(c["section"])
        page.wait_for_timeout(400)
        for _ in range(20):
            if c["prev"].count() == 0 or c["prev"].is_disabled():
                break
            c["prev"].click()
            page.wait_for_timeout(600)

    saved = []
    step = 1
    for _ in range(50):  # safety limit
        page.wait_for_timeout(900)  # slide animation + images
        dismiss_popups(page)

        # Which cards are on show now, and is any of them new?
        new_cards = False
        shown = []
        for c in carousels:
            info = get_visible_slides(page, c["id"])
            visible = set(info["visible"])
            c["total"] = info["total"]
            if visible - c["seen"]:
                new_cards = True
            c["seen"] |= visible
            shown.append(sorted(visible))

        if new_cards:
            for c in carousels:
                wait_for_visible_slide_images(page, c["id"])
                c["next"].evaluate("b => b.blur()")  # no 'Next' tooltip
            out = build_output_path(
                number, f"{name}_{group['name']}_{step:02d}")
            screenshot_sections(page, [c["section"]
                                for c in carousels], out, group["crop"])
            log(f"  {group['name']} step {step} (cards {shown}) -> {out}")
            saved.append(out)
            step += 1

        # Click Next on every carousel that still has cards we haven't captured
        moved = False
        for c in carousels:
            if len(c["seen"]) >= c["total"] or c["next"].is_disabled():
                continue
            advance_carousel(page, c)
            moved = True
        if not moved:
            break

    return saved


# Run-wide memory of FAQs / popups already captured, so repeats are skipped
_SEEN_CONTENT = bridge.PerBrowserSet()


def already_captured(kind: str, text: str) -> bool:
    """True if this exact content was captured earlier in the run; else remember it."""
    key = (kind, re.sub(r"\s+", " ", text or "").strip().lower())
    if not key[1]:
        return False
    if key in _SEEN_CONTENT:
        return True
    _SEEN_CONTENT.add(key)
    return False


def capture_faqs_one_by_one(page: Page, number: int, name: str) -> list:
    """For one-at-a-time accordions: open each FAQ in turn and screenshot it."""
    count = page.evaluate(
        """() => {
            const isFaqArea = el => {
                const box = el.closest(
                    "[class*='faq' i], [id*='faq' i], [class*='accordion' i], " +
                    "[id*='accordion' i], [data-testid*='faq' i], [data-testid*='accordion' i]"
                );
                if (box) return true;
                const section = el.closest('section, [class*="section" i]');
                const h = section?.querySelector('h1,h2,h3,h4');
                return !!h && /faq|frequently asked|questions/i.test(h.textContent);
            };
            let n = 0;
            document.querySelectorAll('[aria-expanded]').forEach(el => {
                if (el.closest('header, nav, footer')) return;
                if (!isFaqArea(el)) return;
                el.setAttribute('data-ss-faq-one', String(n++));
                const section = el.closest('.lc-Container--section') || el.closest('section')
                                || el.parentElement;
                section.setAttribute('data-ss-faq-section', '1');
            });
            return n;
        }"""
    )
    if not count:
        log("  No FAQs found - skipping")
        return []
    log(f"  FAQs: {count} question(s), opening one at a time")

    faq_sections = page.locator("[data-ss-faq-section='1']").all()
    saved = []
    for i in range(count):
        toggle = page.locator(f"[data-ss-faq-one='{i}']")
        question = (toggle.inner_text().strip().splitlines() or [""])[0]

        # question + answer text (the answer is in the page even while closed)
        answer = toggle.evaluate(
            """el => {
                const id = el.getAttribute('aria-controls');
                const panel = id ? document.getElementById(id) : null;
                return panel ? panel.textContent : '';
            }"""
        )
        if already_captured("faq", question + " || " + answer):
            log(
                f"  FAQ {i + 1}/{count} '{question[:50]}' - already captured, skipping")
            continue

        scroll_into_view_below_header(toggle)
        page.wait_for_timeout(300)
        if toggle.get_attribute("aria-expanded") != "true":
            toggle.click(timeout=3000)
        try:
            page.wait_for_function(
                "el => el.getAttribute('aria-expanded') === 'true'",
                arg=toggle.element_handle(),
                timeout=3000,
            )
        except PWTimeout:
            pass
        page.wait_for_timeout(700)  # open animation
        toggle.evaluate("el => el.blur()")

        slug = slugify(question)[:40].strip("_")
        out = build_output_path(
            number, f"{name}_faq_{i + 1:02d}" + (f"_{slug}" if slug else ""))
        screenshot_sections(page, faq_sections, out, "section")
        log(f"  FAQ {i + 1}/{count} '{question[:50]}' -> {out}")
        saved.append(out)

    return saved


def capture_slide_banner(page: Page, number: int, name: str) -> list:
    """Banner slider like the one on /mobile. Its controls are a bar with
    Previous / '2 of 5' / Pause / Next. Screenshot every banner one by one."""
    found = page.evaluate(
        r"""() => {
            const heading = document.querySelector("[data-testid='banner-heading']");
            if (!heading) return 'no-banner';
            const isControlBar = bar =>
                bar.querySelector(":scope > button[aria-label='Next']") &&
                [...bar.querySelectorAll(':scope > span[aria-label]')]
                    .some(s => /^\d+\s+of\s+\d+$/.test(s.getAttribute('aria-label')));
            // Walk up from the banner text to the nearest element that holds
            // the control bar -> that's this banner (and only this banner)
            let el = heading.parentElement;
            while (el && el !== document.body) {
                const bar = [...el.querySelectorAll('div')]
                    .find(d => isControlBar(d) && !d.closest('header, nav'));
                if (bar) {
                    el.setAttribute('data-ss-slide-banner', '1');
                    bar.setAttribute('data-ss-slide-banner-nav', '1');
                    return 'ok';
                }
                el = el.parentElement;
            }
            return 'no-controls';
        }"""
    )
    if found != "ok":
        log(
            f"  Slide banner: {'not found' if found == 'no-banner' else 'controls not found'} - skipping")
        return []

    banner = page.locator("[data-ss-slide-banner='1']")
    nav = page.locator("[data-ss-slide-banner-nav='1']")
    prev_btn = nav.locator(":scope > button[aria-label='Previous']")
    next_btn = nav.locator(":scope > button[aria-label='Next']")
    pause_btn = nav.locator(":scope > button[aria-label='Pause']")
    counter = nav.locator(":scope > span[aria-label*=' of ']")

    def position():
        m = re.search(r"(\d+)\s+of\s+(\d+)",
                      counter.first.get_attribute("aria-label") or "")
        return (int(m.group(1)), int(m.group(2))) if m else (None, None)

    def go(button, expected):
        button.click(timeout=3000)
        for _ in range(30):  # wait up to ~3s for the counter to update
            if position()[0] == expected:
                break
            page.wait_for_timeout(100)
        page.wait_for_timeout(1000)  # slide animation

    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(500)

    # 1. Stop autoplay
    if pause_btn.count() and pause_btn.is_visible():
        pause_btn.click()
        page.wait_for_timeout(300)

    current, total = position()
    if not total:
        log("  Slide banner: couldn't read the 'x of y' counter - skipping")
        return []
    log(f"  Slide banner: {total} banner(s), currently on {current}")

    # 2. Rewind to banner 1
    while current != 1:
        go(prev_btn, current - 1)
        current, _ = position()

    # 3. Screenshot each banner, clicking Next between them
    saved = []
    for i in range(1, total + 1):
        if i > 1:
            go(next_btn, i)
        try:
            page.wait_for_function(
                """() => [...document.querySelectorAll("[data-ss-slide-banner='1'] img")]
                        .every(img => img.complete)""",
                timeout=5000,
            )
        except PWTimeout:
            pass

        dismiss_popups(page)
        next_btn.evaluate("b => b.blur()")  # no tooltip
        vp = page.viewport_size or VIEWPORT
        page.mouse.move(vp["width"] // 2, vp["height"] - 5)

        out = build_output_path(number, f"{name}_banner_{i:02d}")
        banner.screenshot(path=str(out), animations="disabled")
        stamp_url(out, page.url)
        log(f"  Banner {i}/{total} -> {out}")
        saved.append(out)

    return saved


def capture_tabs_with_toggle(page: Page, number: int, name: str,
                             heading: str, short_name: str) -> list:
    """Click each tab in the section; for each: screenshot with the discount
    switch OFF, turn it ON, screenshot again."""
    marker = f"tabs-{short_name}"
    found = page.evaluate(
        """([headingText, marker]) => {
            const h = [...document.querySelectorAll('.lc-Heading, h1, h2, h3')]
                .find(e => e.textContent.trim().toLowerCase() === headingText.toLowerCase());
            if (!h) return false;
            const section = h.closest('.lc-Container--section') || h.parentElement;
            if (!section.querySelector("[role='tab']")) return false;
            section.setAttribute('data-ss-tabs', marker);
            return true;
        }""",
        [heading, marker],
    )
    if not found:
        log(f"  '{heading}' tabs not found - skipping")
        return []

    section = page.locator(f"[data-ss-tabs='{marker}']")
    tabs = section.locator("[role='tab']")
    total = tabs.count()
    log(f"  '{heading}': {total} tab(s)")

    # the switch inside the tab panel that is currently showing
    active_panel = "[role='tabpanel'][aria-hidden='false']"
    switch_input = section.locator(
        f"{active_panel} input[role='switch']").first
    switch_label = section.locator(f"{active_panel} label.lc-Switch").first

    def wait_for_panel():
        try:  # wait for the product cards + their images in the shown panel
            page.wait_for_function(
                """(marker) => {
                    const p = document.querySelector(
                        `[data-ss-tabs='${marker}'] [role='tabpanel'][aria-hidden='false']`);
                    if (!p || !p.querySelector("[data-testid='product-card']")) return false;
                    return [...p.querySelectorAll('img')].every(i => i.complete);
                }""",
                arg=marker,
                timeout=8000,
            )
        except PWTimeout:
            pass
        page.wait_for_timeout(800)

    def set_switch(on: bool) -> bool:
        if switch_input.count() == 0:
            return False
        if switch_input.is_checked() != on:
            if switch_label.count():
                switch_label.click(timeout=3000)
            else:
                switch_input.click(force=True, timeout=3000)
            page.wait_for_timeout(1500)  # prices update
            wait_for_panel()
        return True

    saved = []
    for i in range(total):
        tab = tabs.nth(i)
        label = tab.inner_text().strip()
        slug = f"{short_name}_{i + 1:02d}_{slugify(label)}"

        scroll_into_view_below_header(section)
        page.wait_for_timeout(300)
        tab.click(timeout=3000)
        try:
            page.wait_for_function(
                "el => el.getAttribute('aria-selected') === 'true'",
                arg=tab.element_handle(), timeout=3000,
            )
        except PWTimeout:
            pass
        wait_for_panel()
        dismiss_popups(page)

        # 1) discount switch OFF
        has_switch = set_switch(False)
        out = build_output_path(
            number, f"{name}_{slug}" + ("_discount_off" if has_switch else ""))
        screenshot_sections(page, [section], out, "section")
        log(f"  Tab '{label}' -> {out}")
        saved.append(out)

        # 2) discount switch ON
        if has_switch:
            scroll_into_view_below_header(section)
            set_switch(True)
            dismiss_popups(page)
            out = build_output_path(number, f"{name}_{slug}_discount_on")
            screenshot_sections(page, [section], out, "section")
            log(f"  Tab '{label}' (discount on) -> {out}")
            saved.append(out)
        else:
            log(f"  Tab '{label}': no discount switch found")

    return saved


def capture_secondary_nav(page: Page, number: int, name: str) -> list:
    """Click items in the secondary menu one after another and capture each page."""
    saved = []
    for item in SECONDARY_NAV.get(name, []):
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(400)
        link = page.locator(
            f"{SECONDARY_NAV_LINKS}[aria-label='{item['label']}']").first
        if link.count() == 0:
            log(f"  Secondary menu '{item['label']}' not found - skipping")
            continue

        log(f"  Secondary menu: clicking '{item['label']}'")
        dismiss_popups(page)
        target_path = urlparse(link.get_attribute(
            "href") or "").path.rstrip("/")
        link.click(timeout=5000)
        try:  # wait until we're really on the new page
            page.wait_for_url(
                lambda u: urlparse(u).path.rstrip("/") == target_path, timeout=30000
            )
        except PWTimeout:
            log(f"  (still not on {target_path} after 30s - carrying on)")
        page.wait_for_load_state("domcontentloaded", timeout=60000)
        wait_for_page(page)
        dismiss_popups(page)

        file_name = f"{name}_{item['name']}"
        if item.get("slide_banner"):
            saved += capture_slide_banner(page, number, file_name)

        if item.get("sections"):
            scroll_through_page(page)   # load lazy phone cards / images
            dismiss_popups(page)
            for heading, short_name in item["sections"]:
                # 1) everything: Load more until it's gone
                section = mark_section(page, heading, short_name)
                if section is None:
                    continue
                load_all_cards(page, heading, short_name)
                saved += capture_section_by_heading(page,
                                                    number, file_name, heading, short_name)

                # 2) each brand filter, e.g. Apple
                for brand in item.get("brand_filters", []):
                    if apply_brand_filter(page, heading, short_name, brand):
                        load_all_cards(page, heading, short_name)
                        saved += capture_section_by_heading(
                            page, number, file_name, heading, f"{short_name}_{slugify(brand)}"
                        )
                        apply_brand_filter(
                            page, heading, short_name, brand, on=False)  # untick again

        # every carousel on this page (found automatically)
        saved += capture_all_new_cards(page, number, file_name)

        if item.get("device"):
            saved += capture_device_flow(page,
                                         number, file_name, item["device"])
    return saved


def mark_section(page: Page, heading: str, short_name: str):
    """Find the lc-Container--section holding this heading, mark it, return a locator."""
    marker = f"section-{short_name}"
    found = page.evaluate(
        """([headingText, marker]) => {
            const h = [...document.querySelectorAll('.lc-Heading, h1, h2, h3')]
                .find(e => e.textContent.trim().toLowerCase() === headingText.toLowerCase());
            if (!h) return false;
            const section = h.closest('.lc-Container--section') || h.parentElement;
            section.setAttribute('data-ss-whole-section', marker);
            return true;
        }""",
        [heading, marker],
    )
    if not found:
        log(f"  Section '{heading}' not found - skipping")
        return None
    return page.locator(f"[data-ss-whole-section='{marker}']")


def _card_count(page: Page, short_name: str) -> int:
    return page.locator(
        f"[data-ss-whole-section='section-{short_name}'] [data-testid='GalleryCard']"
    ).count()


def _results_text(page: Page, short_name: str) -> str:
    t = page.locator(
        f"[data-ss-whole-section='section-{short_name}'] [class*='progressText']"
    ).first
    return t.inner_text().strip() if t.count() else ""


def load_all_cards(page: Page, heading: str, short_name: str) -> None:
    """Click 'Load more' in the section until it disappears (all phones shown)."""
    for _ in range(40):  # safety limit
        # re-mark in case the page re-rendered
        section = mark_section(page, heading, short_name)
        if section is None:
            return
        btn = section.locator("[data-testid='next_page']").first
        if btn.count() == 0 or not btn.is_visible():
            break

        before = _card_count(page, short_name)
        dismiss_popups(page)
        btn.scroll_into_view_if_needed(timeout=3000)
        btn.click(timeout=5000)
        try:
            page.wait_for_function(
                """([m, n]) => document.querySelectorAll(
                       `[data-ss-whole-section='${m}'] [data-testid='GalleryCard']`).length > n""",
                arg=[f"section-{short_name}", before],
                timeout=15000,
            )
        except PWTimeout:
            mark_section(page, heading, short_name)
            if _card_count(page, short_name) <= before:
                log("  'Load more' didn't add any phones - stopping")
                break
        page.wait_for_timeout(1000)

    scroll_through_page(page)  # load images of the newly added cards
    dismiss_popups(page)
    log(
        f"  All phones loaded: {_card_count(page, short_name)} cards ({_results_text(page, short_name)})")


def apply_brand_filter(page: Page, heading: str, short_name: str,
                       brand: str, on: bool = True) -> bool:
    """Tick (or untick) a Brands filter checkbox inside the section."""
    section = mark_section(page, heading, short_name)
    if section is None:
        return False
    expand_brand_list(page, section)   # hidden brands become clickable
    box = section.locator(
        f"input[type='checkbox'][name='Brands'][value='{brand}']").first
    if box.count() == 0:
        log(f"  Brand filter '{brand}' not found - skipping")
        return False
    if box.is_checked() == on:
        return True

    before = _results_text(page, short_name)
    label = section.locator(f"label[for='{box.get_attribute('id')}']").first
    page.evaluate("window.scrollTo(0, 0)")
    dismiss_popups(page)
    (label if label.count() else box).click(timeout=5000)
    try:  # wait for the "Showing x of y results" text to change
        page.wait_for_function(
            """([m, before]) => {
                const t = document.querySelector(`[data-ss-whole-section='${m}'] [class*='progressText']`);
                return !t || t.textContent.trim() !== before;
            }""",
            arg=[f"section-{short_name}", before],
            timeout=15000,
        )
    except PWTimeout:
        pass
    page.wait_for_timeout(2000)
    mark_section(page, heading, short_name)
    log(
        f"  Brand filter '{brand}' {'on' if on else 'off'} ({_results_text(page, short_name)})")
    return True


def expand_brand_list(page: Page, section=None) -> int:
    """Click the "Show more" link under the Brands filter so EVERY brand is
    listed (hidden ones like HONOR included). Only "Show more" links that belong
    to the Brands list are clicked. Returns how many were clicked."""
    root = section if section is not None else page
    links = root.locator("a:has-text('Show more'), button:has-text('Show more')")
    clicked = 0
    for i in range(links.count()):
        link = links.nth(i)
        try:
            if not link.is_visible():
                continue
            is_brands = link.evaluate(
                """el => {
                    let p = el;
                    for (let k = 0; k < 5 && p; k++, p = p.parentElement) {
                        if (p.querySelector && p.querySelector("input[name='Brands']")) return true;
                    }
                    return false;
                }""")
            if not is_brands:
                continue
            link.scroll_into_view_if_needed(timeout=3000)
            link.click(timeout=4000)
            page.wait_for_timeout(800)
            clicked += 1
        except Exception:
            pass
    if not clicked and section is not None:
        return expand_brand_list(page, None)   # filters may sit outside the section
    if clicked:
        log("  Brands: 'Show more' clicked - all brands listed")
    return clicked


def capture_section_by_heading(page: Page, number: int, name: str,
                               heading: str, short_name: str) -> list:
    """One screenshot of the whole section that holds this heading (FAQs opened)."""
    section = mark_section(page, heading, short_name)
    if section is None:
        return []
    expand_brand_list(page, section)   # every brand showing in the filter list
    expand_all_faqs(page)   # FAQs + "The legal bit" open
    dismiss_popups(page)
    out = build_output_path(number, f"{name}_{short_name}")
    screenshot_sections(page, [section], out, "section")
    log(f"  Section '{heading}' -> {out}")
    return [out]


def full_page_shot(page: Page, number: int, file_name: str) -> Path:
    """Full-page screenshot of the page as it is now (popups closed, FAQs open)."""
    scroll_through_page(page)
    dismiss_popups(page)
    expand_all_faqs(page)
    dismiss_popups(page)
    page.evaluate("window.scrollTo(0, 0)")
    vp = page.viewport_size or VIEWPORT
    page.mouse.move(vp["width"] // 2, vp["height"] - 5)
    page.wait_for_timeout(500)
    if open_legal_bits(page):            # 'The legal bit' open in the full page
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(500)
    out = build_output_path(number, file_name)
    safe_screenshot(page, out)
    stamp_url(out, page.url)
    log(f"  Saved -> {out}")
    return out


def device_shot(page: Page, number: int, file_name: str,
                until: str = "[data-testid='contract-length-section']") -> Path:
    """Screenshot from the top of the page down to the end of the contract
    length (months) section. FAQs are left closed."""
    scroll_through_page(page)   # load images above the fold-line
    dismiss_popups(page)
    out = build_output_path(number, file_name)
    section = page.locator(until).first
    if section.count():
        screenshot_sections(page, [section], out,
                            "page_top_to_section")  # also adds URL bar
    else:  # fallback: whole page
        page.evaluate("window.scrollTo(0, 0)")
        safe_screenshot(page, out)
        stamp_url(out, page.url)
    log(f"  Saved -> {out}")
    return out


def option_value(page: Page, container: str, wanted: str) -> str:
    """The input value of the option asked for, by the name on screen ("Mist Blue") or
    EE's own value ("Blue"). `wanted` itself if no option has that name."""
    inputs = page.locator(f"{container} input")
    try:
        inputs.first.wait_for(state="attached", timeout=10000)
    except PWTimeout:
        return wanted

    def plain(text: str) -> str:
        return "".join(text.split()).lower()

    options = inputs.evaluate_all(
        """els => els.map(e => {
            const l = document.querySelector(`label[for='${e.id}']`);
            return [e.value, l ? l.innerText.trim().split('\\n')[0] : ''];
        })""")
    return next((value for value, label in options
                 if plain(wanted) in (plain(value), plain(label))), wanted)


def select_panel(page: Page, container: str, value: str, what: str) -> bool:
    """Click an option panel (colour / storage / contract / data) by its input value,
    and make sure it really got selected (clicks again if the first click was lost)."""
    box = page.locator(f"{container} input[value='{value}' i]").first  # i: "black" finds "Black"
    try:
        box.wait_for(state="attached", timeout=10000)
    except PWTimeout:
        log(f"  {what} '{value}' not found - skipping")
        return False

    def selected() -> bool:
        try:
            return box.is_checked() or box.evaluate(
                "el => !!el.closest('.lc-SelectPanel--checked')")
        except Exception:
            return False

    if is_inert(box) and not (what == "Data" and
                              "devicepaymentsection=completed" in page.url.lower()):
        log(
            f"  {what} '{value}' is locked on this step (not clickable yet) - skipping")
        return False

    for attempt in range(3):
        if selected():
            break
        label = page.locator(f"label[for='{box.get_attribute('id')}']").first
        target = label if label.count() else box
        target.scroll_into_view_if_needed(timeout=5000)
        dismiss_popups(page)
        target.click(timeout=5000)
        for _ in range(30):          # wait up to ~3s for the page to register it
            if selected():
                break
            page.wait_for_timeout(100)
    page.wait_for_timeout(1500)      # prices / options update
    ok = selected()
    log(
        f"  {what}: {value} {'(selected)' if ok else '(could not confirm selection)'}")
    return True


# Unlimited / 150GB / 125GB ...
DATA_INPUTS = "#choose_data input[type='radio']"
# NOT 'continue-button'
INLINE_CONTINUE = "button[data-testid='inline-continue-button']:visible"


def continue_to_plans(page: Page) -> bool:
    """Click 'Continue to choose your plan' and wait (up to ~30s) for the
    'Choose data' section. Only ever clicks THAT button - no other Continue."""
    data_opts = page.locator(DATA_INPUTS)

    def data_ready() -> bool:
        # the section is in the page from the start but locked (inert) until
        # Continue. Unlocked = options clickable, OR the address says the device
        # step is done (…devicePaymentSection=completed…), OR plans are showing.
        if data_opts.count() > 0 and not is_inert(data_opts.first):
            return True
        if "devicepaymentsection=completed" in page.url.lower():
            return True
        plans = page.locator("#plan [data-testid='plan-select-group']").first
        return plans.count() > 0 and plans.is_visible() and not is_inert(plans)

    if data_ready():
        log("  'Choose data' already open")
        return True
    btn = page.get_by_role("button", name="Continue to choose your plan").first
    try:  # it appears once colour, storage and month are all selected
        btn.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        btn = page.locator(
            "button[data-testid='addonSelectBtn']:visible").first
    if btn.count() == 0:
        log("  'Continue to choose your plan' not found")
        return False

    for attempt in range(2):
        try:
            btn.scroll_into_view_if_needed(timeout=5000)
            dismiss_popups(page)
            btn.click(timeout=10000)
            log("  Clicked 'Continue to choose your plan'")
        except Exception as e:
            log(
                f"  Couldn't click 'Continue to choose your plan' ({str(e).splitlines()[0][:60]})")

        # wait up to ~30s, nudging the page down so the next step can render
        for _ in range(30):
            if data_ready():
                # the data options can take a moment to be drawn after the address
                # changes -> wait for them, then bring them into view
                try:
                    page.locator(DATA_INPUTS).first.wait_for(
                        state="attached", timeout=20000)
                except PWTimeout:
                    log("  (data options not drawn yet - carrying on)")
                try:
                    page.locator("#choose_data, #plan").first.scroll_into_view_if_needed(
                        timeout=5000)
                except Exception:
                    pass
                page.wait_for_timeout(1500)
                log("  Reached 'Choose data'")
                return True
            page.evaluate("window.scrollBy(0, 300)")
            page.wait_for_timeout(1000)

        # still nothing: try the same button once more only if it's still there
        if not (btn.count() and btn.is_visible()):
            break
        log(
            "  'Choose data' didn't appear - clicking 'Continue to choose your plan' again")
    log("  'Choose data' never appeared")
    return False


def set_upfront(page: Page, target: int) -> int:
    """Click the upfront 'Increase' button until the amount reaches the target."""
    spin = page.locator("[role='spinbutton'][aria-label*='Upfront']").first
    if spin.count() == 0:
        log("  Upfront selector not found")
        return -1
    stepper = page.locator(
        ".lc-QuantitySelector-stepper").filter(has=spin).first
    inc = stepper.locator("button[aria-label='Increase']")
    dec = stepper.locator("button[aria-label='Decrease']")

    def value() -> int:
        return int(float(spin.get_attribute("aria-valuenow") or 0))

    spin.scroll_into_view_if_needed(timeout=3000)
    for _ in range(500):  # safety limit
        v = value()
        if v == target:
            break
        btn = inc if v < target else dec
        if btn.is_disabled():
            break
        btn.click(timeout=3000)
        page.wait_for_timeout(120)
        if (v < target and value() > target) or (v > target and value() < target):
            break  # step size jumped past the target
    page.wait_for_timeout(2000)  # monthly prices update
    v = value()
    log(f"  Upfront set to £{v}" +
          ("" if v == target else f" (wanted £{target})"))
    return v


def capture_deals_popups(page: Page, number: int, file_name: str) -> list:
    """Open each 'Deals & offers' item, screenshot its popup, close it."""
    tiles = page.locator(
        "[data-testid='gwp-deals-and-offers'] [data-testid='deal-wrapper'] [role='listitem']"
    )
    total = tiles.count()
    if total == 0:
        log("  No 'Deals & offers' found")
        return []
    log(f"  Deals & offers: {total} item(s)")

    saved = []
    dismiss_popups(page)
    pause_dialog_handler(page)  # otherwise our own popup gets auto-closed
    try:
        for i in range(total):
            tile = tiles.nth(i)
            label = tile.inner_text().strip().splitlines()[0]
            tile.scroll_into_view_if_needed(timeout=3000)
            tile.click(timeout=5000)

            dialog = page.locator(
                "[role='dialog']:visible, [aria-modal='true']:visible").last
            try:
                dialog.wait_for(state="visible", timeout=6000)
            except PWTimeout:
                log(f"  Deal '{label}': popup didn't open - skipping")
                continue
            page.wait_for_timeout(1000)  # open animation + images

            if already_captured("deal", dialog.inner_text()):
                log(
                    f"  Deal '{label}' - same popup already captured, skipping")
            else:
                out = build_output_path(
                    number, f"{file_name}_deal_{i + 1:02d}_{slugify(label)[:40]}")
                # popup over the page
                page.screenshot(path=str(out), animations="disabled")
                stamp_url(out, page.url)
                log(f"  Deal '{label}' -> {out}")
                saved.append(out)

            # close it (and make sure nothing is left open)
            close_open_dialogs(page)
    finally:
        resume_dialog_handler(page)
    return saved


OPEN_DIALOG = "[role='dialog']:visible, [aria-modal='true']:visible"


def close_open_dialogs(page: Page, attempts: int = 4) -> None:
    """Make sure no popup is left open (an open popup makes the page 'inert')."""
    for _ in range(attempts):
        dialog = page.locator(OPEN_DIALOG).last
        if dialog.count() == 0:
            return
        closed = False
        for sel in ("button[aria-label*='close' i]", "button[data-testid*='close' i]",
                    "button:has-text('Close')", "button:has-text('Done')",
                    "button:has-text('Got it')", "button:has-text('No thanks')"):
            btn = dialog.locator(sel).first
            try:
                if btn.count() and btn.is_visible():
                    btn.click(timeout=3000)
                    closed = True
                    break
            except Exception:
                pass
        if not closed:
            page.keyboard.press("Escape")
        try:
            dialog.wait_for(state="hidden", timeout=3000)
        except PWTimeout:
            pass
        page.wait_for_timeout(500)
    if page.locator(OPEN_DIALOG).count():
        log("  (a popup is still open - continuing anyway)")


def is_inert(locator) -> bool:
    """True if the element sits in a part of the page that can't be clicked yet."""
    try:
        return locator.evaluate("el => !!el.closest('[inert]')")
    except Exception:
        return False


def capture_merch_banners(page: Page, number: int, name: str) -> list:
    """Click every yellow 'merch' banner button on the page (e.g. 'Save on plans
    with EE Broadband'), screenshot the offer popup, close it. Popups already
    captured earlier in the run are skipped. Banners in a step that isn't active
    yet (inert) are skipped - they get picked up later."""
    saved = []
    close_open_dialogs(page)  # a leftover popup would block every click
    banners = page.locator("button[data-testid='merch-banner']")
    total = banners.count()
    if total == 0:
        return saved

    dismiss_popups(page)
    pause_dialog_handler(page)  # don't auto-close the popup we open
    try:
        for i in range(total):
            btn = banners.nth(i)
            try:
                if not btn.is_visible():
                    continue
                label = btn.inner_text().strip().splitlines()[0]
                if is_inert(btn):
                    log(
                        f"  Banner '{label}' - not clickable yet on this step, skipping")
                    continue
                btn.scroll_into_view_if_needed(timeout=3000)
                btn.click(timeout=5000)
            except Exception as e:
                log(
                    f"  Banner {i + 1}: couldn't click ({str(e).splitlines()[0][:80]}) - skipping")
                continue

            dialog = page.locator(OPEN_DIALOG).last
            try:
                dialog.wait_for(state="visible", timeout=6000)
            except PWTimeout:
                log(f"  Banner '{label}': no popup opened")
                continue
            page.wait_for_timeout(1000)  # open animation + images

            if already_captured("merch", dialog.inner_text()):
                log(f"  Banner '{label}' - popup already captured, skipping")
            else:
                out = build_output_path(
                    number, f"{name}_offer_{slugify(label)[:40]}")
                # popup over the page
                page.screenshot(path=str(out), animations="disabled")
                stamp_url(out, page.url)
                log(f"  Banner '{label}' -> {out}")
                saved.append(out)

            close_open_dialogs(page)
    finally:
        resume_dialog_handler(page)
    return saved


def sort_plans(page: Page, sort_value: str = "priceAsc") -> bool:
    """Open the plan 'Sort' chip, pick the option, click 'Show plans'."""
    chip = page.locator("#plan button[aria-label='Sort']").first
    if chip.count() == 0:
        log("  Plan 'Sort' button not found")
        return False
    dismiss_popups(page)
    # the sort panel is a dialog - don't auto-close it
    pause_dialog_handler(page)
    try:
        chip.scroll_into_view_if_needed(timeout=3000)
        chip.click(timeout=5000)
        option = page.locator(
            f"input[name='plan-sorting-type'][value='{sort_value}']").first
        option.wait_for(state="attached", timeout=6000)
        label = page.locator(
            f"label[for='{option.get_attribute('id')}']").first
        (label if label.count() else option).click(timeout=5000)
        page.wait_for_timeout(300)
        apply_btn = page.locator("[data-testid='apply-sort-button']").first
        apply_btn.click(timeout=5000)
        try:
            apply_btn.wait_for(state="hidden", timeout=6000)
        except PWTimeout:
            page.keyboard.press("Escape")
        page.wait_for_timeout(1500)  # plans re-order
        return True
    except Exception as e:
        log(f"  Sorting plans failed: {str(e).splitlines()[0][:100]}")
        page.keyboard.press("Escape")
        return False
    finally:
        resume_dialog_handler(page)


def capture_plans(page: Page, number: int, name: str, cfg: dict) -> list:
    """Continue to plans, then for each data amount (Unlimited included):
    select it, capture the promo banners, sort plans low to high, screenshot."""
    saved = []
    # 'Continue to choose your plan' only shows once colour, storage AND month are chosen
    select_panel(page, "#choose_colour", cfg["colour"], "Colour")
    select_panel(page, "#choose_storage", cfg["storage"], "Storage")
    months = cfg["contract_months"]
    select_panel(page, "[data-testid='contract-length-section']",
                 months[-1] if isinstance(months, list) else months, "Contract")

    if not continue_to_plans(page):
        log("  'Choose data' didn't appear - skipping plans")
        return saved

    exclude = {x.lower() for x in cfg.get("data_exclude", [])}
    values = page.locator(DATA_INPUTS).evaluate_all(
        "els => els.map(e => e.value)")
    values = [v for i, v in enumerate(values) if v and v not in values[:i]]
    values = [v for v in values if v.lower() not in exclude]
    log(f"  Data options to capture: {values}")

    for value in values:
        if not select_panel(page, "#choose_data", value, "Data"):
            continue
        try:
            page.locator("#plan [data-testid='plan-select-group']").first.wait_for(
                state="visible", timeout=10000)
        except PWTimeout:
            log(f"  Plans for {value} didn't appear")
        # promo banners (e.g. "There's an EE One for everyone") FIRST, so their
        # screenshots come before the airtime one (already-captured ones skipped)
        saved += safe_step("offer banners",
                           capture_merch_banners, page, number, name)
        sorted_ok = sort_plans(page, cfg.get("plan_sort", "priceAsc"))
        suffix = "_low_to_high" if sorted_ok and cfg.get("plan_sort", "priceAsc") == "priceAsc" else (
            "_high_to_low" if sorted_ok else "")
        saved.append(device_shot(
            page, number, f"{name}_plans_{slugify(value)}{suffix}", until="#plan"))
    return saved


# "The legal bit" accordion: on ANY page where it's present, open it and
# screenshot it (once per distinct text in the whole run), then close it again.
LEGAL_TITLE = "the legal bit"


_LEGAL_FIND_JS = """title => {
    document.querySelectorAll('[data-ss-legal]').forEach(e => e.removeAttribute('data-ss-legal'));
    let n = 0;
    // any clickable header whose text is "The legal bit" - FAQ style or a
    // plain accordion (lc-AccordionEE / accordion-item / accordion__panel-header)
    const cands = document.querySelectorAll(
        "button, [role='button'], [aria-expanded], [data-toggle], .accordion__panel-header, summary");
    for (const el of cands) {
        if (el.closest('header, nav, footer') || el.hasAttribute('data-ss-legal')) continue;
        if ((el.innerText || el.textContent || '').trim().toLowerCase() !== title) continue;
        if (el.parentElement && el.parentElement.closest('[data-ss-legal]')) continue;
        const r = el.getBoundingClientRect();
        if (r.width === 0 && r.height === 0) continue;     // not shown on this page
        el.setAttribute('data-ss-legal', String(n++));
    }
    return n;
}"""


def _legal_is_open(btn) -> bool:
    try:
        return btn.evaluate(
            """b => {
                // the header says it itself (true / false) -> trust that
                if (b.hasAttribute('aria-expanded')) return b.getAttribute('aria-expanded') === 'true';
                if (b.tagName === 'SUMMARY') return !!b.parentElement.open;
                if (b.classList.contains('collapsed')) return false;
                const id = b.getAttribute('aria-controls') || (b.getAttribute('data-target') || '').replace('#', '');
                const p = id ? document.getElementById(id) : null;
                if (!p) return false;
                // the text can be in the page while its box is squashed to 0px
                // (e.g. lc-AccordionEE-panelContainer height:0) -> check the box too
                const h = Math.min(p.getBoundingClientRect().height,
                                   p.parentElement ? p.parentElement.getBoundingClientRect().height : 1e9);
                return h > 10;
            }""")
    except Exception:
        return False


def open_legal_bits(page: Page) -> int:
    """Open every 'The legal bit' on the page (so the full-page screenshot shows
    it open). Returns how many were found."""
    try:
        found = page.evaluate(_LEGAL_FIND_JS, LEGAL_TITLE)
    except Exception:
        return 0
    for i in range(found):
        btn = page.locator(f"[data-ss-legal='{i}']").first
        try:
            if _legal_is_open(btn):
                continue
            scroll_into_view_below_header(btn)
            try:
                btn.click(timeout=4000)
            except Exception:
                btn.evaluate("b => b.click()")
            for _ in range(20):  # up to ~2s for it to open
                if _legal_is_open(btn):
                    break
                page.wait_for_timeout(100)
            if not _legal_is_open(btn):      # the click didn't take -> try once more via JS
                btn.evaluate("b => b.click()")
                page.wait_for_timeout(1000)
            page.wait_for_timeout(1200)  # open animation (panel grows from 0px)
            log(f"  'The legal bit' {'opened' if _legal_is_open(btn) else 'could NOT be opened'}")
        except Exception as e:
            log(f"  (couldn't open 'The legal bit': {str(e).splitlines()[0][:60]})")
    if found:
        page.evaluate("window.scrollTo(0, 0)")
        log(f"  'The legal bit' found on this page: {found}")
    return found


def capture_legal_bit(page: Page, number: int, file_name: str) -> list:
    saved = []
    try:
        found = page.evaluate(_LEGAL_FIND_JS, LEGAL_TITLE)
    except Exception:
        return saved
    if not found:
        log("  (no 'The legal bit' on this page)")
    for i in range(found):
        btn = page.locator(f"[data-ss-legal='{i}']").first
        try:
            # the text inside (also there while closed) -> skip if already captured
            info = btn.evaluate(
                """b => {
                    const id = b.getAttribute('aria-controls') || (b.getAttribute('data-target') || '').replace('#', '');
                    let panel = id ? document.getElementById(id) : null;
                    const item = b.closest('.accordion-item, li, [class*="AccordionEE" i]:not(button):not(h2):not(h3)')
                                 || b.closest('section') || b.parentElement.parentElement;
                    if (!panel) panel = item.querySelector('article, .accordion__panel, [class*="panel" i]');
                    item.setAttribute('data-ss-legal-item', '1');
                    if (panel) panel.setAttribute('data-ss-legal-item', '1');
                    return panel ? panel.textContent : item.textContent;
                }"""
            )
            # once per PAGE (the same legal text on another page is shot again)
            page_key = urlparse(page.url)._replace(query="", fragment="").geturl()
            if already_captured("legal", page_key + " || " + info):
                log("  'The legal bit' - already captured on this page, skipping")
                continue
            areas = page.locator("[data-ss-legal-item='1']").all()
            # NO clicking here: open_legal_bits() already opened it for the
            # full-page shot - this is just a close-up of that same open section
            if not _legal_is_open(btn):
                log("  'The legal bit' isn't open - no close-up (see the full-page shot)")
                continue
            _wait_until_still(page, areas)
            page.mouse.move(5, 5)
            out = build_output_path(number, f"{file_name}_legal_bit")
            screenshot_sections(page, areas, out, "section")
            log(f"  'The legal bit' -> {out}")
            saved.append(out)
            # left OPEN on purpose: later full-page shots of this page show it open too
        except Exception as e:
            log(f"  'The legal bit' failed: {str(e).splitlines()[0][:80]}")
        finally:
            page.evaluate("() => document.querySelectorAll('[data-ss-legal-item]')"
                          ".forEach(e => e.removeAttribute('data-ss-legal-item'))")
    return saved


def plain_full_page(page: Page, number: int, file_name: str) -> Path:
    """Full-page screenshot as the page is now (no FAQ opening, no DOM clean-up)."""
    scroll_through_page(page)
    page.evaluate("window.scrollTo(0, 0)")
    vp = page.viewport_size or VIEWPORT
    page.mouse.move(vp["width"] // 2, vp["height"] - 5)
    page.wait_for_timeout(600)
    if open_legal_bits(page):            # 'The legal bit' open in the full page
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(500)
    out = build_output_path(number, file_name)
    safe_screenshot(page, out)
    stamp_url(out, page.url)
    log(f"  Saved -> {out}")
    return out


def click_option(page: Page, input_selector: str, what: str, timeout: int = 15000) -> bool:
    """Click the label of a radio/checkbox option (the visible part of it)."""
    box = page.locator(input_selector).first
    try:
        box.wait_for(state="attached", timeout=timeout)
    except PWTimeout:
        log(f"  {what}: not found - skipping")
        return False
    label = page.locator(f"label[for='{box.get_attribute('id')}']").first
    target = label if label.count() else box
    target.scroll_into_view_if_needed(timeout=5000)
    target.click(timeout=5000)
    page.wait_for_timeout(1500)
    log(f"  {what}: clicked")
    return True


def capture_popup_if_any(page: Page, number: int, name: str, tag: str,
                         prefer: tuple = (), wait_ms: int = 3000) -> list:
    """If a popup opened: screenshot it (once per run), then answer it with the
    preferred button (selector or button text), else close it."""
    dialog = page.locator(
        "[role='dialog']:visible, [aria-modal='true']:visible").last
    try:
        dialog.wait_for(state="visible", timeout=wait_ms)
    except PWTimeout:
        return []
    page.wait_for_timeout(800)  # open animation + images

    saved = []
    if already_captured("popup", dialog.inner_text()):
        log(f"  Popup after '{tag}' - already captured, skipping")
    else:
        out = build_output_path(number, f"{name}_popup_{slugify(tag)[:40]}")
        page.screenshot(path=str(out), animations="disabled")
        stamp_url(out, page.url)
        log(f"  Popup after '{tag}' -> {out}")
        saved.append(out)

    clicked = False
    for p in prefer:
        btn = (dialog.locator(p).first if p.startswith(("[", "button"))
               else dialog.get_by_role("button", name=p).first)
        if btn.count() and btn.is_visible():
            btn.click(timeout=5000)
            log(f"  Popup answered: {p}")
            clicked = True
            break
    if not clicked:
        try:
            msg = re.sub(r"\s+", " ", dialog.inner_text()).strip()[:200]
            log(f"  Popup says: {msg}")
        except Exception:
            pass
        close = dialog.locator(
            "button[aria-label*='close' i], button:has-text('Close')").first
        if close.count() and close.is_visible():
            close.click(timeout=3000)
        else:
            page.keyboard.press("Escape")
    try:
        dialog.wait_for(state="hidden", timeout=6000)
    except PWTimeout:
        page.keyboard.press("Escape")
    page.wait_for_timeout(1000)
    return saved


NAV_WRAPPER = ".navigation-wrapper:has(ul.m17-nav-tabs)"


def _nav_section_shot(page: Page, number: int, file_name: str) -> list:
    """Screenshot of just the navigation-wrapper section (tabs + open tab content)."""
    wrapper = page.locator(NAV_WRAPPER).first
    if not wrapper.count():
        return []
    scroll_through_page(page)  # lazy images inside the tab
    out = build_output_path(number, file_name)
    screenshot_sections(page, [wrapper], out, crop="section")
    log(f"  Saved -> {out}")
    return [out]


def _capture_device_care_popup(page: Page, number: int, name: str) -> list:
    """Why EE? tab: 'See Device Care Extras' opens a modal - screenshot it, then close."""
    btn = page.locator(f"{NAV_WRAPPER} #WhyEE a.js-modal:visible").first
    if not btn.count():
        return []
    label = btn.inner_text().strip() or "modal"
    saved = []
    pause_dialog_handler(page)
    try:
        btn.scroll_into_view_if_needed(timeout=5000)
        btn.click(timeout=5000)
        page.wait_for_timeout(1500)
        modal = page.locator("[role='dialog']:visible, [aria-modal='true']:visible, "
                             ".sg-modal:visible, .modal.show:visible").last
        text = modal.inner_text() if modal.count() else label
        if already_captured("popup", text):
            log(f"  '{label}' popup already captured, skipping")
        else:
            out = build_output_path(
                number, f"{name}_why_ee_{slugify(label)}_popup")
            page.screenshot(path=str(out), animations="disabled")
            stamp_url(out, page.url)
            log(f"  '{label}' popup -> {out}")
            saved.append(out)
        close = page.locator("button:visible:has-text('Close'), "
                             "button[aria-label*='close' i]:visible").last
        if close.count():
            close.click(timeout=3000)
        else:
            page.keyboard.press("Escape")
        page.wait_for_timeout(1000)
        close_open_dialogs(page)
    except Exception as e:
        log(f"  Device Care popup failed: {e}")
        page.keyboard.press("Escape")
    finally:
        resume_dialog_handler(page)
    return saved


def _capture_tab_accordions(page: Page, number: int, name: str, pane: str) -> list:
    """Open each accordion (e.g. 'iPhone 17 Short T&Cs') in the open tab and
    LEAVE it open, so the tab's full-page screenshot shows it - no separate
    screenshot of it."""
    headers = page.locator(
        f"{NAV_WRAPPER} {pane} button.accordion-item__header:visible")
    for i in range(headers.count()):
        h = headers.nth(i)
        title = h.inner_text().strip()
        try:
            if h.get_attribute("aria-expanded") != "true":
                h.scroll_into_view_if_needed(timeout=5000)
                h.click(timeout=5000)
                page.wait_for_timeout(1200)  # open animation
            log(f"  Accordion '{title}' opened (shown in the full-page shot)")
        except Exception as e:
            log(f"  Accordion '{title}' failed: {e}")
    return []


def capture_product_tabs(page: Page, number: int, name: str) -> list:
    """Navigation wrapper tabs (ul.m17-nav-tabs: Why EE? / Features ...), one by one
    (the already-open one too). For each tab:
      - its popups (Device Care Extras) and accordions (Short T&Cs)
      - ONE full-page screenshot (it includes the tab area - no separate close-up)"""
    saved = []
    tabs = page.locator("ul.m17-nav-tabs a.m17-nav-link[role='tab']")
    try:
        tabs.first.wait_for(state="attached", timeout=10000)
    except PWTimeout:
        log("  No navigation tabs found")
        return saved
    for i in range(tabs.count()):
        tab = tabs.nth(i)
        try:
            label = tab.inner_text().strip() or f"tab {i + 1}"
            slug = slugify(label)
            pane = tab.get_attribute("href") or ""
            already_open = (tab.get_attribute("aria-selected") == "true"
                            or "active" in (tab.get_attribute("class") or "").split())
            if already_open:
                # e.g. "Why EE?" is open by default - no need to click it
                log(f"  Tab '{label}' is already open - waiting for its images")
            else:
                tab.scroll_into_view_if_needed(timeout=5000)
                dismiss_popups(page)
                tab.click(timeout=5000)
                page.wait_for_timeout(3000)
                log(f"  Tab '{label}' opened - waiting for its images")
            wait_for_all_images(page)
            # (no separate close-up of the tab area: the full-page shot below
            #  already contains it)
            if pane == "#WhyEE":
                saved += _capture_device_care_popup(page, number, name)
            if pane.startswith("#"):
                saved += _capture_tab_accordions(page, number, name, pane)
            wait_for_all_images(page)
            saved.append(plain_full_page(
                page, number, f"{name}_tab_{slug}_full_page"))
        except Exception as e:
            bridge.error(f"product tab {i + 1}", e)
    return saved


def choose_plan(page: Page, index: int = 0) -> bool:
    """Select a plan card in 'Choose plan' (first = cheapest when sorted low to high).
    Clicks near the card's top-left so the (i) 'Learn more' button isn't hit,
    then checks the card is really selected."""
    plans = page.locator(
        "[data-testid='plan-select-group'] input[name='plan-select-group']")
    try:
        plans.first.wait_for(state="attached", timeout=15000)
    except PWTimeout:
        log("  No plans found")
        return False
    box = plans.nth(index)
    label = page.locator(f"label[for='{box.get_attribute('id')}']").first
    name = label.locator("[data-testid='plan-name']").first
    plan_name = name.inner_text().strip(
    ) if name.count() else f"plan {index + 1}"

    def selected() -> bool:
        try:
            return box.is_checked() or box.evaluate("el => !!el.closest('.lc-SelectPanel--checked')")
        except Exception:
            return False

    for attempt in range(3):
        if selected() and attempt > 0:
            break
        label.scroll_into_view_if_needed(timeout=5000)
        dismiss_popups(page)
        label.click(position={"x": 25, "y": 25}, timeout=5000)
        for _ in range(30):
            if selected():
                break
            page.wait_for_timeout(100)
        if selected():
            break
    page.wait_for_timeout(1500)
    log(
        f"  Plan: {plan_name} {'(selected)' if selected() else '(could not confirm selection)'}")
    return True


def click_inline_continue(page: Page) -> bool:
    """Click the inline 'Continue' (data-testid='inline-continue-button'), never the
    summary-bar one. Waits for it to appear first."""
    btn = page.locator(INLINE_CONTINUE).first
    try:
        btn.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        log("  Inline 'Continue' didn't appear")
        return False
    btn.scroll_into_view_if_needed(timeout=5000)
    dismiss_popups(page)
    btn.click(timeout=5000)
    log("  Continue: clicked")
    page.wait_for_load_state("domcontentloaded", timeout=60000)
    page.wait_for_timeout(2500)
    return True


def capture_checkout(page: Page, number: int, name: str) -> list:
    """Pick a plan, full page of each nav tab (Why EE? / Features), Continue, decline insurance / Scam Guard / add-ons /
    spend cap (screenshotting any popups on the way), then a full-page screenshot."""
    saved = []
    extras = True
    dismiss_popups(page)

    pause_dialog_handler(page)  # we want to SEE the popups in this part
    try:
        # 1) pick a plan in 'Choose plan' (first = cheapest, sorted low to high)
        choose_plan(page, 0)
        saved += capture_popup_if_any(page, number, name, "plan")

        # 2) BEFORE Continue: full page of each navigation tab (Why EE?, then Features)
        resume_dialog_handler(page)
        saved += capture_product_tabs(page, number, name)
        pause_dialog_handler(page)

        # 3) now the inline Continue -> insurance and the rest
        continued = click_inline_continue(page)
        if continued:
            saved += capture_popup_if_any(page, number, name, "continue")
        extras = continued or page.locator(
            "#insurance, #scam_guard, #entertainment, #spend_control").count() > 0
        if not extras:
            # this journey shows "Your package / Add to basket" right after the plan.
            # That button can lead to the extras page (/benefits: insurance, Scam
            # Guard ...) or open the basket straight away - click it and see.
            pkg = page.locator(
                "button[data-testid='continue-button']:visible:has-text('Add to basket')").first
            if pkg.count():
                # (no extra full page here: the last tab's full-page shot just
                #  taken already shows the chosen plan and "Your package")
                start_url = page.url
                pkg.scroll_into_view_if_needed(timeout=5000)
                dismiss_popups(page)
                pkg.click(timeout=5000)
                log("  'Your package' Add to basket: clicked")
                drawer = page.locator(BASKET_DRAWER).last
                for _ in range(40):  # up to ~20s
                    if page.url != start_url or (drawer.count() and drawer.is_visible()):
                        break
                    saved += _handle_accessory_popup(page, number, name)
                    page.wait_for_timeout(500)
                if drawer.count() and drawer.is_visible():
                    # the basket opened straight away -> screenshot it and finish
                    log("  Basket opened straight away")
                    saved += safe_step("basket", capture_basket,
                                       page, number, name)
                    return saved
                page.wait_for_load_state("domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
                log(f"  Now on: {page.url}")
                saved += capture_popup_if_any(page,
                                              number, name, "package_add_to_basket")
            extras = page.locator(
                "#insurance, #scam_guard, #entertainment, #spend_control").count() > 0
            if not extras:
                log(
                    "  No extras steps (insurance / Scam Guard / add-ons / spend cap) on this journey")
    finally:
        resume_dialog_handler(page)
    if extras:
        saved += _checkout_extras(page, number, name)

    # whole page at the end
    saved.append(plain_full_page(page, number, f"{name}_checkout_full_page"))

    # Add to basket -> accessory popup (No thanks) -> basket, fully expanded
    saved += safe_step("basket", capture_basket, page, number, name)
    return saved


def _checkout_extras(page: Page, number: int, name: str) -> list:
    """Insurance -> Scam Guard -> add-ons -> spend cap (popups screenshotted)."""
    saved = []
    pause_dialog_handler(page)
    try:
        # insurance -> No insurance -> "I understand"
        if click_option(page, "#insurance input[name='no-insurance-select-panel']", "No insurance", 30000):
            saved += capture_popup_if_any(page, number, name, "no_insurance",
                                          prefer=("I understand",), wait_ms=5000)

        # Scam Guard -> No thanks -> "Continue without Scam Guard"
        if click_option(page, "#scam_guard [data-testid='no-thanks-ctn'] input", "Scam Guard: No thanks"):
            saved += capture_popup_if_any(page, number, name, "no_scam_guard",
                                          prefer=("[data-testid='bottom-cta']",
                                                  "Continue without Scam Guard"), wait_ms=5000)

        # Add-ons -> Choose later
        later = page.locator(
            "#entertainment button:has-text('Choose later')").first
        try:
            later.wait_for(state="visible", timeout=15000)
            later.scroll_into_view_if_needed(timeout=5000)
            later.click(timeout=5000)
            log("  Add-ons: Choose later")
            page.wait_for_timeout(1500)
            saved += capture_popup_if_any(page, number, name, "choose_later")
        except PWTimeout:
            log("  'Choose later' not found - skipping")

        # Spend Cap -> No
        if click_option(page, "#spend_control input[name='spend-cap-opt-in'][value='no']", "Spend Cap: No"):
            saved += capture_popup_if_any(page, number, name, "no_spend_cap")
    finally:
        resume_dialog_handler(page)
    return saved


# "Add to basket" comes in different places depending on the journey:
#  - after the extras steps: data-testid='inline-add-to-basket-button'
#  - straight after the plan (no extras steps): data-testid='continue-button'
#    whose text is "Add to basket" (in the "Your package" box)
ADD_TO_BASKET = ("button[data-testid='inline-add-to-basket-button']:visible, "
                 "button[data-testid='continue-button']:visible:has-text('Add to basket')")

BASKET_DRAWER = "[role='dialog']:visible:has-text('Your basket'), [aria-modal='true']:visible:has-text('Your basket')"
ACCESSORY_POPUP = "[role='dialog']:visible:has([data-testid='accessory-no-thanks-ctn']), [aria-modal='true']:visible:has([data-testid='accessory-no-thanks-ctn'])"


def _handle_accessory_popup(page: Page, number: int, name: str) -> list:
    """Accessory upsell popup: screenshot it (once per run) and say 'No thanks'."""
    pop = page.locator(ACCESSORY_POPUP).last
    if not (pop.count() and pop.is_visible()):
        return []
    page.wait_for_timeout(800)
    saved = []
    if already_captured("popup", pop.inner_text()):
        log("  Accessory popup - already captured, skipping")
    else:
        out = build_output_path(number, f"{name}_popup_accessories")
        page.screenshot(path=str(out), animations="disabled")
        stamp_url(out, page.url)
        log(f"  Accessory popup -> {out}")
        saved.append(out)
    pop.locator(
        "[data-testid='accessory-no-thanks-ctn']").first.click(timeout=5000)
    log("  Accessory popup: No thanks")
    page.wait_for_timeout(1000)
    return saved


def _screenshot_basket_drawer(page: Page, number: int, name: str, drawer) -> list:
    """The basket opens as a side drawer over the page and scrolls inside itself.
    To get ALL of it in ONE screenshot, make the browser window taller until the
    drawer no longer needs to scroll, take the shot, then put the window back."""
    page.mouse.move(5, 5)
    find_scroller = """d => [d, ...d.querySelectorAll('*')].find(e =>
                         e.scrollHeight > e.clientHeight + 5 &&
                         ['auto', 'scroll'].includes(getComputedStyle(e).overflowY)) || null"""
    original = page.viewport_size or VIEWPORT
    try:
        for _ in range(4):  # the drawer can re-flow after growing, so check again
            scroller = drawer.evaluate_handle(find_scroller).as_element()
            if not scroller:
                break
            extra = scroller.evaluate("e => e.scrollHeight - e.clientHeight")
            vp = page.viewport_size or original
            page.set_viewport_size(
                {"width": vp["width"], "height": vp["height"] + extra + 40})
            page.wait_for_timeout(1000)
        page.wait_for_timeout(800)
        out = build_output_path(number, f"{name}_basket")
        page.screenshot(path=str(out), animations="disabled")
        stamp_url(out, page.url)
        log(f"  Basket -> {out}")
    finally:
        page.set_viewport_size(original)
        page.wait_for_timeout(500)
    return [out]


def capture_basket(page: Page, number: int, name: str) -> list:
    """Click 'Add to basket' -> accessory popup (screenshot + No thanks) -> the
    basket opens as a side drawer -> 'View full details' -> screenshot the drawer."""
    saved = []
    add = page.locator(ADD_TO_BASKET).first
    try:
        add.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        log("  'Add to basket' not found - skipping basket")
        return saved

    pause_dialog_handler(page)
    drawer = page.locator(BASKET_DRAWER).last
    try:
        for attempt in range(1, 4):
            if drawer.count() and drawer.is_visible():
                break
            close_open_dialogs(page)
            add.scroll_into_view_if_needed(timeout=5000)
            add.click(timeout=5000)
            log(f"  Add to basket: clicked (try {attempt})")
            # wait up to 45s: answer the accessory popup if it shows, stop when the basket shows
            for _ in range(90):
                if drawer.count() and drawer.is_visible():
                    break
                saved += _handle_accessory_popup(page, number, name)
                page.wait_for_timeout(500)
            if drawer.count() and drawer.is_visible():
                log("  Basket drawer opened")
                break
            log("  Basket didn't open - trying again")

        if drawer.count() and drawer.is_visible():
            page.wait_for_timeout(1500)
            details = drawer.locator("[data-testid='show-package']").first
            if not details.count():
                details = drawer.get_by_text("View full details").first
            if details.count() and details.is_visible():
                details.scroll_into_view_if_needed(timeout=5000)
                details.click(timeout=5000)
                log("  Basket: View full details")
                page.wait_for_timeout(2000)
            else:
                log("  'View full details' not found in the basket")
            saved += _screenshot_basket_drawer(page, number, name, drawer)
        else:
            bridge.error("basket", RuntimeError("the basket never opened"))
    finally:
        resume_dialog_handler(page)
    return saved


def reset_memory() -> None:
    """Forget what was captured on an earlier page."""
    _SEEN_CONTENT.clear()
    _SEEN_CARDS_P1.clear()


def safe_step(label: str, fn, *args) -> list:
    """Run one part of a flow; if it fails, log it and carry on with the next part."""
    try:
        return fn(*args) or []
    except Exception as e:
        log(
            f"  STEP FAILED ({label}): {str(e).splitlines()[0][:120]} - continuing")
        bridge.error(label, e)
        try:
            close_open_dialogs(args[0])
        except Exception:
            pass
        return []


def capture_device_flow(page: Page, number: int, file_name: str, cfg: dict) -> list:
    """Open a phone from the gallery, choose colour/storage/contract, step the
    upfront cost, then open each deal popup."""
    saved = []
    name = f"{file_name}_{cfg['name']}"

    # 1) open the phone page from its card
    page.evaluate("window.scrollTo(0, 0)")
    card = page.locator(f"a[href$='{cfg['card_href']}']").first
    log(f"  Opening {cfg['name']} ...")
    if card.count():
        card.scroll_into_view_if_needed(timeout=5000)
        dismiss_popups(page)
        card.click(timeout=5000)
    else:  # card not in the list (e.g. filtered out) -> go straight to it
        page.goto("https://ee.co.uk" +
                  cfg["card_href"], wait_until="domcontentloaded")
    try:
        page.wait_for_url(lambda u: urlparse(u).path.rstrip(
            "/") == cfg["card_href"], timeout=30000)
    except PWTimeout:
        log(f"  (not on {cfg['card_href']} after 30s - carrying on)")
    page.wait_for_load_state("domcontentloaded", timeout=60000)
    wait_for_page(page)
    # let the page get ready before clicking options
    page.wait_for_timeout(2000)
    dismiss_popups(page)

    # 2) colour, storage, contract length
    for key, what in (("colour", "Colour"), ("storage", "Storage")):
        asked = cfg[key] if key in cfg.get("asked", ()) else None
        if asked:
            cfg[key] = option_value(page, f"#choose_{key}", asked)
        if not select_panel(page, f"#choose_{key}", cfg[key], what) and asked:
            bridge.error(key, RuntimeError(f"{what} '{asked}' could not be selected on this page"))
    # 3) for each contract length: default upfront, then each upfront step
    months_list = cfg["contract_months"]
    if isinstance(months_list, str):
        months_list = [months_list]

    spin = page.locator("[role='spinbutton'][aria-label*='Upfront']").first
    default_upfront = int(float(spin.get_attribute(
        "aria-valuenow") or 0)) if spin.count() else None

    for months in months_list:
        if not select_panel(page, "[data-testid='contract-length-section']", months, "Contract"):
            continue
        # start every contract length from the default upfront (e.g. £30)
        if default_upfront is not None:
            v = set_upfront(page, default_upfront)
        else:
            v = 0
        saved.append(device_shot(
            page, number, f"{name}_{months}m_upfront_{v}"))

        for amount in cfg.get("upfront_steps", []):
            v = set_upfront(page, amount)
            if v >= 0:
                saved.append(device_shot(
                    page, number, f"{name}_{months}m_upfront_{v}"))

    # 5) deals & offers popups
    if cfg.get("deals"):
        saved += safe_step("deals", capture_deals_popups, page, number, name)

    # 5b) every carousel on the phone page (found automatically)
    saved += safe_step("carousels", capture_all_new_cards, page, number, name)

    # 6) continue to plans: each data amount, sorted low to high
    if cfg.get("plans"):
        saved += safe_step("plans", capture_plans, page, number, name, cfg)

    # 7) other product tabs + checkout steps
    if cfg.get("checkout"):
        saved += safe_step("checkout", capture_checkout, page, number, name)
    return saved


def capture_page_steps(page: Page, number: int, file_name: str, cfg: dict) -> list:
    """Run the configured steps on the page that is currently open."""
    saved = []
    if cfg.get("full_page"):
        saved.append(full_page_screenshot(page, number, file_name))
    else:
        prepare_page(page)  # popups + lazy loading, but FAQs stay closed

    # Carousel groups: screenshot together, click Next on each, repeat
    for group in cfg.get("carousel_groups", []):
        saved += capture_carousel_group(page, number, file_name, group)

    # every other carousel on the page (found automatically)
    saved += capture_all_new_cards(page, number, file_name)

    # FAQs last, one at a time
    if cfg.get("faqs_one_by_one"):
        dismiss_popups(page)
        saved += capture_faqs_one_by_one(page, number, file_name)
    return saved


_SEEN_CARDS_P1 = bridge.PerBrowserSet()


def _click_any(el) -> None:
    """Normal click; if covered/off-screen, click via JS."""
    try:
        el.scroll_into_view_if_needed(timeout=3000)
        el.click(timeout=4000)
    except Exception:
        el.evaluate("e => e.click()")


def _car_visible_slides(carousel) -> dict:
    """Which cards (by 'Slide 3 of 7') are fully inside the carousel now."""
    return carousel.evaluate(
        r"""c => {
            const cr = c.getBoundingClientRect();
            const visible = []; let total = 0;
            c.querySelectorAll('.swiper-slide').forEach((s, i) => {
                const m = (s.getAttribute('aria-label') || '').match(/(\d+)\s+of\s+(\d+)/);
                const n = m ? +m[1] : i + 1;
                total = m ? +m[2] : Math.max(total, i + 1);
                const r = s.getBoundingClientRect();
                if (r.width > 0 && r.left >= cr.left - 2 && r.right <= cr.right + 2) visible.push(n);
            });
            return { visible, total };
        }"""
    )


def capture_all_new_cards(page: Page, number: int, prefix: str) -> list:
    """Every carousel on the page that has a visible Next button: the cards on
    show at the start are already in the full-page screenshot, so click Next
    and screenshot the section only when NEW cards come into view, until every
    card has been shown."""
    saved = []
    # mark each visible carousel that has its own Next button (ids can repeat
    # between tabs, so we work from the button itself, not the id)
    count = page.evaluate(
        """() => {
            document.querySelectorAll('[data-ss-car]').forEach(e => e.removeAttribute('data-ss-car'));
            let n = 0;
            for (const btn of document.querySelectorAll("button[aria-label='Next']")) {
                const car = btn.closest("[aria-roledescription='carousel']");
                if (!car || car.hasAttribute('data-ss-car')) continue;
                if (!btn.offsetParent) continue;            // hidden (e.g. other tab)
                // hero banners are captured one by one separately - not here
                if (car.querySelector("[data-testid='hero-carousel-banner']")) continue;
                // the homepage hero (#hero-carousel, captured banner by banner
                // with capture_hero_banners) and any banner already marked
                if (btn.getAttribute('aria-controls') === 'hero-carousel') continue;
                if (car.id === 'hero-carousel' || car.querySelector('#hero-carousel')) continue;
                if (car.closest('[data-ss-hero], [data-ss-slide-banner]') ||
                    car.querySelector('[data-ss-hero], [data-ss-slide-banner]')) continue;
                // carousels a page already handles itself (named groups / tab sections)
                if (car.closest('[data-ss-section], [data-ss-tabsection], [data-ss-deals], [data-ss-tabs]')) continue;
                car.setAttribute('data-ss-car', String(++n));
            }
            return n;
        }"""
    )
    if not count:
        log("  No sliding cards with Next buttons here")
        return saved

    for i in range(1, count + 1):
        car = page.locator(f"[data-ss-car='{i}']")
        nxt = car.locator("button[aria-label='Next']").first
        prv = car.locator("button[aria-label='Previous']").first
        pause = car.locator("button[aria-label='Pause']").first
        # name = the section's heading (e.g. "Trending now across EE"), else the
        # carousel's own label / id
        label = car.evaluate(
            """c => {
                const sec = c.closest('.lc-Container--section') || c.parentElement;
                const h = sec && sec.querySelector('.lc-Heading, h1, h2, h3');
                const t = h && h.textContent.trim();
                return t || c.getAttribute('aria-label') ||
                       (c.id || '').replace(/^carousel-/, '') || '';
            }""") or f"carousel {i}"
        label = label.replace(" Carousel", "")
        cslug = slugify(label)[:40] or f"carousel_{i}"

        # same carousel (same cards) already captured, e.g. before a tab switch?
        sig = car.evaluate(
            "c => [...c.querySelectorAll('.swiper-slide')].map(s => s.innerText.trim()).join('|')")
        if sig in _SEEN_CARDS_P1:
            log(f"  '{label}' - already captured, skipping")
            continue
        _SEEN_CARDS_P1.add(sig)

        # mark the section around it (heading + cards) for the screenshot
        car.evaluate(
            """c => {
                document.querySelectorAll('[data-ss-carsec]').forEach(e => e.removeAttribute('data-ss-carsec'));
                (c.closest('.lc-Container--section') || c.parentElement).setAttribute('data-ss-carsec', '1');
            }"""
        )
        section = page.locator("[data-ss-carsec='1']").first

        if pause.count() and pause.is_visible():
            _click_any(pause)  # stop auto-sliding
        if nxt.is_disabled() and (not prv.count() or prv.is_disabled()):
            log(f"  '{label}' - all cards already on show, nothing to click")
            continue
        rewound = False
        for _ in range(20):  # back to the first card
            if not prv.count() or prv.is_disabled():
                break
            _click_any(prv)
            rewound = True
            page.wait_for_timeout(600)

        log(f"  Carousel '{label}'")
        # The full-page screenshot already shows the carousel's first cards, so
        # those count as captured: only screenshot after Next brings NEW cards.
        # (If we had to rewind it, the full page showed other cards -> shoot it.)
        page.wait_for_timeout(900)
        start = _car_visible_slides(car)
        seen = set() if rewound else set(start["visible"])
        step = 1
        if not rewound:
            log(
                f"    cards {sorted(seen)} of {start['total']} already in the full-page shot")
            if len(seen) < start["total"] and not nxt.is_disabled():
                _click_any(nxt)
        for _ in range(40):
            page.wait_for_timeout(900)
            dismiss_popups(page)
            info = _car_visible_slides(car)
            visible, total = set(info["visible"]), info["total"]
            if visible - seen:
                nxt.evaluate("b => b.blur()")  # no tooltip on the button
                page.mouse.move(5, 5)
                try:
                    page.wait_for_function(
                        """() => [...document.querySelectorAll("[data-ss-carsec='1'] img")]
                                .filter(i => i.offsetParent !== null)
                                .every(i => i.complete)""",
                        timeout=5000,
                    )
                except PWTimeout:
                    pass
                out = build_output_path(number, f"{prefix}_{cslug}_{step:02d}")
                screenshot_sections(page, [section], out, "section")
                log(f"    -> {out}  (cards {sorted(visible)} of {total})")
                saved.append(out)
                seen |= visible
                step += 1
            if len(seen) >= total or nxt.is_disabled():
                break
            # click Next until the first card not yet captured is the left-most
            # one (or it can't move further) -> no shots that repeat 3 of 4 cards
            first_unseen = min(set(range(1, total + 1)) - seen)
            for _ in range(total):
                _click_any(nxt)
                page.wait_for_timeout(600)
                now = _car_visible_slides(car)["visible"]
                if (now and min(now) >= first_unseen) or nxt.is_disabled() or \
                        (now and max(now) >= total):
                    break
    return saved


def _wait_until_still(page: Page, sections, timeout_ms: int = 6000) -> None:
    """Poll the height of the FAQ area every 200ms; return once it hasn't
    changed for 3 checks in a row (animations done), or after timeout_ms."""
    last, still, waited = None, 0, 0
    page.wait_for_timeout(300)
    while waited < timeout_ms:
        h = sum(s.evaluate("e => e.getBoundingClientRect().height")
                for s in sections)
        if last is not None and abs(h - last) < 1:
            still += 1
            if still >= 3:
                break
        else:
            still = 0
        last = h
        page.wait_for_timeout(200)
        waited += 200
    page.wait_for_timeout(300)


def capture_faqs_one_by_one_stable(page: Page, number: int, name: str) -> list:
    """For one-at-a-time accordions: open each FAQ in turn and screenshot it."""
    count = page.evaluate(
        """() => {
            const isFaqArea = el => {
                const box = el.closest(
                    "[class*='faq' i], [id*='faq' i], [class*='accordion' i], " +
                    "[id*='accordion' i], [data-testid*='faq' i], [data-testid*='accordion' i]"
                );
                if (box) return true;
                const section = el.closest('section, [class*="section" i]');
                const h = section?.querySelector('h1,h2,h3,h4');
                return !!h && /faq|frequently asked|questions/i.test(h.textContent);
            };
            let n = 0;
            document.querySelectorAll('[aria-expanded]').forEach(el => {
                if (el.closest('header, nav, footer')) return;
                if (!isFaqArea(el)) return;
                el.setAttribute('data-ss-faq-one', String(n++));
                // the whole FAQ item = question AND its answer panel (not just
                // the question's heading - otherwise the LAST answer, which sits
                // below the last question, falls outside the screenshot)
                const section = el.closest('.lc-Container--section') || el.closest('section')
                                || el.closest('.accordion-item, [class*="accordion-item" i], li')
                                || el.parentElement;
                section.setAttribute('data-ss-faq-section', '1');
                const pid = el.getAttribute('aria-controls');
                const panel = pid && document.getElementById(pid);
                if (panel) panel.setAttribute('data-ss-faq-section', '1');
            });
            return n;
        }"""
    )
    if not count:
        log("  No FAQs found - skipping")
        return []
    log(f"  FAQs: {count} question(s), opening one at a time")

    faq_sections = page.locator("[data-ss-faq-section='1']").all()
    saved = []
    for i in range(count):
        toggle = page.locator(f"[data-ss-faq-one='{i}']")
        question = (toggle.inner_text().strip().splitlines() or [""])[0]

        # question + answer text (the answer is in the page even while closed)
        answer = toggle.evaluate(
            """el => {
                const id = el.getAttribute('aria-controls');
                const panel = id ? document.getElementById(id) : null;
                return panel ? panel.textContent : '';
            }"""
        )
        if already_captured("faq", question + " || " + answer):
            log(
                f"  FAQ {i + 1}/{count} '{question[:50]}' - already captured, skipping")
            continue

        scroll_into_view_below_header(toggle)
        page.wait_for_timeout(300)
        if toggle.get_attribute("aria-expanded") != "true":
            toggle.click(timeout=3000)
        try:
            page.wait_for_function(
                "el => el.getAttribute('aria-expanded') === 'true'",
                arg=toggle.element_handle(),
                timeout=3000,
            )
        except PWTimeout:
            pass
        # wait until the opening (and the auto-closing of the previous one) has
        # really finished: the FAQ area must stop changing height
        _wait_until_still(page, faq_sections)
        toggle.evaluate("el => el.blur()")

        slug = slugify(question)[:40].strip("_")
        out = build_output_path(
            number, f"{name}_faq_{i + 1:02d}" + (f"_{slug}" if slug else ""))
        screenshot_sections(page, faq_sections, out, "section")
        log(f"  FAQ {i + 1}/{count} '{question[:50]}' -> {out}")
        saved.append(out)

    return saved


def capture_nav_menus(page: Page, number: int, name: str, home_url: str) -> list:
    """Hover each top menu item and screenshot the open menu.
    MENU_SKIP items are left out; MENU_CLICK items are clicked and the page
    they open gets a full-page screenshot instead."""
    dismiss_popups(page)                 # clear popups BEFORE hovering
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(600)

    links = page.locator(NAV_LINKS)
    total = links.count()
    if total == 0:
        log("  Top navigation not found - skipping menus")
        return []

    vp = page.viewport_size or VIEWPORT

    def move_mouse_away():
        # park the mouse low on the page so any open menu closes
        page.mouse.move(vp["width"] // 2, vp["height"] - 5)
        page.wait_for_timeout(500)

    saved = []
    shot_no = 1
    for i in range(total):
        link = links.nth(i)
        label = (link.get_attribute("aria-label") or link.inner_text()).strip()
        if label.lower() in MENU_SKIP:
            log(f"  Menu '{label}' - skipped")
            continue

        file_name = f"{name}_menu_{shot_no:02d}_{slugify(label)}"

        # the item straight after "Brands" changes with the occasion (Black
        # Friday, Christmas deals ...): click it, full page, every carousel,
        # then its FAQs one at a time
        prev = (links.nth(i - 1).get_attribute("aria-label")
                or links.nth(i - 1).inner_text()).strip() if i else ""
        if prev.lower() == "brands" and label.lower() not in MENU_CLICK:
            log(f"  Menu '{label}' (after Brands) - clicking")
            page.evaluate("window.scrollTo(0, 0)")
            link.click(timeout=5000)
            page.wait_for_load_state("domcontentloaded", timeout=60000)
            wait_for_page(page)
            dismiss_popups(page)
            log(f"  Opened {page.url}")
            saved.append(plain_full_page(page, number, file_name)
                         )      # whole page, FAQs closed
            # Next until every card shown
            saved += capture_all_new_cards(page, number, file_name)
            # FAQs (e.g. "Christmas sale FAQs"): one open at a time, screenshot each
            saved += capture_faqs_one_by_one_stable(page, number, file_name)
            shot_no += 1
            page.goto(home_url, wait_until="domcontentloaded", timeout=60000)
            wait_for_page(page)
            dismiss_popups(page)
            page.evaluate("window.scrollTo(0, 0)")
            links = page.locator(NAV_LINKS)
            continue

        if label.lower() in MENU_CLICK:
            # Click -> capture what's configured for that page -> back to the homepage
            cfg = MENU_CLICK[label.lower()]
            log(f"  Menu '{label}' - clicking")
            page.evaluate("window.scrollTo(0, 0)")
            link.click(timeout=5000)
            page.wait_for_load_state("domcontentloaded", timeout=60000)

            saved += capture_page_steps(page, number, file_name, cfg)

            # Follow-on pages (e.g. Black Friday -> Black Friday mobile)
            for sub in cfg.get("then_visit", []):
                log(f"  Visiting {sub['url']}")
                page.goto(
                    sub["url"], wait_until="domcontentloaded", timeout=60000)
                saved += capture_page_steps(page, number,
                                            f"{file_name}_{sub['name']}", sub)

            shot_no += 1

            page.goto(home_url, wait_until="domcontentloaded", timeout=60000)
            wait_for_page(page)
            dismiss_popups(page)
            page.evaluate("window.scrollTo(0, 0)")
            links = page.locator(NAV_LINKS)  # fresh page -> fresh locator
            continue

        move_mouse_away()
        page.evaluate("window.scrollTo(0, 0)")
        link.hover(timeout=3000)

        # wait for this item's dropdown to say it's open (if it has one)
        try:
            item = link.locator("xpath=ancestor::li[1]")
            item.locator("button[aria-expanded='true']").wait_for(
                state="attached", timeout=2000
            )
        except PWTimeout:
            pass
        page.wait_for_timeout(800)  # menu animation + images

        # NOTE: no dismiss_popups() here - it could close the open menu
        out = build_output_path(number, file_name)
        # visible screen only
        page.screenshot(path=str(out), animations="disabled")
        stamp_url(out, page.url)
        log(f"  Menu '{label}' -> {out}")
        saved.append(out)
        shot_no += 1

    move_mouse_away()
    return saved


def wait_for_visible_slide_images(page: Page, carousel_id: str) -> None:
    """Cards further along a carousel lazy-load their image only once they
    slide into view -> wait until the on-screen cards have real images."""
    try:
        page.wait_for_function(
            """(id) => {
                const c = document.getElementById(id);
                const cr = c.getBoundingClientRect();
                return [...c.querySelectorAll('.swiper-slide')]
                    .filter(s => {
                        const r = s.getBoundingClientRect();
                        return r.width > 0 && r.left >= cr.left - 2 && r.right <= cr.right + 2;
                    })
                    .flatMap(s => [...s.querySelectorAll('img')])
                    .every(img => img.getAttribute('src') && img.complete && img.naturalWidth > 0);
            }""",
            arg=carousel_id,
            timeout=6000,
        )
    except PWTimeout:
        pass
    page.wait_for_timeout(300)


def get_visible_slides(page: Page, carousel_id: str) -> dict:
    """Which slides (by number, from 'Slide 3 of 7') are fully visible right now."""
    return page.evaluate(
        r"""(id) => {
            const c = document.getElementById(id);
            const cr = c.getBoundingClientRect();
            const visible = [];
            let total = 0;
            c.querySelectorAll('.swiper-slide').forEach((s, i) => {
                const m = (s.getAttribute('aria-label') || '').match(/(\d+)\s+of\s+(\d+)/);
                const n = m ? +m[1] : i + 1;
                total = m ? +m[2] : Math.max(total, i + 1);
                const r = s.getBoundingClientRect();
                if (r.width > 0 && r.left >= cr.left - 2 && r.right <= cr.right + 2) {
                    visible.push(n);
                }
            });
            return { visible, total };
        }""",
        carousel_id,
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def wait_for_page(page: Page) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except PWTimeout:
        pass  # some trackers never go idle; carry on
    page.wait_for_timeout(1500)       # let late popups appear


def prepare_page(page: Page) -> None:
    """Wait for the page, close popups and scroll through it so lazy content loads."""
    wait_for_page(page)
    dismiss_popups(page)
    scroll_through_page(page)         # trigger lazy loading
    dismiss_popups(page)              # popups triggered by scrolling


def full_page_screenshot(page: Page, number: int, file_name: str) -> Path:
    """Clean up the page currently open and take a full-page screenshot."""
    prepare_page(page)

    expand_all_faqs(page)
    dismiss_popups(page)              # final sweep right before capture

    if open_legal_bits(page):            # 'The legal bit' open in the full page
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(500)
    out = build_output_path(number, file_name)
    safe_screenshot(page, out)
    stamp_url(out, page.url)
    log(f"  Saved -> {out}")
    return out


def capture(page: Page, number: int, name: str, url: str) -> Path:
    log(f"[{number}] {name}: {url}")
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    out = full_page_screenshot(page, number, name)

    if name in HERO_CAROUSEL_PAGES:
        capture_hero_banners(page, number, name)

    if name in SLIDE_BANNER_PAGES:
        capture_slide_banner(page, number, name)

    for heading, short_name in TABS_WITH_TOGGLE.get(name, []):
        capture_tabs_with_toggle(page, number, name, heading, short_name)

    if name in DEALS_TABS_PAGES:
        capture_deals_tabs(page, number, name)

    for group in CAROUSEL_GROUPS.get(name, []):
        capture_carousel_group(page, number, name, group)

    # every OTHER carousel on this page (found automatically), still on this
    # page - before the menus take us to other pages
    page.evaluate("window.scrollTo(0, 0)")
    capture_all_new_cards(page, number, name)

    if name in MENU_PAGES:
        capture_nav_menus(page, number, name, url)

    # Last: move along the secondary menu (e.g. Explore Phones -> Pay monthly phones)
    capture_secondary_nav(page, number, name)

    return out
