"""Vodafone home page and menus, phone lists, and the phone journey (offers, upfront costs, plans, basket).

Also holds the helpers sim_info.py uses.
"""

import io
import re
import time

from PIL import Image  # pip install pillow
from playwright.sync_api import TimeoutError as PWTimeout

from . import bridge
from .bridge import log, run_state


def phone_steps(page_name, url, colour, prefix=""):
    """All the steps for one phone, in order:
    <page_name>          phone page: colour, dropdowns, full page, banners, offer popups
    <prefix>build_your_plan   trade-in popup, 'Build your Phone Plan' 24 / 36 months x upfront costs
    <prefix>airtime_plans     every plan card x every data amount (+ card carousels)
    <prefix>plan_chosen       last plan card -> 'Continue without entertainment' -> page
    <prefix>basket            'Continue' -> next page with every dropdown opened
    url can be a dict {"find_on": <page>, "text": <regex>, "guess": <url>}: the
    phone's link is then looked up on that page (first time only)."""
    via = {"from_page": page_name, "colour": colour,
           "button": "button[aria-label='Build your own plan']",
           "continue": r"continue without"}
    quiet_via = dict(via, screenshot_popup=False)
    plan_start = {"months": "24", "upfront": 30,
                  "button": "button[data-selector='configurator-cta']"}
    return [
        # colour, all dropdowns opened and loaded, whole page; then each
        # "Deals & offers" popup and the "Pay for your phone in one go" popup
        (page_name, url,
         {"colour": colour, "wait_for_sections": True,
          "offer_popups": "[data-selector='offers-and-benefits'] button",
          "more_popups": [("buy_upfront", "[class*='BuyUpfrontDeviceModal'] button")]}),
        # "Build your own plan" (trade-in popup screenshotted as part of the phone
        # page, then "Continue without trade-in"); on 'Build your Phone Plan':
        # Min 24 months -> screenshot, "+" to £50, £100; Max 36 months: "-" to £30, "+" to £50, £100
        (f"{prefix}build_your_plan", url,
         {"via": via,
          "configurator": [{"months": "24", "upfront": [None, 50, 100]},
                           {"months": "36", "upfront": [30, 50, 100]},
                           # only on phones that offer it (e.g. Galaxy S26); skipped otherwise
                           {"months": "48", "upfront": [30, 50, 100]}]}),
        # back to 24 months + £30, "Continue" -> plans page: default plan card first,
        # then the other(s); every data amount left to right; card carousels
        (f"{prefix}airtime_plans", url,
         {"after": f"{prefix}build_your_plan", "via": quiet_via,
          "plan_start": plan_start, "airtime": True}),
        # "Choose plan" on the LAST plan card -> "Continue without entertainment" -> page
        (f"{prefix}plan_chosen", url,
         {"after": f"{prefix}airtime_plans", "via": quiet_via, "plan_start": plan_start,
          "choose_plan": True, "already_on_plans": True}),
        # "Continue" in the basket bar -> next page, every dropdown opened
        (f"{prefix}basket", url,
         {"after": f"{prefix}plan_chosen", "via": quiet_via, "plan_start": plan_start,
          "basket": True, "already_on_plans": True}),
    ]


PAYM_URL = "https://www.vodafone.co.uk/mobile/pay-monthly-contracts"

# Buttons that accept cookies or close popups
POPUP_CLOSE_SELECTORS = [
    "#onetrust-accept-btn-handler",
    "button#accept-recommended-btn-handler",
    "button:has-text('Accept all cookies')",
    "button:has-text('Accept All Cookies')",
    "button:has-text('Accept all')",
    "button:has-text('Accept')",
    "button:has-text('Got it')",
    "button:has-text('No thanks')",
    "button:has-text('Not now')",
    "button:has-text('Maybe later')",
    "[role='dialog'] button[aria-label*='close' i]",
    "[aria-modal='true'] button[aria-label*='close' i]",
    "button[aria-label='Close']",
    "button[aria-label='close']",
    "button[class*='close' i]:visible",
    "[data-testid*='close' i]:visible",
]

# Popup containers to remove from the page if clicking did not work
REMOVE_POPUPS_JS = """
() => {
  const selectors = [
    '#onetrust-consent-sdk', '#onetrust-banner-sdk', '.onetrust-pc-dark-filter',
    '[id*="cookie" i][class*="banner" i]', '[class*="cookie-banner" i]',
    '[role="dialog"]', '[aria-modal="true"]',
    '[class*="modal-backdrop" i]', '[class*="overlay" i][style*="fixed"]',
    '[id*="survey" i]', '[class*="survey" i]', '[id*="qualtrics" i]', '[class*="QSI" i]',
    '[id*="chat" i][style*="fixed"]', 'iframe[title*="chat" i]', 'iframe[src*="survey" i]'
  ];
  let removed = 0;
  selectors.forEach(sel => {
    document.querySelectorAll(sel).forEach(el => {
      // Leave FAQ / accordion content alone
      if (el.closest('details, [class*="accordion" i], [class*="faq" i]')) return;
      el.remove(); removed++;
    });
  });
  // Remove any remaining full-screen fixed overlays
  document.querySelectorAll('body *').forEach(el => {
    const s = getComputedStyle(el);
    if (s.position === 'fixed' && parseInt(s.zIndex || 0) >= 1000) {
      const r = el.getBoundingClientRect();
      if (r.width >= window.innerWidth * 0.8 && r.height >= window.innerHeight * 0.8) {
        el.remove(); removed++;
      }
    }
  });
  // Unlock scrolling if a modal had locked it
  [document.documentElement, document.body].forEach(el => {
    el.style.overflow = 'auto';
    el.classList.remove('modal-open', 'no-scroll', 'overflow-hidden');
  });
  return removed;
}
"""

# Open every FAQ / accordion item that clicking did not open
EXPAND_FAQS_JS = """
() => {
  let opened = 0;
  document.querySelectorAll('details:not([open])').forEach(d => { d.open = true; opened++; });
  // Vodafone accordions (Terms and conditions, etc.): the panel is a
  // height-0 box with aria-hidden="true" and its content set to display:none
  document.querySelectorAll('[data-component-name="CollapsibleContainer"]').forEach(box => {
    // the panel sits after the button (the icon inside the button is also aria-hidden)
    const panel = box.querySelector(':scope > :is(button, summary) ~ div [class*="rah-"]') ||
                  box.querySelector(':scope > :is(button, summary) ~ div [aria-hidden]');
    if (box.tagName === 'DETAILS') box.open = true;
    if (!panel) return;
    const closed = panel.getAttribute('aria-hidden') === 'true' ||
                   panel.className.includes('height-zero') ||
                   parseInt(panel.style.height || '1') === 0;
    if (!closed) return;
    panel.setAttribute('aria-hidden', 'false');
    panel.classList.remove('rah-static--height-zero');
    panel.style.height = 'auto';
    panel.style.overflow = 'visible';
    panel.querySelectorAll('div[style*="display: none"]').forEach(d => d.style.display = 'block');
    opened++;
  });
  const scope = '[class*="faq" i], [id*="faq" i], [class*="accordion" i], [data-testid*="accordion" i]';
  document.querySelectorAll(scope).forEach(section => {
    section.querySelectorAll('[aria-expanded="false"]').forEach(btn => {
      btn.setAttribute('aria-expanded', 'true');
      const id = btn.getAttribute('aria-controls');
      const panel = id ? document.getElementById(id) : null;
      if (panel) {
        panel.hidden = false;
        panel.removeAttribute('hidden');
        panel.setAttribute('aria-hidden', 'false');
        panel.style.display = 'block';
        panel.style.height = 'auto';
        panel.style.maxHeight = 'none';
        panel.style.overflow = 'visible';
        panel.style.visibility = 'visible';
        panel.style.opacity = '1';
      }
      opened++;
    });
  });
  return opened;
}
"""


def close_popups(page):
    """Click known close/accept buttons, then remove anything still blocking the page."""
    if run_state.popups_paused:
        return
    for sel in POPUP_CLOSE_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=500):
                loc.click(timeout=2000)
                log(f"  closed popup: {sel}")
                page.wait_for_timeout(500)
        except Exception:
            pass
    try:
        removed = page.evaluate(REMOVE_POPUPS_JS)
        if removed:
            log(f"  removed {removed} popup element(s)")
    except Exception:
        pass


def register_popup_handlers(page):
    """Auto-close popups that appear at any moment while the script runs."""
    # These run in the middle of other clicks, so they must NEVER raise an error:
    # an error here would fail the whole step (e.g. a dialog-like panel on the
    # plans page that has no close button).
    def accept_cookies():
        try:
            page.locator("#onetrust-accept-btn-handler").click(timeout=2000)
        except Exception:
            pass

    def close_dialog():
        if run_state.popups_paused:  # a popup we opened on purpose - leave it
            return
        try:
            btn = page.locator(
                "[role='dialog'] button[aria-label*='close' i]:visible, "
                "[aria-modal='true'] button[aria-label*='close' i]:visible").first
            if btn.count():
                btn.click(timeout=2000)
        except Exception:
            pass   # nothing to close (or it can't be closed) - carry on

    try:
        page.add_locator_handler(page.locator("#onetrust-banner-sdk"), accept_cookies)
        dialog = page.locator("[role='dialog']:visible, [aria-modal='true']:visible").first
        try:
            page.add_locator_handler(dialog, close_dialog, no_wait_after=True)
        except TypeError:  # older Playwright without no_wait_after
            page.add_locator_handler(dialog, close_dialog)
    except AttributeError:
        # add_locator_handler needs Playwright 1.42+; close_popups() still covers popups
        pass
    except Exception:
        pass


def scroll_whole_page(page, step=600, pause=0.4):
    """Scroll to the bottom slowly so lazy-loaded images and sections load."""
    last_height = 0
    position = 0
    for _ in range(200):
        height = page.evaluate("document.body.scrollHeight")
        if position >= height:
            if height == last_height:
                break
            last_height = height
        position += step
        page.evaluate(f"window.scrollTo(0, {position})")
        time.sleep(pause)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(1000)


def collapsible_is_closed(box):
    """True if a Vodafone CollapsibleContainer's panel is still shut."""
    return box.evaluate(
        """b => {
          const p = b.querySelector(':scope > :is(button, summary) ~ div [class*="rah-"]') ||
                    b.querySelector(':scope > :is(button, summary) ~ div [aria-hidden]');
          if (b.tagName === 'DETAILS' && !b.open) return true;
          if (!p) return false;
          return p.getAttribute('aria-hidden') === 'true' ||
                 p.className.includes('height-zero') ||
                 parseInt(p.style.height || '1') === 0;
        }"""
    )


def open_collapsible_containers(page):
    """Click open every Vodafone accordion item (e.g. Terms and conditions ->
    Legal small print, Apple Intelligence terms, Vodafone TV ...)."""
    boxes = page.locator("[data-component-name='CollapsibleContainer']")
    total = boxes.count()
    opened = 0
    for i in range(total):
        box = boxes.nth(i)
        try:
            if not collapsible_is_closed(box):
                continue
            btn = box.locator(":scope > summary, button").first
            title = btn.inner_text(timeout=2000).strip().splitlines()[0]
            btn.scroll_into_view_if_needed(timeout=3000)
            btn.click(timeout=3000)
            page.wait_for_timeout(700)  # opening animation
            if collapsible_is_closed(box):
                log(f"    '{title}' didn't open on click - will force it open")
            else:
                log(f"    Opened '{title}'")
                opened += 1
        except Exception as e:
            log(f"    Could not open accordion {i + 1}: {e}")
    if total:
        log(f"  Accordions: {opened}/{total} opened by clicking")
    return opened


def expand_all_faqs(page):
    """Click every closed FAQ / accordion item, then force-open any that are left."""
    faq_selectors = [
        "[class*='faq' i] [aria-expanded='false']",
        "[id*='faq' i] [aria-expanded='false']",
        "[class*='accordion' i] [aria-expanded='false']",
        "[data-testid*='accordion' i] [aria-expanded='false']",
        "details:not([open]) > summary",
    ]
    clicked = 0
    for sel in faq_selectors:
        items = page.locator(sel)
        for i in range(items.count()):
            item = items.nth(i)
            try:
                if item.is_visible() and item.get_attribute("aria-expanded") != "true":
                    item.scroll_into_view_if_needed(timeout=2000)
                    item.click(timeout=2000)
                    clicked += 1
                    page.wait_for_timeout(300)
            except Exception:
                pass
    clicked += open_collapsible_containers(page)
    forced = page.evaluate(EXPAND_FAQS_JS)
    log(f"  FAQs opened: {clicked} clicked, {forced} forced open")
    page.wait_for_timeout(1000)


# ---------------------------------------------------------------------------
# File naming
# ---------------------------------------------------------------------------

def build_screenshot_path(name):
    return bridge.new_path(name)


def stamp_url(path, url=None):
    """Called after every screenshot: adds the URL bar and puts the file in the run."""
    bridge.saved(path, url)


# ---------------------------------------------------------------------------
# Helpers for element screenshots
# ---------------------------------------------------------------------------

# Hide sticky/fixed headers so they don't cover the element being captured
HIDE_STICKY_JS = """
(hide) => {
  if (hide) {
    document.querySelectorAll('body *').forEach(el => {
      const pos = getComputedStyle(el).position;
      if ((pos === 'fixed' || pos === 'sticky') && !el.hasAttribute('data-vm-hidden')) {
        el.setAttribute('data-vm-hidden', el.style.visibility || '');
        el.style.visibility = 'hidden';
      }
    });
  } else {
    document.querySelectorAll('[data-vm-hidden]').forEach(el => {
      el.style.visibility = el.getAttribute('data-vm-hidden');
      el.removeAttribute('data-vm-hidden');
    });
  }
}
"""


def hide_sticky(page, hide):
    try:
        page.evaluate(HIDE_STICKY_JS, hide)
    except Exception:
        pass


def wait_until_still(page, locator, tries=15):
    """Wait until the element stops moving / resizing (slides, lazy images)."""
    last = None
    for _ in range(tries):
        box = locator.bounding_box()
        page.wait_for_timeout(250)
        if box and box == locator.bounding_box() and box == last:
            return
        last = box
    return


# How much empty space there is above / below an element before the
# neighbouring block (the banner above, the footer below) starts.
FREE_SPACE_JS = r"""
el => {
  const r = el.getBoundingClientRect();
  const seen = n => { const b = n.getBoundingClientRect();
                      return b.height > 1 && b.width > 1 && getComputedStyle(n).visibility !== 'hidden'; };
  let up = 1e9, down = 1e9;
  for (let e = el; e && e !== document.body && (up === 1e9 || down === 1e9); e = e.parentElement) {
    if (up === 1e9) for (let p = e.previousElementSibling; p; p = p.previousElementSibling) {
      if (!seen(p)) continue;
      const b = p.getBoundingClientRect();
      if (b.bottom <= r.top + 1) { up = r.top - b.bottom; break; }
    }
    if (down === 1e9) for (let n = e.nextElementSibling; n; n = n.nextElementSibling) {
      if (!seen(n)) continue;
      const b = n.getBoundingClientRect();
      if (b.top >= r.bottom - 1) { down = b.top - r.bottom; break; }
    }
  }
  return {up, down};
}
"""


def element_screenshot(page, locator, name, pad=20, ready=None, top_from=None, keep=None):
    """Screenshot one element (a banner or a carousel section).

    Chrome's full-page screenshot stretches the window to the whole page height
    while it captures, and sections sized to the window then grow and push
    everything down - so the cut lands in the wrong place. Instead we only
    ever capture what is on the screen: scroll the element into view one
    screen at a time, capture each part and join them with PIL."""
    close_popups_quietly(page)
    park_mouse(page)
    locator.scroll_into_view_if_needed(timeout=5000)
    try:  # images inside the element finished loading
        locator.evaluate(
            "el => Promise.race([Promise.all([...el.querySelectorAll('img')]"
            ".filter(i => !i.complete).map(i => new Promise(r => { i.onload = i.onerror = r; }))),"
            " new Promise(r => setTimeout(r, 4000))])"
        )
    except Exception:
        pass
    wait_until_still(page, locator)

    view = page.evaluate("({w: document.documentElement.clientWidth, h: window.innerHeight})")
    # top_from: another element ABOVE this one (e.g. the tab buttons) - the
    # picture then runs from the top of that element down to the bottom of this one
    if top_from is not None and not top_from.count():
        top_from = None
    anchor = top_from or locator          # the element the picture starts at
    box = locator.evaluate(
        "(el, a) => { const r = el.getBoundingClientRect(), t = (a || el).getBoundingClientRect();"
        " const top = Math.min(r.top, t.top), x = Math.min(r.left, t.left),"
        "       right = Math.max(r.right, t.right);"
        " return {x: x, top: top + window.scrollY, width: right - x, height: r.bottom - top}; }",
        anchor.element_handle() if top_from is not None else None,
    )
    # the margin above / below stops where the next block starts, so a strip
    # of the banner above (or the footer below) doesn't sneak into the picture
    try:
        room = {"up": anchor.evaluate(FREE_SPACE_JS)["up"], "down": locator.evaluate(FREE_SPACE_JS)["down"]}
    except Exception:
        room = {"up": pad, "down": pad}
    pad_top = max(0, min(pad, room["up"]))
    pad_bottom = max(0, min(pad, room["down"]))
    left = max(box["x"] - pad, 0)
    width = min(box["width"] + 2 * pad, view["w"] - left)
    top = max(box["top"] - pad_top, 0)      # position on the page
    total = box["height"] + (box["top"] - top) + pad_bottom
    page_h = page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
    total = min(total, page_h - top)        # the margin can't go past the end of the page

    canvas, scale, done = None, None, 0
    for _ in range(50):  # safety limit
        if done >= total - 0.5:
            break
        # re-measure every time: if something above loads or collapses, the
        # section moves, and we follow it instead of cutting the wrong place
        top = max(anchor.evaluate("el => el.getBoundingClientRect().top + window.scrollY") - pad_top, 0)
        page.evaluate(f"window.scrollTo(0, {round(top + done)})")
        page.wait_for_timeout(350)
        now = page.evaluate(
            "([el]) => ({sy: window.scrollY, top: el.getBoundingClientRect().top + window.scrollY})",
            [anchor.element_handle()])
        top = max(now["top"] - pad_top, 0)
        y_on_screen = top + done - now["sy"]     # where the next strip starts on screen
        if y_on_screen >= view["h"] - 1:
            at_bottom = page.evaluate(
                "window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 1")
            if at_bottom:
                break     # end of the page: nothing more below to capture
            continue      # it moved while scrolling - scroll to it again
        if y_on_screen < -2:
            continue      # it moved while scrolling - scroll to it again
        y_on_screen = max(y_on_screen, 0)       # ignore sub-pixel rounding of the scroll
        h = min(view["h"] - y_on_screen, total - done)
        if h <= 1:
            break
        if ready:     # e.g. a sliding banner: make sure the right slide is showing
            ready()
        part = Image.open(io.BytesIO(page.screenshot(
            animations="disabled",
            clip={"x": left, "y": y_on_screen, "width": width, "height": h},
        ))).convert("RGB")
        if canvas is None:
            scale = part.width / width            # screen pixel ratio (e.g. 1.25 on Windows)
            canvas = Image.new("RGB", (part.width, round(total * scale)), "white")
        canvas.paste(part, (0, round(done * scale)))
        done += h

    path = build_screenshot_path(name)
    if canvas is None:  # fallback: Playwright's own element screenshot
        log("  (couldn't capture it strip by strip - using Playwright's element screenshot)")
        locator.screenshot(path=str(path), animations="disabled")
    else:
        canvas.save(path)
    if keep and not keep():       # e.g. the banner slid on: the caller takes it again
        bridge.discard(path)
        return None
    stamp_url(path)
    log(f"  Saved: {path.name}")
    return path


def close_popups_quietly(page):
    """Fast popup check used between carousel clicks."""
    if run_state.popups_paused:
        return
    try:
        btn = page.locator("#onetrust-accept-btn-handler")
        if btn.is_visible(timeout=200):
            btn.click(timeout=2000)
    except Exception:
        pass
    try:
        page.evaluate(REMOVE_POPUPS_JS)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Banner carousel: one screenshot per banner
# ---------------------------------------------------------------------------

# Which banner is showing right now (0-based), or -1 if we can't tell.
# 1) the pager button marked as current, 2) else the slide nearest the left edge.
ACTIVE_BANNER_JS = r"""
el => {
  const isOn = b => b.getAttribute('aria-current') && b.getAttribute('aria-current') !== 'false'
      || b.getAttribute('aria-selected') === 'true' || b.getAttribute('aria-pressed') === 'true'
      || /(^|[-_ ])(active|selected|current)\b/i.test(b.className || '')
      || /(^|[-_ ])(active|selected|current)\b/i.test((b.closest('li') || b).className || '');
  const pager = [...el.querySelectorAll("ul li[data-component-name='ListItem'] button")];
  const on = pager.map((b, i) => isOn(b) ? i : -1).filter(i => i >= 0);
  if (on.length === 1) return on[0];
  const slides = [...el.querySelectorAll('ul > li')].filter(li =>
      li.querySelector("[data-component-name='PartnerBannerApple'], h2"));
  if (!slides.length || (pager.length && slides.length !== pager.length)) return -1;  // cloned slides
  const left = el.getBoundingClientRect().left;
  let best = -1, dist = 1e9;
  slides.forEach((li, i) => {
    const r = li.getBoundingClientRect();
    if (r.width < 2) return;
    const d = Math.abs(r.left - left);
    if (d < dist) { dist = d; best = i; }
  });
  return best;
}
"""

PAUSE_BTN = ("button[aria-label*='pause' i], button[aria-label*='stop' i], "
             "button[title*='pause' i], button[class*='pause' i]")


def active_banner(carousel):
    try:
        return carousel.evaluate(ACTIVE_BANNER_JS)
    except Exception:
        return -1


def pause_banner_autoplay(carousel):
    """Sliding banners move on by themselves every few seconds. Press the
    pause button if there is one; we also re-check the slide right before
    every capture, so it still works when there's no pause button."""
    try:
        btn = carousel.locator(f"{PAUSE_BTN} >> visible=true").first
        if btn.count():
            btn.click(timeout=2000)
            log("    (paused the banner autoplay)")
    except Exception:
        pass


def screenshot_banners(page):
    carousels = page.locator("[data-component-name='BannerCarousel']")
    total = carousels.count()
    log(f"Banner carousels found: {total}")

    for c in range(total):
        carousel = carousels.nth(c)
        # Pager buttons under the banner (one per banner)
        pager = carousel.locator("ul li[data-component-name='ListItem'] button")
        slides = carousel.locator("ul > li").filter(
            has=page.locator("[data-component-name='PartnerBannerApple'], h2")
        )
        count = pager.count() or slides.count()
        if count <= 1:
            log(f"  Carousel {c + 1}: only one banner (not sliding) - already in the full page")
            continue
        prefix = f"{run_state.name}_banner" if total == 1 else f"{run_state.name}_banner_set_{c + 1:02d}"
        log(f"  Carousel {c + 1}: {count} banner(s)")
        try:
            carousel.scroll_into_view_if_needed(timeout=5000)
        except Exception:
            pass
        pause_banner_autoplay(carousel)

        for i in range(count):
            def go_to(i=i, force=False):
                """Show banner i. Clicking its pager button also restarts the
                autoplay timer, so we get the full few seconds to capture."""
                if not force and active_banner(carousel) == i:
                    return
                if pager.count():
                    pager.nth(i).click(timeout=3000)
                else:  # no pager: step with the arrows until banner i shows
                    for _ in range(count):
                        if active_banner(carousel) in (i, -1):
                            break
                        carousel.locator("#next-arrow").click(timeout=3000)
                        page.wait_for_timeout(700)
                page.wait_for_timeout(900)  # let the slide transition finish
                park_mouse(page)

            for attempt in range(3):
                try:
                    go_to(force=bool(pager.count()))
                    if element_screenshot(page, carousel, f"{prefix}_{i + 1:02d}", ready=go_to,
                                          keep=lambda i=i: active_banner(carousel) in (i, -1)):
                        break
                    log(f"    banner {i + 1} moved during the capture - taking it again")
                except Exception as e:
                    bridge.error(f"banner {i + 1}", e)
                    break


# ---------------------------------------------------------------------------
# Card carousels: screenshot each group of cards (dots or Next arrow)
# ---------------------------------------------------------------------------

# Mark each card carousel section with data-vm-carousel="<n>" so we can find it again
# Find every card carousel on the page and mark it data-vm-carousel="<n>".
# Works from the navigation (dots / Next / Previous) outwards, so it doesn't
# depend on how a page builds its cards:
#   nav button -> nearest parent that also holds the sliding track (an element
#   moved with transform / translate) -> that parent is the carousel section.
WITH_HEADING_JS = """
(attr) => {
  // Move the tag from a slider up to the box that also holds its section
  // heading ('Christmas phone deals' + the line under it), so the heading is
  // in every picture of that slider.
  const tagged = [...document.querySelectorAll('[' + attr + ']')];
  const isTrack = e => e.matches('[data-component-name="CardCarousel"]') ||
        [...e.querySelectorAll('[style*="translate"]')].some(t => t.children.length > 1);
  let moved = 0;
  for (const el of tagged) {
    const r0 = el.getBoundingClientRect();
    let target = null;
    for (let a = el.parentElement, k = 0; a && a !== document.body && k < 4; a = a.parentElement, k++) {
      if (a.closest('[role="tabpanel"]') !== el.closest('[role="tabpanel"]')) break;
      // only this slider inside (no other tagged / sliding block)
      const others = [...a.querySelectorAll('[data-component-name="CardCarousel"], [' + attr + ']')]
                       .filter(o => o !== el && !el.contains(o) && !o.contains(el));
      if (others.length) break;
      if (a.getBoundingClientRect().height > r0.height + 600) break;   // not a whole page
      const h = [...a.querySelectorAll('h1, h2, h3')].find(h =>
          !el.contains(h) && h.offsetParent &&
          !h.closest('[data-component-name="CardBuilder"], [data-component-name$="Card"]') &&
          (h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) && h.innerText.trim());
      if (h) { target = a; break; }
    }
    if (target && !target.hasAttribute(attr)) {
      target.setAttribute(attr, el.getAttribute(attr));
      el.removeAttribute(attr);
      moved++;
    }
  }
  return moved;
}
"""


def include_section_heading(page, attr):
    try:
        page.evaluate(WITH_HEADING_JS, attr)
    except Exception:
        pass


TAG_CARD_CAROUSELS_JS = """
(rootSel) => {
  // Vodafone reuses the same ids (tab0-tab, tab1-tab) in every tab set, so a
  // tab's panel is the element with that id that sits closest to the tab itself
  function panelOf(tab) {
    const id = tab.getAttribute('aria-controls');
    if (!id) return null;
    for (let n = tab.parentElement; n; n = n.parentElement) {
      const p = [...n.querySelectorAll('[id]')].find(e => e.id === id);
      if (p) return p;
    }
    return null;
  }
  
  document.querySelectorAll('[data-vm-carousel]').forEach(e => e.removeAttribute('data-vm-carousel'));
  const root = rootSel ? document.querySelector(rootSel) : document;
  const info = {navButtons: 0, skippedInTabs: 0, noTrack: 0, tooSmall: 0, fromGrid: 0};
  if (!root) return {count: 0, info};
  const excluded = el => el.closest('header, nav, footer, [data-component-name="BannerCarousel"], ' +
                                    '[role="dialog"], [aria-haspopup="true"]');
  const visible = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };

  // Tab panels are done tab by tab (screenshot_tabs) - but ONLY skip them here
  // if their tab buttons are really on the page, otherwise nobody would capture them
  const panels = [...document.querySelectorAll('[role="tablist"]')]
    .filter(l => !excluded(l) && visible(l))
    .flatMap(l => [...l.querySelectorAll('[role="tab"][aria-controls]')])
    .map(panelOf)
    .filter(Boolean);
  // (a "panel" that is most of the page is a wrong match, not a real tab panel)
  const inPanel = el => panels.some(p => p.contains(el) && p.offsetHeight < document.body.scrollHeight * 0.8);

  const navRe = /group of slides|go to slide|slide \\d|^next|^previous|^prev/i;
  // the strip of cards that moves: slid with transform, or scrolled sideways
  const scrollsSideways = t => t.children.length > 1 && t.scrollWidth > t.clientWidth + 20 &&
      ['auto', 'scroll', 'hidden'].includes(getComputedStyle(t).overflowX);
  const hasTrack = el =>
      [...el.querySelectorAll('[style*="transform"], [style*="translate"]')].some(t => t.children.length > 1) ||
      scrollsSideways(el) || [...el.querySelectorAll('*')].some(scrollsSideways);
  let navButtons = [...root.querySelectorAll('button[aria-label], [role="button"][aria-label]')]
    .filter(b => navRe.test(b.getAttribute('aria-label').trim()) && !excluded(b) && visible(b));
  info.navButtons = navButtons.length;
  if (!rootSel) {
    const before = navButtons.length;
    navButtons = navButtons.filter(b => !inPanel(b));
    info.skippedInTabs = before - navButtons.length;
  }

  const sections = [];
  const add = el => {
    const r = el.getBoundingClientRect();
    if (r.width < 200 || r.height < 100) { info.tooSmall++; return; }  // hidden copy / too small
    if (!sections.includes(el)) sections.push(el);
  };
  // 1) from each dot / arrow, go up to the box that holds the sliding cards
  for (const b of navButtons) {
    let el = b.parentElement;
    for (let k = 0; k < 10 && el && el !== document.body; k++, el = el.parentElement) {
      if (hasTrack(el)) break;
    }
    if (!el || el === document.body || !hasTrack(el)) { info.noTrack++; continue; }
    const grid = el.closest('[data-component-name="SimpleGrid"]');
    if (grid && grid.contains(b) && grid.offsetHeight < el.offsetHeight * 1.5) el = grid;
    add(el);
  }
  // 2) also Vodafone's own layout: a SimpleGrid holding cards and dots/arrows
  const cardSel = '[data-component-name="DiscoveryCard"], [data-component-name="CardBuilder"]';
  [...root.querySelectorAll('[data-component-name="SimpleGrid"]')]
    .filter(g => g.querySelector(cardSel) && !excluded(g) && visible(g) &&
                 [...g.querySelectorAll('button[aria-label]')].some(b => navRe.test(b.getAttribute('aria-label').trim())))
    .filter(g => rootSel || !inPanel(g))
    .forEach(g => { if (!sections.some(s => s.contains(g) || g.contains(s))) { info.fromGrid++; add(g); } });

  // one carousel can be reached from several buttons: keep the innermost box only
  const unique = sections.filter(sct => !sections.some(o => o !== sct && sct.contains(o)));
  unique.sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING) ? -1 : 1);
  unique.forEach((g, i) => g.setAttribute('data-vm-carousel', String(i + 1)));
  return {count: unique.length, info};
}
"""


def card_track_position(section):
    """Read the carousel track's transform so we know when it stops moving."""
    try:
        return section.evaluate(
            "el => [...el.querySelectorAll('[style*=\"transform\"]')].map(t => t.style.transform)"
            ".concat([el, ...el.querySelectorAll('*')].filter(t => t.scrollWidth > t.clientWidth + 20)"
            ".map(t => t.scrollLeft)).join('|')"
        )
    except Exception:
        return ""


# What a slider holds: the text and pictures of all its cards (every group,
# not just the one showing). Two sliders with the same fingerprint are the
# same slider - e.g. one that sits under the tabs and shows on every tab.
SLIDER_FINGERPRINT_JS = r"""
el => {
  const t = el.querySelector('[style*="translate"]') || el;
  const text = (t.textContent || '').replace(/\s+/g, ' ').trim();
  const pics = [...t.querySelectorAll('img')].map(i => (i.getAttribute('src') || '').split('?')[0]).join(',');
  return text + '#' + pics;
}
"""


def already_captured(locator, seen):
    """True if this slider's cards were already captured (seen = set of fingerprints).
    A slider with even one different card counts as new."""
    if seen is None:
        return False
    try:
        fp = locator.evaluate(SLIDER_FINGERPRINT_JS)
    except Exception:
        return False
    if fp in seen:
        return True
    seen.add(fp)
    return False


def screenshot_card_carousels(page, root=None, prefix=None, skip_first=False, seen=None, top_from=None):
    """root: CSS selector to look inside only (e.g. one tab panel).
    prefix: start of the file names (default: the page name).
    skip_first: no picture of group 1 (it is already in the full-page picture)."""
    prefix = prefix or run_state.name
    result = page.evaluate(TAG_CARD_CAROUSELS_JS, root)
    include_section_heading(page, "data-vm-carousel")
    total, info = result["count"], result["info"]
    log(f"Card carousels found{' in this tab' if root else ''}: {total}")
    if info["skippedInTabs"]:
        log(f"  ({info['skippedInTabs']} dot/arrow button(s) are inside tabs - captured tab by tab)")
    if total == 0 and info["navButtons"] - info["skippedInTabs"] > 0:
        log(f"  Note: {info['navButtons']} dot/arrow button(s) on the page but no carousel captured "
              f"(no sliding track: {info['noTrack']}, too small/hidden: {info['tooSmall']})")
    used_names = set()

    for c in range(1, total + 1):
        section = page.locator(f"[data-vm-carousel='{c}']")
        name = f"{prefix}_cards_{c:02d}"
        # Name the section after its own heading (the h2 just above it).
        # Headings inside cards or inside another carousel are ignored.
        try:
            heading = section.evaluate(
                """el => {
                  const skip = h => !h.offsetParent ||  // not visible
                      h.closest('[data-component-name="DiscoveryCard"],[data-component-name="CardBuilder"],' +
                                '[data-component-name="BannerCarousel"],li') ||
                      (h.closest('[data-vm-carousel]') && h.closest('[data-vm-carousel]') !== el);
                  // 1) a heading inside the section itself (before its cards)
                  const own = [...el.querySelectorAll('h1,h2')].filter(h => !skip(h) && h.textContent.trim());
                  if (own.length) return own[0].textContent.trim();
                  // 2) otherwise the closest heading above it
                  let n = el;
                  for (let k = 0; k < 6 && n; k++) {
                    let prev = n.previousElementSibling;
                    while (prev) {
                      // stop at another carousel section: its heading isn't ours
                      if (prev.matches('[data-vm-carousel], [data-component-name="BannerCarousel"]') ||
                          prev.querySelector('[data-vm-carousel], [data-component-name="BannerCarousel"]')) return '';
                      const hs = [...(prev.matches('h1,h2') ? [prev] : prev.querySelectorAll('h1,h2'))]
                                   .filter(h => !skip(h) && h.textContent.trim());
                      if (hs.length) return hs[hs.length - 1].textContent.trim();
                      prev = prev.previousElementSibling;
                    }
                    n = n.parentElement;
                  }
                  return '';
                }"""
            )
            slug = slugify(heading)
            if slug and slug in prefix:   # heading already in the name (e.g. inside a tab)
                name = prefix
            elif slug:
                name = f"{prefix}_{slug}"
        except Exception:
            pass

        if already_captured(section, seen):
            log(f"  Carousel {c} ({name}): same cards as before (shown on every tab) - skipped")
            continue

        if name in used_names:  # two sections with the same heading
            name = f"{name}_{c:02d}"
        used_names.add(name)

        dots = section.locator(
            "button[aria-label*='group of slides' i], button[aria-label*='go to slide' i]")
        dot_count = dots.count()

        if dot_count:
            log(f"  Carousel {c} ({name}): {dot_count} group(s) via dots")
            try:  # always start from the first group
                dots.nth(0).click(timeout=3000)
                page.wait_for_timeout(900)
            except Exception:
                pass
            for i in range(dot_count):
                try:
                    if i > 0:
                        dots.nth(i).click(timeout=3000)
                        page.wait_for_timeout(900)
                    elif skip_first:
                        continue
                    element_screenshot(page, section, f"{name}_{i + 1:02d}", top_from=top_from)
                except Exception as e:
                    bridge.error(f"{name} group {i + 1}", e)
        else:
            # No dots: keep pressing Next until the cards stop moving
            next_btn = section.locator("button[aria-label='Next']").first
            log(f"  Carousel {c} ({name}): using Next arrow")
            if not skip_first:
                element_screenshot(page, section, f"{name}_01", top_from=top_from)
            for i in range(2, 21):
                try:
                    if not next_btn.is_visible() or next_btn.is_disabled():
                        break
                    before = card_track_position(section)
                    next_btn.click(timeout=3000)
                    page.wait_for_timeout(900)
                    if card_track_position(section) == before:
                        break
                    element_screenshot(page, section, f"{name}_{i:02d}", top_from=top_from)
                except Exception as e:
                    log(f"  Stopped at group {i}: {e}")
                    break


# ---------------------------------------------------------------------------
# Tabs (e.g. "Pay monthly phones" | "Pay as you go phones"): each tab is
# clicked, the tab section is captured, then every group of cards in it
# ---------------------------------------------------------------------------

TAG_TABLISTS_JS = """
() => {
  document.querySelectorAll('[data-vm-tablist],[data-vm-tabsection]').forEach(e => {
    e.removeAttribute('data-vm-tablist'); e.removeAttribute('data-vm-tabsection'); });
  const lists = [...document.querySelectorAll('[role="tablist"]')].filter(l =>
    !l.closest('header, nav, footer, [role="dialog"]') && l.getBoundingClientRect().width > 0 &&
    l.querySelector('[role="tab"]'));
  lists.forEach((l, i) => l.setAttribute('data-vm-tablist', String(i + 1)));
  return lists.length;
}
"""

# the box holding the tab buttons AND the open panel (what we screenshot)
TAG_TAB_SECTION_JS = """
([listSel, index]) => {
  // Vodafone reuses the same ids (tab0-tab, tab1-tab) in every tab set, so a
  // tab's panel is the element with that id that sits closest to the tab itself
  function panelOf(tab) {
    const id = tab.getAttribute('aria-controls');
    if (!id) return null;
    for (let n = tab.parentElement; n; n = n.parentElement) {
      const p = [...n.querySelectorAll('[id]')].find(e => e.id === id);
      if (p) return p;
    }
    return null;
  }
  
  const list = document.querySelector(listSel);
  const tab = list && list.querySelectorAll('[role="tab"]')[index];
  if (!tab) return {section: false, panel: false};
  document.querySelectorAll('[data-vm-tabsection],[data-vm-tabpanel]').forEach(e => {
    e.removeAttribute('data-vm-tabsection'); e.removeAttribute('data-vm-tabpanel'); });
  const panel = panelOf(tab);
  let el = list;
  if (panel) {
    panel.setAttribute('data-vm-tabpanel', '1');
    while (el && !el.contains(panel)) el = el.parentElement;
  }
  if (el) el.setAttribute('data-vm-tabsection', '1');
  return {section: !!el, panel: !!panel};
}
"""


def tab_label(tab):
    return tab.evaluate(
        "b => ((b.querySelector('[data-text]') || {}).getAttribute ? "
        "b.querySelector('[data-text]').getAttribute('data-text') : b.innerText)"
        ".replace(/tab \\d+ of \\d+/i, '').trim()"
    )


# heading of the section a tab set belongs to (the closest h2 above it)
TAB_HEADING_JS = """
(listSel) => {
  let n = document.querySelector(listSel);
  for (let k = 0; k < 8 && n; k++, n = n.parentElement) {
    let prev = n.previousElementSibling;
    while (prev) {
      const hs = [...(prev.matches('h1,h2') ? [prev] : prev.querySelectorAll('h1,h2'))]
                   .filter(h => h.offsetParent && h.textContent.trim() &&
                                !h.closest('[data-component-name="CardBuilder"],[data-component-name="DiscoveryCard"]'));
      if (hs.length) return hs[hs.length - 1].textContent.trim();
      prev = prev.previousElementSibling;
    }
  }
  return '';
}
"""


def screenshot_tabs(page):
    total = page.evaluate(TAG_TABLISTS_JS)
    log(f"Tab sets found: {total}")
    used_names = set()
    for t in range(1, total + 1):
        list_sel = f"[data-vm-tablist='{t}']"
        tabs = page.locator(f"{list_sel} [role='tab']")
        count = tabs.count()
        labels = [tab_label(tabs.nth(i)) for i in range(count)]
        heading = slugify(page.evaluate(TAB_HEADING_JS, list_sel))
        log(f"  Tab set {t}{' (' + heading + ')' if heading else ''}: {labels}")
        for i in range(count):
            tab, label = tabs.nth(i), labels[i] or f"tab_{i + 1}"
            name = "_".join(filter(None, [run_state.name, heading, slugify(label)]))
            if name in used_names:  # two tab sets with the same heading and tab names
                name = f"{name}_set_{t:02d}"
            used_names.add(name)
            try:
                close_popups_quietly(page)
                tab.scroll_into_view_if_needed(timeout=5000)
                tab.click(timeout=5000)
                page.wait_for_timeout(1500)  # panel switches, cards load
                found = page.evaluate(TAG_TAB_SECTION_JS, [list_sel, i])
                # 1) the tab section: tab buttons + the cards now showing
                if found["section"]:
                    element_screenshot(page, page.locator("[data-vm-tabsection='1']"), name)
                # 2) every LATER group of cards inside this tab's own panel
                if found["panel"]:
                    # the tab buttons ('Pay monthly deals | Pay as you go deals') go
                    # at the top of every card-group picture, so you can see which tab it is
                    # group 1 is already in the tab picture above, so start from group 2
                    screenshot_card_carousels(page, root="[data-vm-tabpanel='1']", prefix=name,
                                              top_from=page.locator(list_sel).first, skip_first=True)
            except Exception as e:
                bridge.error(f"tab {label}", e)
        try:  # leave the first tab selected again
            tabs.nth(0).click(timeout=3000)
            page.wait_for_timeout(800)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Accordion items one by one (Legal terms -> Legal small print, Apple
# Intelligence terms, ...): open one, screenshot it, close it, next
# ---------------------------------------------------------------------------

# force one item open / closed (only used if clicking doesn't work)
FORCE_ITEM_JS = """
([index, open]) => {
  const box = document.querySelectorAll('[data-component-name="CollapsibleContainer"]')[index];
  if (!box) return false;
  const panel = box.querySelector(':scope > :is(button, summary) ~ div [class*="rah-"]') ||
                box.querySelector(':scope > :is(button, summary) ~ div [aria-hidden]');
  if (box.tagName === 'DETAILS') box.open = open;
  if (!panel) return true;
  panel.setAttribute('aria-hidden', open ? 'false' : 'true');
  panel.style.height = open ? 'auto' : '0px';
  panel.style.overflow = open ? 'visible' : 'hidden';
  if (open) panel.classList.remove('rah-static--height-zero');
  else panel.classList.add('rah-static--height-zero');
  [...panel.children].forEach(d => d.style.display = open ? 'block' : 'none');
  return true;
}
"""

# title of the item + heading of the accordion it belongs to (e.g. "Legal terms")
ITEM_INFO_JS = """
(index) => {
  const box = document.querySelectorAll('[data-component-name="CollapsibleContainer"]')[index];
  const title = (box.querySelector(':scope > summary, button') || box).innerText.trim().split('\\n')[0];
  let section = '';
  let n = box.closest('[data-component-name="Accordion"]') || box;
  for (let k = 0; k < 6 && n && !section; k++, n = n.parentElement) {
    let prev = n.previousElementSibling;
    while (prev && !section) {
      const h = prev.matches('h1,h2') ? prev : prev.querySelector('h1,h2');
      if (h && h.offsetParent && h.textContent.trim()) section = h.textContent.trim();
      prev = prev.previousElementSibling;
    }
  }
  // accordions inside a product card ("See price breakdown" ...) are not wanted
  const inCard = !!box.closest('[data-component-name="CardBuilder"], [data-component-name*="ProductCard" i], ' +
                               '[data-component-name="DiscoveryCard"], article, [role="dialog"]');
  return {title, section, inCard, visible: box.getBoundingClientRect().width > 0};
}
"""


def screenshot_accordion_items(page, url=None, sections=None):
    """Open accordion items one at a time, screenshot each, close it.
    url: reload this page first (needed when the full-page step opened them all).
    sections: only items under a heading containing one of these words
    (e.g. ["frequently asked", "faq", "legal"]), matched against the
    item title or its section heading. Items inside product
    cards (like "See price breakdown") are always skipped."""
    log(f"Accordion items one by one{' (only under: ' + ', '.join(sections) + ')' if sections else ''}...")
    if url:
        # fresh page: every item starts closed
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        wait_for_page(page)
        close_popups(page)
        scroll_whole_page(page)
        close_popups(page)

    boxes = page.locator("[data-component-name='CollapsibleContainer']")
    total = boxes.count()
    log(f"  Accordion items found: {total}")
    hide_sticky(page, True)
    used = set()
    for i in range(total):
        box = boxes.nth(i)
        try:
            info = page.evaluate(ITEM_INFO_JS, i)
            if not info["visible"] or info["inCard"]:
                continue
            # match the words against the item's own title AND its section heading
            # (the Legal box has no heading: its items are "Legal small print",
            # "Samsung Galaxy AI terms and conditions")
            where = (info["section"] + " " + info["title"]).lower()
            if sections and not any(w.lower() in where for w in sections):
                log(f"    skipped: '{info['title']}' [{info['section']}]")
                continue
            log(f"    [{info['section']}]")
            # page name + item title only (the nearest heading can be a phone name
            # like "Apple iPhone 18 Pro Max", which has nothing to do with the item)
            name = "_".join(filter(None, [run_state.name, slugify(info["title"])]))
            if name in used:
                name = f"{name}_{i + 1:02d}"
            used.add(name)

            btn = box.locator(":scope > summary, button").first
            forced = False
            if collapsible_is_closed(box):
                btn.scroll_into_view_if_needed(timeout=5000)
                btn.click(timeout=5000)
                page.wait_for_timeout(900)          # opening animation
            if collapsible_is_closed(box):           # click didn't open it
                forced = page.evaluate(FORCE_ITEM_JS, [i, True])
                page.wait_for_timeout(300)
            log(f"    '{info['title']}'")
            run_state.accordion = True
            try:
                element_screenshot(page, box, name)
            finally:
                run_state.accordion = False

            # close it again before the next one
            if forced:
                page.evaluate(FORCE_ITEM_JS, [i, False])
            elif not collapsible_is_closed(box):
                btn.click(timeout=5000)
                page.wait_for_timeout(700)
                if not collapsible_is_closed(box):
                    page.evaluate(FORCE_ITEM_JS, [i, False])
        except Exception as e:
            bridge.error(f"accordion item {i + 1}", e)
    hide_sticky(page, False)


# ---------------------------------------------------------------------------
# Top menu (mega nav): hover each item and screenshot its dropdown
# ---------------------------------------------------------------------------

def slugify(text):
    slug = "".join(ch if (ch.isascii() and ch.isalnum()) else "_" for ch in text.lower())
    return "_".join(filter(None, slug.split("_")))[:40]


# Only the main menu list: Phones and devices, SIM Only, Broadband, TV,
# Why Vodafone, Support, Christmas deals. Each of these buttons has its name in
# <div data-meganav-ref="0">, <div data-meganav-ref="1"> ... right inside it.
# (Basket, Search and "Your account options" are left out.)
MAIN_MENU_BUTTONS = "button[aria-haspopup='true']:has(> span > div[data-meganav-ref])"


def top_menu_buttons(page):
    """The main menu items, in the order they appear."""
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(500)
    buttons = page.locator(MAIN_MENU_BUTTONS)
    found = []
    for i in range(buttons.count()):
        btn = buttons.nth(i)
        try:
            if not btn.is_visible():
                continue
            label = btn.locator("div[data-meganav-ref]").first.inner_text(timeout=2000).strip()
            if label:
                found.append((label, btn))
        except Exception:
            pass
    return found


def menu_panel(btn):
    """The dropdown panel that belongs to a menu button."""
    return btn.locator("span[width]").first


def click_popups_closed(page):
    """Close popups by CLICKING their buttons only - nothing is deleted from
    the page, so the menu and its dropdown layer stay intact."""
    for sel in POPUP_CLOSE_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=300):
                loc.click(timeout=2000)
                page.wait_for_timeout(400)
        except Exception:
            pass


def panel_is_open(page, btn):
    """True once the menu's dropdown panel is really showing."""
    panel = menu_panel(btn)
    try:
        if not panel.count() or not panel.is_visible():
            return False
        box = panel.bounding_box()
        return bool(box and box["height"] > 50)
    except Exception:
        return False


def open_menu(page, btn):
    """Hover a main menu item with the real mouse until its dropdown shows.
    Returns True if the dropdown is open."""
    viewport = page.viewport_size or {"width": 1920, "height": 1080}
    # move the mouse away first so any other dropdown closes
    page.mouse.move(viewport["width"] // 2, viewport["height"] - 5)
    page.wait_for_timeout(600)

    name = btn.locator("div[data-meganav-ref]").first
    box = name.bounding_box()
    if not box:
        return False
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=5)
    for _ in range(15):  # up to ~3s for the dropdown to open
        if panel_is_open(page, btn):
            return True
        page.wait_for_timeout(200)
    try:
        name.click(timeout=3000)  # some menus only open on click
        page.wait_for_timeout(1500)
    except Exception:
        pass
    return panel_is_open(page, btn)


def screenshot_menus(page, url):
    # Start from a fresh copy of the home page: the earlier steps removed
    # popup layers, hid fixed elements and scrolled, which breaks the menu.
    log("Reloading the home page for the menu screenshots...")
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except PWTimeout:
        pass
    page.wait_for_timeout(2500)
    click_popups_closed(page)

    viewport = page.viewport_size or {"width": 1920, "height": 1080}
    items = top_menu_buttons(page)
    log(f"Menu items found: {len(items)} -> {[label for label, _ in items]}")
    if not items:
        log("  The main menu isn't showing on the page (only the compact header).")
        log(f"  Window size is {viewport['width']}x{viewport['height']} - try a wider window.")
        return

    for i, (label, btn) in enumerate(items, start=1):
        try:
            if not open_menu(page, btn):
                log(f"  '{label}': dropdown didn't open - no screenshot saved")
                continue

            page.wait_for_timeout(1000)  # let the images in the dropdown load

            # capture from the top of the page down to the bottom of the dropdown
            pbox = menu_panel(btn).bounding_box()
            height = max(viewport["height"], int(pbox["y"] + pbox["height"] + 24))
            path = build_screenshot_path(f"{run_state.prefix}_menu_{i:02d}_{slugify(label)}")
            page.screenshot(
                path=str(path),
                full_page=True,
                clip={"x": 0, "y": 0, "width": viewport["width"], "height": height},
            )
            stamp_url(path)
            log(f"  '{label}' -> {path.name}")
        except Exception as e:
            bridge.error(f"menu {label}", e)

    # close the last dropdown
    page.mouse.move(viewport["width"] // 2, viewport["height"] - 5)
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)


def item_after_support(page):
    """The main menu item that comes after 'Support' (e.g. 'Christmas deals'),
    as (label, button), or None."""
    page.evaluate("window.scrollTo(0, 0)")
    click_popups_closed(page)
    items = top_menu_buttons(page)
    labels = [label.strip().lower() for label, _ in items]
    if "support" not in labels:
        log("  'Support' isn't in the menu - nothing to do")
        return None
    after = labels.index("support") + 1
    if after >= len(items):
        log("  Nothing after 'Support' in the menu - nothing to do")
        return None
    return items[after]


def dropdown_links(btn):
    """The links listed in a menu dropdown, in order, as (text, href).
    Only the menu list itself (links with data-meganav-ref), not the promo picture."""
    links = menu_panel(btn).locator("a[data-meganav-ref]")
    found = []
    for i in range(links.count()):
        a = links.nth(i)
        try:
            if not a.is_visible():
                continue
            text = " ".join(a.inner_text().split())
            href = a.get_attribute("href")
            if text and href and href not in [h for _, h in found]:
                found.append((text, href))
        except Exception:
            pass
    return found


def links_after_support(page, url):
    """Hover the item after 'Support' and list the pages to capture from its
    dropdown: the first link with 'deals' in its name first, then every other link."""
    log("Looking for a menu item after 'Support'...")
    found = item_after_support(page)
    if not found:
        return []
    label, btn = found
    log(f"  Menu item after 'Support': '{label}'")
    if not open_menu(page, btn):
        log(f"  '{label}': dropdown didn't open - can't read its links")
        return []
    links = dropdown_links(btn)
    deals = [l for l in links if re.search(r"deals", l[0], re.I)]
    if not deals:
        log(f"  No link with 'deals' in the '{label}' dropdown - nothing to open")
        return []
    ordered = [deals[0]] + [l for l in links if l != deals[0]]
    log(f"  Links to capture: {[t for t, _ in ordered]}")
    return ordered


def open_link_from_menu(page, text, href, home):
    """From the home page: hover the item after 'Support' and click the link.
    Falls back to opening the address directly."""
    log(f"Opening '{text}' from the menu...")
    page.goto(home, wait_until="domcontentloaded", timeout=60000)  # back to the home page
    wait_for_page(page)
    clicked = False
    found = item_after_support(page)
    if found:
        label, btn = found
        if open_menu(page, btn):
            link = menu_panel(btn).locator(f"a[data-meganav-ref][href='{href}']").first
            try:
                with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
                    link.click(timeout=5000)
                clicked = True
            except Exception:
                pass
    if not clicked:
        log(f"  Couldn't click it in the menu - opening {href}")
        page.goto(href, wait_until="domcontentloaded", timeout=60000)
    wait_for_page(page)
    close_popups(page)
    log(f"  Now on: {page.url}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def wait_for_page(page):
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except PWTimeout:
        pass
    page.wait_for_timeout(2000)


# ---------------------------------------------------------------------------
# Phone lists: brand logo (Apple / Samsung ...) and the Filters popup
# ---------------------------------------------------------------------------

BRAND_LOGO_SEL = "[data-selector^='brand-filter__']"


def choose_brand(page, brand):
    """Click the brand's logo above the phone list (e.g. Apple) and wait for
    the list of only that brand's phones."""
    log(f"Choosing brand '{brand}'...")
    want = brand.lower()
    found = page.evaluate(
        r"""([sel, want]) => {
             document.querySelectorAll('[data-vm-brand]').forEach(e => e.removeAttribute('data-vm-brand'));
             const name = e => [e.getAttribute('data-selector'), e.getAttribute('aria-label'), e.innerText,
                                ...[...e.querySelectorAll('img')].map(i => i.alt), e.getAttribute('href')]
                               .filter(Boolean).join(' ').toLowerCase();
             const seen = e => e.getBoundingClientRect().width > 0;
             let hit = [...document.querySelectorAll(sel)].filter(seen).find(e => {
                 const ds = (e.getAttribute('data-selector') || '').toLowerCase();
                 return ds.split('__').pop() === want || name(e).includes(want); });
             if (!hit)   // fallback: a link to the brand's list page
                 hit = [...document.querySelectorAll(`a[href*="/pay-monthly-contracts/${want}"]`)]
                       .filter(seen).find(a => !a.closest('header, nav, footer') &&
                                               new URL(a.href).pathname.replace(/\/$/, '').endsWith('/' + want));
             if (!hit) return false;
             hit.setAttribute('data-vm-brand', '1');
             return true;
           }""", [BRAND_LOGO_SEL, want])
    if not found:
        log(f"  Brand logo '{brand}' not found - taking the list as it is")
        return False
    logo = page.locator("[data-vm-brand='1']").first
    before = page.url
    logo.scroll_into_view_if_needed(timeout=5000)
    park_mouse(page)
    logo.click(timeout=5000)
    try:
        page.wait_for_url(lambda u: u != before, timeout=8000)
    except Exception:
        pass               # some lists filter in place without changing the address
    wait_for_page(page)
    page.wait_for_timeout(1500)
    log(f"  Brand list: {page.url}")
    return True


def apply_list_filter(page, group, value):
    """'Filters' button -> in the popup tick e.g. Condition: New -> 'Apply'."""
    log(f"Filters: {group} = '{value}'...")
    try:
        btn = page.locator("button[data-selector='filter-button'] >> visible=true").first
        if not btn.count():
            btn = page.locator("button[aria-label='Filters'] >> visible=true").first
        btn.scroll_into_view_if_needed(timeout=5000)
        btn.click(timeout=5000)
        flyout = page.locator("[data-selector='filter-flyout']").first
        flyout.wait_for(state="visible", timeout=8000)
        box = page.locator(f"input[name='{group}'][value='{value}' i]").first
        if not box.count():   # match by the label text instead (e.g. 'New')
            box = flyout.locator(f"fieldset#{group} label").filter(
                has_text=re.compile(rf"^\s*{re.escape(value)}\s*$", re.I)).locator("input").first
        if not box.is_checked():
            page.locator(f"label:has(input[name='{group}'][value='{value}' i])").first.click(timeout=5000)
            page.wait_for_timeout(400)
        if not box.is_checked():
            box.check(force=True, timeout=3000)
        page.locator("[data-selector='filter-flyout-apply-button']").first.click(timeout=5000)
        try:
            flyout.wait_for(state="hidden", timeout=8000)
        except Exception:
            close = page.locator("button[aria-label^='Close phone-list-filter' i]").first
            if close.count():
                close.click(timeout=3000)
        wait_for_page(page)
        page.wait_for_timeout(1500)
        log(f"  Applied: {group} = {value}")
        return True
    except Exception as e:
        log(f"  Could not apply the filter ({str(e).splitlines()[0]}) - taking the list as it is")
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return False


def capture_page(page, options=None):
    """Everything we capture on any page:
    1) full page (popups closed, FAQs / Terms / Legal terms opened)
    2) each banner, 3) every group of cards in every card carousel,
    4) every tab: the tab section, then every group of cards in that tab.
    options["load_all"]: first keep loading products until all are there."""
    options = options or {}
    if options.get("colour"):
        ensure_phone_page(page)          # the site sometimes shows an error page first
    log("Closing popups...")
    close_popups(page)

    if options.get("colour"):
        log(f"Choosing colour '{options['colour']}'...")
        select_colour(page, options["colour"])
        close_popups(page)

    if options.get("brand"):
        choose_brand(page, options["brand"])
        close_popups(page)
    if options.get("condition"):
        apply_list_filter(page, "condition", options["condition"])
        close_popups(page)

    log("Scrolling to load the full page...")
    scroll_whole_page(page)
    close_popups(page)
    if options.get("load_all"):
        load_all_products(page)
        close_popups(page)

    if options.get("page_only"):
        pass                             # just the list - FAQs are done on the Pay monthly page
    elif options.get("accordions_one_by_one"):
        log("FAQs / Legal terms open one at a time here - captured one by one right after the full page")
    else:
        log("Opening FAQs and terms...")
        expand_all_faqs(page)
        close_popups(page)
        if options.get("wait_for_sections"):
            wait_for_sections_to_load(page)
            close_popups(page)

    path = build_screenshot_path(run_state.name)
    full_page_screenshot(page, path)
    stamp_url(path)
    log(f"Saved: {path.name}")
    if options.get("page_only"):
        return

    if options.get("accordions_one_by_one"):
        # right after the full page: FAQs / Legal terms one by one
        # (nothing was opened yet, so no reload needed - keeps all loaded products)
        sections = options["accordions_one_by_one"]
        screenshot_accordion_items(page, sections=sections if isinstance(sections, list) else None)

    hide_sticky(page, True)
    if not options.get("no_banners"):
        screenshot_banners(page)
    if options.get("later_groups_only"):
        # card sliders: only the groups AFTER the first (group 1 is in the full page)
        later_card_groups(page)
    else:
        screenshot_card_carousels(page)
    if not options.get("no_tabs"):
        screenshot_tabs(page)  # each tab: tab section + every group of its cards
    hide_sticky(page, False)

    if options.get("offer_popups"):
        screenshot_offer_popups(page, options["offer_popups"])
    for prefix, sel in options.get("more_popups", []):
        screenshot_offer_popups(page, sel, prefix)


# ---------------------------------------------------------------------------
# Long product lists: load every product, then a full-page picture of it all
# ---------------------------------------------------------------------------

LOAD_MORE_JS = """
() => {
  // a visible "Load more / Show more / View more" button outside header/footer
  const re = /^(load|show|view|see) more/i;
  const b = [...document.querySelectorAll('button, a[role="button"]')].find(el =>
    re.test((el.innerText || el.getAttribute('aria-label') || '').trim()) &&
    !el.closest('header, nav, footer, [role="dialog"], [data-component-name="CollapsibleContainer"]') &&
    !el.disabled && el.getAttribute('aria-disabled') !== 'true' &&
    el.getBoundingClientRect().height > 0);
  if (!b) return '';
  b.setAttribute('data-vm-loadmore', '1');
  return (b.innerText || b.getAttribute('aria-label')).trim();
}
"""


def count_products(page):
    return page.evaluate(
        "document.querySelectorAll('[data-component-name=\"CardBuilder\"],"
        " [data-component-name=\"ProductCard\"], [data-testid*=\"product\" i], article').length")


def load_all_products(page, max_rounds=80):
    """Keep scrolling to the bottom (and clicking Load more) until the page
    stops growing and no new products appear."""
    log("Loading every product (scrolling to the bottom until nothing new loads)...")
    still = 0
    last = (0, 0)
    for r in range(max_rounds):
        close_popups_quietly(page)
        label = page.evaluate(LOAD_MORE_JS)
        if label:
            try:
                btn = page.locator("[data-vm-loadmore='1']").first
                btn.scroll_into_view_if_needed(timeout=5000)
                btn.click(timeout=5000)
                log(f"  Clicked '{label}'")
            except Exception:
                pass
            finally:
                page.evaluate("document.querySelectorAll('[data-vm-loadmore]')"
                              ".forEach(e => e.removeAttribute('data-vm-loadmore'))")
        # scroll down in steps (lazy loaders watch the scroll position)
        height = page.evaluate("document.documentElement.scrollHeight")
        y = page.evaluate("window.scrollY")
        while y < height:
            y += 700
            page.evaluate(f"window.scrollTo(0, {y})")
            page.wait_for_timeout(150)
            height = page.evaluate("document.documentElement.scrollHeight")
        page.wait_for_timeout(1800)  # new products arrive
        now = (page.evaluate("document.documentElement.scrollHeight"), count_products(page))
        if now == last and not label:
            still += 1
            if still >= 3:  # nothing new three times in a row: everything is loaded
                break
        else:
            still = 0
        last = now
    log(f"  Page fully loaded: {last[1]} product card(s), {last[0]}px tall")
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(1000)


BOTTOM_BARS_JS = """
(hide) => {
  if (!hide) {
    document.querySelectorAll('[data-vm-bottombar]').forEach(e => {
      e.style.visibility = e.dataset.vmBottombar === '-' ? '' : e.dataset.vmBottombar;
      delete e.dataset.vmBottombar; });
    return 0;
  }
  // bars stuck to the BOTTOM of the window (e.g. the 'Total cost' basket bar):
  // in a full-page picture they would land in the middle of the page
  let n = 0;
  document.querySelectorAll('body *').forEach(e => {
    const cs = getComputedStyle(e);
    if (cs.position !== 'fixed' && cs.position !== 'sticky') return;
    if (e.closest('[data-vm-bottombar]')) return;
    const r = e.getBoundingClientRect();
    const isBasket = !!e.querySelector('[data-component-name="BasketSummaryTemplate"]') ||
                     e.matches('[data-component-name="BasketSummaryTemplate"]');
    const atBottom = r.height > 0 && r.top >= innerHeight * 0.5 && r.width >= innerWidth * 0.5 &&
                     (cs.position === 'fixed' || r.bottom >= innerHeight - 2);
    if (!isBasket && !atBottom) return;
    e.dataset.vmBottombar = e.style.visibility || '-';
    e.style.visibility = 'hidden'; n++;
  });
  return n;
}
"""


PARK_MOUSE_JS = """
() => {
  if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur();
}
"""


def park_mouse(page):
    """Move the mouse where it hovers nothing (the scrollbar at the right edge)
    and take focus off the last clicked button - so no menu opens and no button
    looks hovered / selected in the picture."""
    try:
        vs = page.viewport_size or {"width": 1920, "height": 1080}
        page.mouse.move(vs["width"] - 3, vs["height"] // 2)
        page.evaluate(PARK_MOUSE_JS)
        page.wait_for_timeout(400)   # hover menus close, hover colours fade
    except Exception:
        pass


def full_page_screenshot(page, path, max_single=14000):
    """Full-page picture without the bars stuck to the bottom of the window."""
    park_mouse(page)
    try:
        page.evaluate(BOTTOM_BARS_JS, True)
    except Exception:
        pass
    try:
        _full_page_screenshot(page, path, max_single)
    finally:
        try:
            page.evaluate(BOTTOM_BARS_JS, False)
        except Exception:
            pass


def _full_page_screenshot(page, path, max_single=14000):
    """Full-page picture. Normal Chrome full-page capture for normal pages;
    for very long pages (e.g. all products loaded) it is built screen by screen
    and joined with PIL, because one huge capture can come out cut or blank.
    The top screen keeps the header; on the rest, sticky/fixed bars are hidden
    so they don't repeat down the picture."""
    page_h = page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
    if page_h <= max_single:
        page.screenshot(path=str(path), full_page=True)
        return
    view = page.evaluate("({w: document.documentElement.clientWidth, h: window.innerHeight})")
    canvas, scale, done = None, None, 0
    for i in range(400):  # safety limit
        if done >= page_h - 0.5:
            break
        page.evaluate(f"window.scrollTo(0, {round(done)})")
        page.wait_for_timeout(300)
        if i >= 1:
            # from the 2nd screen on: no repeated header/bars - checked on EVERY
            # screen, because some bars only become sticky once you scroll past
            # them (e.g. 'Back to filters / Showing 34 plans / Sort by')
            hide_sticky(page, True)
            page.wait_for_timeout(100)
        sy = page.evaluate("window.scrollY")
        y_on_screen = max(done - sy, 0)
        h = min(view["h"] - y_on_screen, page_h - done)
        if h <= 1:
            break
        part = Image.open(io.BytesIO(page.screenshot(
            animations="disabled",
            clip={"x": 0, "y": y_on_screen, "width": view["w"], "height": h},
        ))).convert("RGB")
        if canvas is None:
            scale = part.width / view["w"]
            canvas = Image.new("RGB", (part.width, round(page_h * scale)), "white")
        canvas.paste(part, (0, round(done * scale)))
        bottom = round(done * scale) + part.height
        done += h
    hide_sticky(page, False)
    page.evaluate("window.scrollTo(0, 0)")
    canvas.crop((0, 0, canvas.width, min(bottom, canvas.height))).save(path)  # no blank rounding row
    log(f"  (long page: {page_h}px, joined from {i} screens)")


# ---------------------------------------------------------------------------
# Phone pages: pick a colour, and wait for opened sections to finish loading
# ---------------------------------------------------------------------------

OPEN_MODALS_JS = """
() => [...document.querySelectorAll('[aria-modal="true"], [data-component-name="Modal"]')]
  .filter(m => !m.closest('[data-vm-modal-hidden]') &&
    !m.querySelector('[data-component-name="BasketSummaryTemplate"]') &&
    [m, ...m.querySelectorAll('*')].some(e => {
      const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
      return r.width > 50 && r.height > 50 && cs.visibility !== 'hidden' && cs.display !== 'none'; }))
  .map(m => {
    const close = m.querySelector('button[aria-label*="close" i]');
    const h = m.querySelector('h1, h2, h3, h4, [id$="-header"]');
    const t = (h && h.innerText.trim()) || (close && close.getAttribute('aria-label')) ||
              m.innerText.trim();
    return (t || '(no title)').split('\\n')[0].slice(0, 80);
  })
"""

# the close (X) button of any open popup - looked up page-wide, because the
# popup's outer box can have no size of its own (its parts are position: fixed)
MODAL_CLOSE_SEL = ("[aria-modal='true'] button[aria-label*='close' i]:visible, "
                   "[role='dialog'] button[aria-label*='close' i]:visible, "
                   "[data-component-name='Modal'] button[aria-label*='close' i]:visible")


PICK_MODAL_BUTTON_JS = """
() => {
  // inside the open popup, pick the button that dismisses it as a NEW customer
  // (e.g. 'Already with us?' - we are not signing in or upgrading)
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 &&
                     getComputedStyle(e).visibility !== 'hidden'; };
  const modals = [...document.querySelectorAll('[aria-modal="true"], [data-component-name="Modal"]')]
    .filter(m => !m.closest('[data-vm-modal-hidden]') && [...m.querySelectorAll('*')].some(vis) &&
                 !m.querySelector('[data-component-name="BasketSummaryTemplate"]'));
  const avoid = /sign ?in|log ?in|upgrade|my vodafone|account|yes\\b|existing customer/i;
  const best = [/^\\s*accept all( cookies)?\\s*$|^\\s*allow all( cookies)?\\s*$/i,     // cookie banners
                /new customer|new to vodafone|i.?m new|not (an )?existing|not with (vodafone|us)|continue as|shop as|^\\s*no\\b/i,
                /close|no thanks|not now|maybe later|dismiss|got it|skip|^\\s*ok\\s*$/i];
  const all = [];
  for (const m of modals)
    for (const b of m.querySelectorAll('button, a, [role="button"]'))
      if (vis(b)) all.push(b);
  const texts = all.map(b => (b.innerText || b.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' '));
  for (const re of best) {
    const i = texts.findIndex(t => t && re.test(t) && !avoid.test(t));
    if (i >= 0) { all[i].setAttribute('data-vm-pick', '1'); return {picked: texts[i], all: texts}; }
  }
  return {picked: null, all: texts};
}
"""


def click_modal_choice(page):
    """Click the 'new customer' / dismiss button inside the open popup. True if clicked."""
    page.evaluate("() => document.querySelectorAll('[data-vm-pick]').forEach(e => e.removeAttribute('data-vm-pick'))")
    info = page.evaluate(PICK_MODAL_BUTTON_JS)
    log(f"    buttons in the popup: {info['all']}")
    if not info["picked"]:
        return False
    log(f"    clicking '{info['picked']}'")
    btn = page.locator("[data-vm-pick='1']").first
    try:
        btn.click(timeout=5000)
    except Exception:
        # covered / still sliding in: click it straight from the page
        btn.evaluate("e => e.click()")
    page.wait_for_timeout(1500)
    return True


def clear_blocking_modal(page):
    """A popup that is open by itself (e.g. the trade-in popup on the iPhone page)
    and blocks clicks: click its X, else 'No thanks'-type buttons, else Escape.
    As a last resort it is HIDDEN (not deleted - the site re-uses the same popup
    box later, e.g. for the trade-in popup after 'Build your own plan');
    call show_hidden_modals() to undo."""
    titles = page.evaluate(OPEN_MODALS_JS)
    if not titles:
        return
    log(f"  A popup is open: {titles} - closing it")
    tries = [page.locator(MODAL_CLOSE_SEL),
             page.locator("[aria-modal='true'], [role='dialog'], [data-component-name='Modal']")
                 .locator("button:visible, a:visible").filter(
                     has_text=re.compile(r"^\s*(close|no thanks|not now|maybe later|dismiss|got it|ok)\s*$", re.I))]
    for loc in tries[:1]:
        try:
            if loc.count():
                loc.first.click(timeout=3000)
                page.wait_for_timeout(1000)
                if not page.evaluate(OPEN_MODALS_JS):
                    log("    closed")
                    return
        except Exception:
            pass
    for _ in range(3):   # e.g. 'Already with us?' -> carry on as a new customer
        try:
            if not click_modal_choice(page):
                break
            if not page.evaluate(OPEN_MODALS_JS):
                log("    closed")
                return
        except Exception as e:
            log(f"    could not click it: {str(e).splitlines()[0]}")
            break
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(1000)
        if not page.evaluate(OPEN_MODALS_JS):
            log("    closed with Escape")
            return
    except Exception:
        pass
    n = page.evaluate("""() => {
      let n = 0;
      document.querySelectorAll('[aria-modal="true"], [data-component-name="Modal"]').forEach(m => {
        if (m.closest('[data-vm-modal-hidden]')) return;
        m.dataset.vmModalHidden = m.style.display || '-'; m.style.display = 'none'; n++; });
      return n; }""")
    page.wait_for_timeout(500)
    log(f"    could not close it - hid it for now ({n})")


def show_hidden_modals(page):
    """Undo clear_blocking_modal's hiding, so the site can show its popups again."""
    page.evaluate("""() => document.querySelectorAll('[data-vm-modal-hidden]').forEach(m => {
      m.style.display = m.dataset.vmModalHidden === '-' ? '' : m.dataset.vmModalHidden;
      delete m.dataset.vmModalHidden; })""")


PAGE_ERROR_RE = re.compile(r"something (has )?gone wrong|page (can.?t|cannot) be found|"
                           r"we.?re having (some )?(technical )?(problems|issues)", re.I)


def page_has_error(page):
    try:
        return bool(PAGE_ERROR_RE.search(page.locator("body").inner_text(timeout=5000)[:20000]))
    except Exception:
        return False


def ensure_phone_page(page, tries=3):
    """The phone page sometimes loads as an error page ('Something has gone
    wrong') or without the phone options. Load it again until the colour
    choice is there (up to 3 times)."""
    url = page.url.split("#")[0]
    for attempt in range(1, tries + 1):
        ok = False
        try:
            page.locator("#selectedColor").first.wait_for(state="visible", timeout=15000)
            ok = not page_has_error(page)
        except PWTimeout:
            ok = False
        if ok:
            return True
        if attempt == tries:
            break
        log(f"  The phone page did not load properly (error page?) - loading it again ({attempt}/{tries - 1})")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        wait_for_page(page)
        clear_blocking_modal(page)
    log("  Warning: the phone page still does not look right - carrying on")
    return False


def select_colour(page, colour):
    """Open the colour dropdown (#selectedColor) and pick the colour by name."""
    clear_blocking_modal(page)
    current = page.locator("#selectedColor").first
    try:
        current.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        log("  Colour dropdown not found - skipped")
        return False
    if colour.lower() in current.inner_text().lower():
        log(f"  Colour already '{colour}'")
        return True
    current.scroll_into_view_if_needed(timeout=5000)
    current.click(timeout=5000)
    page.wait_for_timeout(800)
    wrapper = page.locator("#selectedColor-wrapper").first
    option = wrapper.locator("[role='listbox'] [role='option'], [role='listbox'] li, [role='listbox'] button") \
                    .filter(has_text=re.compile(rf"^\s*{re.escape(colour)}\s*$", re.I)).first
    if not option.count():  # fall back to any option containing the name
        option = wrapper.locator("[role='listbox'] *").filter(
            has_text=re.compile(re.escape(colour), re.I)).last
    if not option.count():
        log(f"  No '{colour}' in the colour list - skipped")
        page.keyboard.press("Escape")
        return False
    option.click(timeout=5000)
    wait_for_page(page)  # price / pictures change for the new colour
    picked = colour.lower() in current.inner_text().lower()
    log(f"  Colour: {current.inner_text().strip()}{'' if picked else ' (could not confirm ' + colour + ')'}")
    return picked


def wait_for_sections_to_load(page, timeout_s=30):
    """After opening the sections, scroll through them (lazy widgets like the
    reviews only load when seen) and wait until the page stops growing."""
    log("  Waiting for the opened sections to finish loading...")
    last, still = None, 0
    for _ in range(timeout_s):
        scroll_whole_page(page, step=800, pause=0.15)
        h = page.evaluate("document.documentElement.scrollHeight")
        if h == last:
            still += 1
            if still >= 2:
                break
        else:
            still = 0
        last = h
        page.wait_for_timeout(1000)
    open_now = page.evaluate(
        "[...document.querySelectorAll('details[data-component-name=\"CollapsibleContainer\"]')]"
        ".filter(d => d.getBoundingClientRect().width > 0)"
        ".map(d => (d.open ? 'open: ' : 'CLOSED: ') + (d.querySelector('summary') || d).innerText.trim().split('\\n')[0])")
    for line in open_now:
        log(f"    {line}")


# ---------------------------------------------------------------------------
# Popups opened on purpose (e.g. the "Deals & offers" rows on a phone page)
# ---------------------------------------------------------------------------

POPUP_SEL = "[role='dialog'], [aria-modal='true'], [data-focus-lock-disabled='false']"

# tag the open popup's panel: walk up from its close button until the next
# step would be (almost) the whole window - that is the panel itself
TAG_POPUP_JS = """
(sel) => {
  document.querySelectorAll('[data-vm-popup]').forEach(e => e.removeAttribute('data-vm-popup'));
  const vis = el => { const r = el.getBoundingClientRect(); return r.width > 50 && r.height > 50; };
  const roots = [...document.querySelectorAll(sel)].filter(vis);
  if (!roots.length) return null;
  const root = roots[roots.length - 1];
  // the dim layer covering the whole screen width (the popup box itself is narrower,
  // but can be taller than the screen)
  const big = el => el.getBoundingClientRect().width >= window.innerWidth * 0.95;
  const close = root.querySelector('button[aria-label*="close" i], [data-selector*="close" i]');
  let panel = root;
  if (close) {
    let el = close;
    while (el.parentElement && el !== root && !big(el.parentElement)) el = el.parentElement;
    if (vis(el)) panel = el;
  }
  panel.setAttribute('data-vm-popup', '1');
  // how much is still hidden inside (content that needs scrolling)
  const hidden = Math.max(0, ...[panel, ...panel.querySelectorAll('*')]
    .filter(e => ['auto', 'scroll', 'hidden'].includes(getComputedStyle(e).overflowY) && e.clientHeight > 50)
    .map(e => e.scrollHeight - e.clientHeight));
  return {hidden, title: (panel.innerText || '').trim().split('\\n')[0].slice(0, 60)};
}
"""


SCROLLER_JS = """
(op) => {
  // the part of the open popup that scrolls (the one hiding the most content)
  const panel = document.querySelector('[data-vm-popup="1"]');
  if (!panel) return null;
  if (op === 'find') {
    document.querySelectorAll('[data-vm-scroller]').forEach(e => e.removeAttribute('data-vm-scroller'));
    let best = null, most = 2;
    for (const e of [panel, ...panel.querySelectorAll('*')]) {
      const oy = getComputedStyle(e).overflowY;
      if (!['auto', 'scroll', 'hidden', 'overlay'].includes(oy) || e.clientHeight < 50) continue;
      const extra = e.scrollHeight - e.clientHeight;
      if (extra > most) { most = extra; best = e; }
    }
    let outer = false;
    if (!best) {
      outer = true;
      // the popup box itself is taller than the screen and the layer AROUND it
      // scrolls (or the page itself) - use that one
      for (let e = panel.parentElement; e && e !== document.body; e = e.parentElement) {
        const oy = getComputedStyle(e).overflowY;
        if (['auto', 'scroll', 'overlay'].includes(oy) && e.scrollHeight - e.clientHeight > 2) { best = e; break; }
      }
      if (!best && panel.getBoundingClientRect().bottom > innerHeight + 2) best = document.scrollingElement;
    }
    if (!best) return null;
    best.setAttribute('data-vm-scroller', '1');
    best.scrollTop = 0;
    // where the popup box ends, counted in the scrolling content
    const r0 = best === document.scrollingElement ? {top: 0} : best.getBoundingClientRect();
    if (outer) best.dataset.vmEnd = Math.min(best.scrollHeight,
      panel.getBoundingClientRect().bottom - r0.top - (best.clientTop || 0) + best.scrollTop);
  }
  const sc = document.querySelector('[data-vm-scroller="1"]');
  if (!sc) return null;
  if (typeof op === 'number') sc.scrollTop = op;
  if (op === 'hide-sticky') {
    // sticky bits inside the scrolling part would repeat in every strip
    sc.querySelectorAll('*').forEach(e => {
      const p = getComputedStyle(e).position;
      if ((p === 'sticky' || p === 'fixed') && !e.dataset.vmHid) { e.dataset.vmHid = e.style.visibility || '-'; e.style.visibility = 'hidden'; }
    });
  }
  if (op === 'show-sticky') {
    sc.querySelectorAll('[data-vm-hid]').forEach(e => {
      e.style.visibility = e.dataset.vmHid === '-' ? '' : e.dataset.vmHid; delete e.dataset.vmHid; });
    sc.scrollTop = 0;
    sc.removeAttribute('data-vm-scroller');
    delete sc.dataset.vmEnd;
  }
  const isDoc = sc === document.scrollingElement;
  const r = isDoc ? {top: 0} : sc.getBoundingClientRect(), p = panel.getBoundingClientRect();
  return {top: sc.scrollTop, scrollHeight: +sc.dataset.vmEnd || sc.scrollHeight,
          clientHeight: isDoc ? innerHeight : sc.clientHeight,
          y: r.top + (isDoc ? 0 : sc.clientTop), panelY: p.top, panelH: p.height};
}
"""


UNCLIP_POPUP_JS = """
(op) => {
  const panel = document.querySelector('[data-vm-popup="1"]');
  if (op === 'restore') {
    document.querySelectorAll('[data-vm-unclip]').forEach(e => {
      e.setAttribute('style', e.dataset.vmUnclip === '-' ? '' : e.dataset.vmUnclip);
      if (e.dataset.vmUnclip === '-') e.removeAttribute('style');
      delete e.dataset.vmUnclip; });
    return 0;
  }
  if (!panel) return -1;
  const fix = (e, css) => {
    if (e.dataset.vmUnclip === undefined) e.dataset.vmUnclip = e.getAttribute('style') || '-';
    for (const [k, v] of Object.entries(css)) e.style.setProperty(k, v, 'important');
  };
  // everything inside the popup that hides content behind a scrollbar / max-height:
  // let it grow to its full height
  for (const e of [panel, ...panel.querySelectorAll('*')]) {
    const cs = getComputedStyle(e);
    if (cs.overflowY !== 'visible' && e.scrollHeight > e.clientHeight + 2 && e.clientHeight > 20)
      fix(e, {'overflow-y': 'visible', 'max-height': 'none', 'height': 'auto', 'flex': 'none'});
  }
  fix(panel, {'max-height': 'none', 'height': 'auto', 'overflow': 'visible'});
  // the layers around the popup must not cut it off either
  for (let e = panel.parentElement; e && e !== document.body; e = e.parentElement) {
    const cs = getComputedStyle(e);
    if (cs.overflowY !== 'visible' || cs.maxHeight !== 'none')
      fix(e, {'overflow': 'visible', 'max-height': 'none'});
  }
  // how much is still hidden inside after that
  return Math.max(0, ...[panel, ...panel.querySelectorAll('*')]
    .filter(e => getComputedStyle(e).overflowY !== 'visible' && e.clientHeight > 20)
    .map(e => e.scrollHeight - e.clientHeight));
}
"""


def popup_screenshot_unclipped(page, panel, path, max_height=15000):
    """Main way: let the popup grow to its full height (remove its scrollbar /
    max-height for a moment), make the window tall enough, take ONE picture,
    then put everything back. Returns False if content would still be hidden."""
    original = page.viewport_size or {"width": 1920, "height": 1080}
    try:
        hidden = page.evaluate(UNCLIP_POPUP_JS, "expand")
        page.wait_for_timeout(500)
        if hidden > 2:
            log(f"    Popup still hides {hidden}px after letting it grow")
            return False
        for _ in range(6):   # window tall enough for the whole popup (incl. its margins)
            box = panel.bounding_box()
            if not box:
                return False
            content = panel.evaluate("e => e.scrollHeight")   # full height of what's inside
            cur = page.viewport_size["height"]
            margin = max(box["y"], 0)
            need = int(max(box["height"], content) + 2 * min(margin, 60) + 2)
            if box["y"] >= 0 and box["y"] + box["height"] <= cur and box["height"] >= content - 2:
                break
            if cur >= max_height:
                break
            page.set_viewport_size({"width": original["width"], "height": min(max(need, cur + 200), max_height)})
            page.wait_for_timeout(700)
        try:  # pictures inside finished loading
            panel.evaluate(
                "el => Promise.race([Promise.all([...el.querySelectorAll('img')]"
                ".filter(i => !i.complete).map(i => new Promise(r => { i.onload = i.onerror = r; }))),"
                " new Promise(r => setTimeout(r, 4000))])")
        except Exception:
            pass
        page.wait_for_timeout(400)
        box = panel.bounding_box()
        view = page.viewport_size
        if (box["y"] < -1 or box["y"] + box["height"] > view["height"] + 1
                or box["height"] < panel.evaluate("e => e.scrollHeight") - 2):
            log("    Popup did not fit on the screen even after growing it")
            return False
        x, y = max(box["x"], 0), max(box["y"], 0)
        page.screenshot(path=str(path), animations="disabled",
                        clip={"x": x, "y": y, "width": min(box["width"], view["width"] - x),
                              "height": min(box["height"], view["height"] - y)})
        stamp_url(path)
        log(f"  Saved: {path.name}  (whole popup, {int(box['height'])}px tall)")
        return True
    finally:
        page.evaluate(UNCLIP_POPUP_JS, "restore")
        page.set_viewport_size(original)
        page.wait_for_timeout(400)


def popup_screenshot_tall(page, panel, path, max_height=15000):
    """Fallback: make the window taller until the whole popup box fits, screenshot it."""
    original = page.viewport_size or {"width": 1920, "height": 1080}
    try:
        page.evaluate(SCROLLER_JS, "show-sticky")
        for _ in range(5):
            box = panel.bounding_box()
            need = int(box["y"] + box["height"] + 20)
            cur = page.viewport_size["height"]
            if need <= cur or cur >= max_height:
                break
            page.set_viewport_size({"width": original["width"], "height": min(need, max_height)})
            page.wait_for_timeout(700)
        box = panel.bounding_box()
        view = page.viewport_size
        x, y = max(box["x"], 0), max(box["y"], 0)
        page.screenshot(path=str(path), animations="disabled",
                        clip={"x": x, "y": y, "width": min(box["width"], view["width"] - x),
                              "height": min(box["height"], view["height"] - y)})
        stamp_url(path)
        log(f"  Saved: {path.name}  (window made taller to fit the popup)")
        return True
    finally:
        page.set_viewport_size(original)
        page.wait_for_timeout(400)


def open_dropdowns_in_popup(page):
    """Open every dropdown inside the popup (e.g. "Flexibility to build your
    perfect plan", "Interest-free financing with 0% APR") so nothing is hidden."""
    boxes = page.locator("[data-vm-popup='1'] [data-component-name='CollapsibleContainer']")
    total = boxes.count()
    if not total:
        return
    for i in range(total):
        box = boxes.nth(i)
        try:
            if collapsible_is_closed(box):
                box.locator(":scope > summary, :scope > button, button").first.click(timeout=3000)
                page.wait_for_timeout(600)
        except Exception:
            pass
    # if they only allow one open at a time, force the others open too
    forced = 0
    for i in range(total):
        box = boxes.nth(i)
        try:
            if collapsible_is_closed(box):
                index = box.evaluate("b => [...document.querySelectorAll("
                                     "'[data-component-name=\"CollapsibleContainer\"]')].indexOf(b)")
                page.evaluate(FORCE_ITEM_JS, [index, True])
                forced += 1
        except Exception:
            pass
    page.wait_for_timeout(500)
    log(f"    Opened {total} dropdown(s) inside the popup{f' ({forced} forced open)' if forced else ''}")


def popup_screenshot(page, name, max_height=None):
    """Screenshot the open popup with ALL of its content.
    If part of the popup scrolls, scroll it bit by bit, screenshot each bit and
    join them with Pillow into one picture: popup top + all scrolled content + popup bottom."""
    info = page.evaluate(TAG_POPUP_JS, POPUP_SEL)
    if not info:
        log("    No popup found")
        return False
    panel = page.locator("[data-vm-popup='1']").first
    try:  # pictures inside the popup finished loading
        panel.evaluate(
            "el => Promise.race([Promise.all([...el.querySelectorAll('img')]"
            ".filter(i => !i.complete).map(i => new Promise(r => { i.onload = i.onerror = r; }))),"
            " new Promise(r => setTimeout(r, 4000))])")
    except Exception:
        pass
    page.wait_for_timeout(400)

    def panel_clip():
        box = panel.bounding_box()
        view = page.viewport_size
        x, y = max(box["x"], 0), max(box["y"], 0)
        return {"x": x, "y": y, "width": min(box["width"], view["width"] - x),
                "height": min(box["height"], view["height"] - y)}

    def shot(clip):
        return Image.open(io.BytesIO(page.screenshot(clip=clip, animations="disabled")))

    open_dropdowns_in_popup(page)
    path = build_screenshot_path(name)
    # 1st choice: let the popup show everything at once -> one picture, no joining
    try:
        if popup_screenshot_unclipped(page, panel, path):
            return True
    except Exception as e:
        log(f"    Could not grow the popup ({e}) - scrolling it instead")
    page.evaluate(TAG_POPUP_JS, POPUP_SEL)   # tag again after the window changed back
    # 2nd choice: scroll it bit by bit and join the pieces with Pillow
    sc = page.evaluate(SCROLLER_JS, "find")
    if not sc or sc["scrollHeight"] - sc["clientHeight"] <= 2:
        box = panel.bounding_box()
        if box and box["y"] + box["height"] > page.viewport_size["height"] + 2:
            return popup_screenshot_tall(page, panel, path)
        page.screenshot(path=str(path), clip=panel_clip(), animations="disabled")
        stamp_url(path)
        log(f"  Saved: {path.name}")
        return True

    try:
        page.wait_for_timeout(300)
        clip = panel_clip()
        first = shot(clip)                       # popup at scroll 0
        scale = first.width / clip["width"]      # screen pixels per CSS pixel
        view_top = max(sc["y"], clip["y"])       # visible top of the scrolling part
        # 1px in from the edge: the very last row can blend with what's behind the popup
        view_bot = min(sc["y"] + sc["clientHeight"], clip["y"] + clip["height"]) - 1
        if view_bot - view_top < 40:
            raise RuntimeError("scrolling part of the popup is not on screen")
        strip_clip = {"x": clip["x"], "y": view_top, "width": clip["width"], "height": view_bot - view_top}

        # 1) popup top + first screen of its content (cut where the scrolling part ends)
        cut = round((view_bot - clip["y"]) * scale)
        parts = [first.crop((0, 0, first.width, cut))]
        shown_to = sc["clientHeight"] - (sc["y"] + sc["clientHeight"] - view_bot)  # content px already shown

        # 2) keep scrolling, add only the NEW content each time
        page.evaluate(SCROLLER_JS, "hide-sticky")
        for _ in range(200):
            if shown_to >= sc["scrollHeight"] - 1:
                break
            want = shown_to - 40 - (view_top - sc["y"])   # 40px overlap with what we have
            now = page.evaluate(SCROLLER_JS, max(0, want))
            page.wait_for_timeout(350)
            now = page.evaluate(SCROLLER_JS, "info") or now
            strip = shot(strip_clip)
            # content at the top of the strip = now.top + (view_top - now.y)
            strip_start = now["top"] + (view_top - now["y"])
            strip_end = strip_start + (view_bot - view_top)
            if strip_end <= shown_to + 0.5:      # can't scroll further
                break
            skip = round((shown_to - strip_start) * scale)
            end = strip.height
            if strip_end > sc["scrollHeight"]:   # past the end of the popup box
                end = round((sc["scrollHeight"] - strip_start) * scale)
            if end - max(skip, 0) > 0:
                parts.append(strip.crop((0, max(skip, 0), strip.width, end)))
            shown_to = min(strip_end, sc["scrollHeight"])
            sc = now

        if shown_to < sc["scrollHeight"] - 2:
            # it would not scroll - make the window as tall as the popup instead
            log(f"    Popup did not scroll ({int(shown_to)} of {int(sc['scrollHeight'])}px) - using a taller window")
            return popup_screenshot_tall(page, panel, path)

        # 3) popup bottom below the scrolling part (buttons / footer), from the first picture
        below = round((view_bot - clip["y"]) * scale)
        if below < first.height - 1:
            parts.append(first.crop((0, below, first.width, first.height)))

        out = Image.new("RGB", (first.width, sum(p.height for p in parts)), "white")
        y = 0
        for part in parts:
            out.paste(part, (0, y))
            y += part.height
        out.save(path)
        stamp_url(path)
        log(f"  Saved: {path.name}  (popup content scrolled and joined from {len(parts)} pieces)")
        return True
    finally:
        try:
            page.evaluate(SCROLLER_JS, "show-sticky")
        except Exception:
            pass


def close_open_popup(page):
    """Close the open popup with its close (X) button, or Escape."""
    for close in (page.locator("[data-vm-popup='1'] button[aria-label*='close' i]").first,
                  page.locator(POPUP_SEL).locator("button[aria-label*='close' i]").last):
        try:
            if close.count() and close.is_visible():
                close.click(timeout=3000)
                break
        except Exception:
            pass
    else:
        page.keyboard.press("Escape")
    page.wait_for_timeout(800)
    if page.evaluate(TAG_POPUP_JS, POPUP_SEL):  # still open
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)


def screenshot_offer_popups(page, button_sel, prefix="offer"):
    """Click each button one by one, screenshot the popup it opens, close it."""
    buttons = page.locator(button_sel)
    total = buttons.count()
    log(f"Popups '{prefix}': {total} button(s)")
    if not total:
        return
    # close unrelated popups by CLICKING only - removing elements could delete
    # the (hidden) popup container these buttons open
    click_popups_closed(page)
    hide_sticky(page, False)
    run_state.popups_paused = True        # don't let the popup closers shut our popups
    try:
        for i in range(total):
            btn = buttons.nth(i)
            label = " ".join(btn.inner_text().split())[:80]
            log(f"  [{i + 1}] {label}")
            try:
                btn.scroll_into_view_if_needed(timeout=5000)
                btn.click(timeout=5000)
                page.wait_for_function(
                    """sel => [...document.querySelectorAll(sel)].some(e => {
                         const r = e.getBoundingClientRect(); return r.width > 50 && r.height > 50; })""",
                    arg=POPUP_SEL, timeout=10000)
                page.wait_for_timeout(1500)  # popup slides in, content loads
                num = f"_{i + 1:02d}" if total > 1 else ""
                popup_screenshot(page, f"{run_state.name}_{prefix}{num}_{slugify(label)}")
            except Exception as e:
                bridge.error(f"popup {label}", e)
            close_open_popup(page)
    finally:
        run_state.popups_paused = False


UPFRONT_VALUE_JS = """
() => {
  const o = document.querySelector('[data-selector="upfront-stepper"] [role="option"][aria-selected="true"]');
  if (!o) return null;
  const n = parseFloat(o.innerText.replace(/[^0-9.]/g, ''));
  return isNaN(n) ? null : n;
}
"""


def page_shot(page, name):
    """Full-page screenshot of the page as it is now."""
    close_popups_quietly(page)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(500)
    path = build_screenshot_path(name)
    full_page_screenshot(page, path)
    stamp_url(path)
    log(f"  Saved: {path.name}")


STEPPER_ENABLED_JS = """
(el) => {
  // the button, or (when disabled) a wrapper div with the disabled button inside
  const btn = el.matches('button') ? el : el.querySelector('button');
  if (el.getAttribute('aria-disabled') === 'true') return false;
  return !!btn && !btn.disabled && btn.getAttribute('aria-disabled') !== 'true';
}
"""


def set_upfront(page, target):
    """Press '-' or '+' on the upfront cost until it shows the target amount."""
    stepper = page.locator("[data-selector='upfront-stepper']").first
    value = page.evaluate(UPFRONT_VALUE_JS)
    log(f"Setting the upfront cost to £{target} (now £{value})...")
    stuck = 0
    for _ in range(200):
        if value is None or value == target:
            break
        label = "plus upfront cost" if value < target else "minus upfront cost"
        btn = stepper.locator(f"[aria-label='{label}']").first
        if not btn.count() or not btn.evaluate(STEPPER_ENABLED_JS):
            log(f"  '{'+' if 'plus' in label else '-'}' button is disabled - stopping at £{value}")
            break
        if not btn.evaluate("e => e.matches('button')"):   # wrapper div -> click the button inside
            btn = btn.locator("button").first
        btn.click(timeout=5000)
        page.wait_for_timeout(500)
        new = page.evaluate(UPFRONT_VALUE_JS)
        if new == value:            # give it a moment to update
            page.wait_for_timeout(800)
            new = page.evaluate(UPFRONT_VALUE_JS)
        if new == value:
            stuck += 1
            if stuck >= 3:
                log(f"  The amount isn't changing - stopping at £{value}")
                break
        else:
            stuck = 0
        if (value < target and new is not None and new > target) or \
           (value > target and new is not None and new < target):
            value = new
            log(f"  Steps jump past £{target} - stopped at £{value}")
            break
        value = new
    page.wait_for_timeout(1200)     # monthly price updates
    log(f"  Upfront cost now £{value}")


def choose_months(page, months):
    log(f"Choosing '{months} months'...")
    radio = page.locator(f"[data-testid='months-toggle'] input[type='radio'][value='{months}']").first
    if not radio.count():
        log(f"  No {months} months option on this phone - skipped")
        return False
    try:
        radio.locator("xpath=ancestor::label[1]").click(timeout=10000)
    except Exception:
        radio.check(force=True, timeout=10000)
    page.wait_for_timeout(1500)
    if not radio.is_checked():
        log(f"  Warning: the {months} months option does not look selected")
    return True


def build_phone_plan(page, cfg):
    """'Build your Phone Plan' page. For each contract length in cfg
    (e.g. Min 24 months, then Max 36 months): pick it, then for each upfront
    amount press '-' / '+' until the cost shows it, and take a full-page
    screenshot. An amount of None = screenshot without changing the cost."""
    click_popups_closed(page)
    page.locator("[data-selector='upfront-stepper']").first.wait_for(state="visible", timeout=30000)
    scroll_whole_page(page)
    click_popups_closed(page)

    for run in (cfg if isinstance(cfg, list) else [cfg]):
        months = str(run.get("months", "24"))
        if not choose_months(page, months):
            continue
        for target in run.get("upfront", []):
            if target is None:
                page_shot(page, f"{run_state.name}_{months}_months")
            else:
                set_upfront(page, target)
                page_shot(page, f"{run_state.name}_{months}_months_upfront_{target}")


def start_airtime(page, cfg):
    """On 'Build your Phone Plan': pick the months and upfront cost, click Continue
    and wait for the airtime plans page."""
    page.locator("[data-selector='upfront-stepper']").first.wait_for(state="visible", timeout=30000)
    click_popups_closed(page)
    choose_months(page, str(cfg["months"]))
    set_upfront(page, cfg["upfront"])
    start_url = page.url
    button = page.locator(cfg["button"]).first
    if not button.count():
        button = page.get_by_role("button", name=re.compile(r"^continue$", re.I)).first
    log("Clicking 'Continue'...")
    button.scroll_into_view_if_needed(timeout=10000)
    button.click(timeout=10000)
    try:
        page.locator("input[name='plan-tier']").first.wait_for(state="attached", timeout=30000)
    except PWTimeout:
        if page.url == start_url:
            raise RuntimeError("the plans page did not open after 'Continue'")
    wait_for_page(page)


DATA_OPTION_SEL = "[data-selector='plans-data-filters'] input[type='radio']"


def tier_title(label):
    try:   # newer page: <span data-title="Vodafone SuperMobile™">
        t = label.locator("[data-title]").first.get_attribute("data-title", timeout=2000)
        if t and t.strip() and "[object" not in t:   # the site sometimes writes "[object Object]" here
            return " ".join(t.split())
    except Exception:
        pass
    try:
        t = label.locator("[class*='TitleAndIconWrapper'] span").last.inner_text(timeout=3000)
    except Exception:
        t = label.inner_text(timeout=3000).split("\n")[0]
    return " ".join(t.split())


PLAN_CAROUSEL_STATE_JS = """
(el) => {
  const act = [...el.querySelectorAll('.slick-slide.slick-active')].map(s => s.dataset.index).join(',');
  const tr = el.querySelector('.slick-track');
  return act + '|' + (tr ? tr.style.transform : '');
}
"""


def screenshot_plan_carousels(page, prefix):
    """Plan cards carousels (with a 'Move to next slide' arrow / dots): picture of
    the cards shown now, then press next and take a picture of each new set,
    until the last card is on screen."""
    carousels = page.locator("[data-component-name='FunctionalCarousel']")
    total = carousels.count()
    hide_sticky(page, True)
    try:
        for c in range(total):
            car = carousels.nth(c)
            if not car.is_visible():
                continue
            nxt = car.locator("button[aria-label*='next' i]").first
            if not nxt.count() or not nxt.is_visible():
                continue          # all cards already showing
            # back to the first cards
            prev = car.locator("button[aria-label*='prev' i]").first
            for _ in range(20):
                if not (prev.count() and prev.is_visible() and prev.is_enabled()):
                    break
                before = car.evaluate(PLAN_CAROUSEL_STATE_JS)
                prev.click(timeout=3000)
                page.wait_for_timeout(700)
                if car.evaluate(PLAN_CAROUSEL_STATE_JS) == before:
                    break
            sel = car.get_attribute("data-selector") or f"carousel_{c + 1}"
            name = slugify(sel.replace("card-carousel--", "")) or f"carousel_{c + 1}"
            seen, k = set(), 0
            log(f"    Card carousel '{name}': stepping through the cards")
            for _ in range(30):
                state = car.evaluate(PLAN_CAROUSEL_STATE_JS)
                if state in seen:
                    break
                seen.add(state)
                k += 1
                label = "" if name in prefix else f"_{name}"   # avoid "unlimited_unlimited"
                element_screenshot(page, car, f"{prefix}{label}_cards_{k:02d}")
                if not (nxt.count() and nxt.is_visible() and nxt.is_enabled()):
                    break
                try:
                    nxt.click(timeout=3000)
                except Exception:
                    break
                page.wait_for_timeout(900)   # slide animation
    finally:
        hide_sticky(page, False)


SECTION_TITLE_JS = """
(el) => {
  // the section's own heading (now inside the box), else the heading just above
  const ok = h => !h.closest('[data-component-name="CardBuilder"], [data-component-name$="Card"]') &&
                  h.offsetParent && h.innerText.trim();
  // (a heading inside the carousel box but above the sliding cards counts too,
  //  e.g. '...and even more')
  const own = [...el.querySelectorAll('h1,h2,h3')].find(h => ok(h) && !h.closest('[style*="translate"]'));
  if (own) return own.innerText.trim();
  for (let e = el; e && e !== document.body; e = e.parentElement) {
    for (let p = e.previousElementSibling; p; p = p.previousElementSibling) {
      const hs = [...(p.matches('h1,h2,h3,h4') ? [p] : p.querySelectorAll('h1,h2,h3,h4'))]
        .filter(h => !h.closest('[data-component-name="CardBuilder"], [data-component-name$="Card"]') &&
                     h.offsetParent && h.innerText.trim());   // visible, not inside a card
      if (hs.length) return hs[hs.length - 1].innerText.trim();
    }
  }
  return '';
}
"""

CARD_GROUP_JS = """
(el) => {
  const t = el.querySelector('[style*="translate"]');
  const cur = [...el.querySelectorAll('button[aria-label]')].findIndex(b => /current group/i.test(b.getAttribute('aria-label')));
  return (t ? t.style.transform : '') + '|' + cur;
}
"""


TAG_SLIDERS_JS = """
() => {
  // every card slider: the moving strip of cards (translate3d) -> walk up to the
  // box that also holds its Next button / dots, and tag that box
  document.querySelectorAll('[data-vm-slider]').forEach(e => e.removeAttribute('data-vm-slider'));
  let n = 0;
  // carousels already done by screenshot_card_carousels are left out
  const done = e => !!(e.closest('[data-vm-carousel]') || e.querySelector('[data-vm-carousel]'));
  document.querySelectorAll('[style*="translate"]').forEach(track => {
    if (!track.querySelector('[data-component-name="CardBuilder"], [data-component-name="DiscoveryCard"], ' +
                             '[data-component-name$="Card"]')) return;
    const nav = 'button[aria-label*="next" i], button[aria-label*="group of slides" i]';
    const tag = e => { if (!e.hasAttribute('data-vm-slider') && !e.closest('[data-vm-slider]') && !done(e))
                         e.setAttribute('data-vm-slider', String(++n)); };
    // a Vodafone CardCarousel: that block only (its own dots / Next) - never a
    // bigger box that also holds OTHER carousels (e.g. the other tabs' sliders)
    const car = track.closest('[data-component-name="CardCarousel"]');
    if (car) { if (car.querySelector(nav)) tag(car); return; }
    for (let e = track.parentElement; e && e !== document.body; e = e.parentElement) {
      if (e.querySelectorAll('[style*="translate"]').length > 1) break;   // went past this slider
      if (e.querySelector(nav)) { tag(e); break; }
    }
  });
  // CardCarousel blocks (e.g. VeryMe festival cards) with a Next button / dots
  document.querySelectorAll('[data-component-name="CardCarousel"]').forEach(e => {
    if (e.hasAttribute('data-vm-slider') || e.closest('[data-vm-slider]') || e.querySelector('[data-vm-slider]') || done(e)) return;
    if (e.querySelector('button[aria-label*="next" i], button[aria-label*="group of slides" i]'))
      e.setAttribute('data-vm-slider', String(++n));
  });
  return n;
}
"""


def later_card_groups(page, inside=None, seen=None):
    """Every slider on the page (any kind: dots and/or Next button):
    one picture per group AFTER the first. Group 1 is in the full-page picture.
    inside: CSS selector (e.g. one tab's panel) - only the sliders in there.
    seen: a set shared between the tabs of one page. A slider whose cards are
    exactly the same as one already captured (it sits under the tabs and shows
    on every tab) is skipped; if any card is different, it is captured."""
    page.evaluate("() => document.querySelectorAll('[data-vm-carousel]')"
                  ".forEach(e => e.removeAttribute('data-vm-carousel'))")
    screenshot_card_carousels(page, root=inside, skip_first=True, seen=seen)   # every kind of slider
    tag_card_sliders(page)                             # + card sliders it skipped (e.g. inside tabs)
    if inside:
        page.evaluate(
            """sel => { const box = document.querySelector(sel);
                        document.querySelectorAll('[data-vm-slider]').forEach(e => {
                          if (!box || !box.contains(e)) e.removeAttribute('data-vm-slider'); }); }""", inside)
    if seen is not None:
        sliders = page.locator("[data-vm-slider]")
        for k in range(sliders.count()):
            el = sliders.nth(k)
            if el.is_visible() and already_captured(el, seen):
                el.evaluate("e => e.setAttribute('data-vm-slider-dup', '1')")
                log("  Slider with the same cards as before (shown on every tab) - skipped")
        page.evaluate("() => document.querySelectorAll('[data-vm-slider-dup]').forEach(e => {"
                      " e.removeAttribute('data-vm-slider'); e.removeAttribute('data-vm-slider-dup'); })")
    screenshot_later_card_groups(page, "[data-vm-slider]")


def tag_card_sliders(page):
    n = page.evaluate(TAG_SLIDERS_JS)
    include_section_heading(page, "data-vm-slider")
    log(f"Card sliders found: {n}")
    return n


def screenshot_later_card_groups(page, selector="[data-component-name='CardCarousel']"):
    """For every card carousel with dots / a Next button: picture of each group
    of cards AFTER the first one (group 1 is already in the full-page picture)."""
    cars = page.locator(selector)
    total = cars.count()
    hide_sticky(page, True)
    try:
        for c in range(total):
            car = cars.nth(c)
            if not car.is_visible():
                continue
            dots = car.locator("button[aria-label*='group of slides' i]")
            nxt = car.locator("button[aria-label='Next'], button[aria-label*='next' i]").first
            groups = dots.count()
            if groups < 2 and not (nxt.count() and nxt.is_visible()):
                continue                       # nothing hidden
            title = car.evaluate(SECTION_TITLE_JS) or f"carousel {c + 1}"
            name = slugify(title) or f"carousel_{c + 1}"
            log(f"  Card carousel '{title}': {groups or '?'} group(s), skipping group 1")
            car.scroll_into_view_if_needed(timeout=10000)
            # make sure we start on group 1
            first = car.locator("button[aria-label='Go to group of slides 1']").first
            if first.count():
                first.click(timeout=3000)
                page.wait_for_timeout(800)
            seen = {car.evaluate(CARD_GROUP_JS)}
            for k in range(2, (groups or 30) + 1):
                dot = car.locator(f"button[aria-label='Go to group of slides {k}']").first
                try:
                    if dot.count():
                        dot.click(timeout=3000)
                    elif nxt.count() and nxt.is_visible() and nxt.is_enabled():
                        nxt.click(timeout=3000)
                    else:
                        break
                except Exception:
                    break
                page.wait_for_timeout(900)    # slide animation
                state = car.evaluate(CARD_GROUP_JS)
                if state in seen:              # didn't move - no more groups
                    break
                seen.add(state)
                element_screenshot(page, car, f"{run_state.name}_{name}_group_{k:02d}")
    finally:
        hide_sticky(page, False)


BASKET_BAR_JS = """
(pattern) => {
  // the 'Total cost' bar's buttons; make sure nothing we hid earlier keeps them hidden
  const re = new RegExp(pattern, 'i');
  const found = [];
  document.querySelectorAll('[data-component-name="BasketSummaryTemplate"] button, ' +
                            'button[data-selector="basket-summary-template-continue-button-button"]').forEach(b => {
    if (found.some(f => f.el === b)) return;
    const t = (b.innerText || b.getAttribute('aria-label') || '').trim();
    for (let e = b; e && e !== document.body; e = e.parentElement) {
      if (e.style.visibility === 'hidden') e.style.visibility = '';
      e.removeAttribute('data-vm-hidden'); delete e.dataset.vmBottombar;
    }
    const r = b.getBoundingClientRect();
    found.push({el: b, text: t, size: Math.round(r.width) + 'x' + Math.round(r.height),
                vis: getComputedStyle(b).visibility, disabled: b.disabled || b.getAttribute('aria-disabled') === 'true'});
    if (pattern && re.test(t) && r.width > 0 && !b.disabled) b.setAttribute('data-vm-barbtn', '1');
  });
  return found.map(({el, ...rest}) => rest);
}
"""


def reveal_basket_bar(page):
    try:
        return page.evaluate(BASKET_BAR_JS, "")
    except Exception:
        return []


def click_basket_bar_button(page, pattern, verbose=True):
    """Click the 'Total cost' bar button whose text matches (e.g. 'continue')."""
    page.evaluate("() => document.querySelectorAll('[data-vm-barbtn]').forEach(e => e.removeAttribute('data-vm-barbtn'))")
    info = page.evaluate(BASKET_BAR_JS, pattern)
    btn = page.locator("[data-vm-barbtn='1']").last
    if not btn.count():
        if verbose:
            log(f"  Basket bar buttons: {info}")
        return False
    log(f"  Clicking '{' '.join(btn.inner_text().split())}' in the basket bar...")
    btn.scroll_into_view_if_needed(timeout=5000)
    btn.click(timeout=10000, force=True)
    return True


# buttons / links on the page that move past the entertainment step
CONTINUE_LINK_RE = re.compile(
    r"^\s*(continue( without (entertainment|extras|add-?ons))?|no,? thanks|skip( this step| entertainment)?|"
    r"not now|go to basket|view basket)\s*$", re.I)


def add_entertainment_and_continue(page):
    """Last resort when no plan offers a way past 'Would you like entertainment?':
    add the FIRST entertainment option ('Add to plan'), then continue."""
    add = page.locator("button:visible, a:visible").filter(has_text=re.compile(r"^\s*add to plan\s*$", re.I)).first
    if not add.count():
        return False
    try:
        what = add.evaluate("""b => { for (let e = b; e && e !== document.body; e = e.parentElement) {
                 const h = e.querySelector('h2, h3, h4'); if (h && h.innerText.trim()) return h.innerText.trim(); }
                 return ''; }""")
    except Exception:
        what = ""
    log(f"  No plan could continue without entertainment - adding '{what or 'the first option'}' to reach the basket")
    add.scroll_into_view_if_needed(timeout=5000)
    add.click(timeout=10000)
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except PWTimeout:
        pass
    page.wait_for_timeout(2000)
    click_popups_closed(page)
    return wait_and_continue_from_basket_bar(page, seconds=20)


def wait_and_continue_from_basket_bar(page, seconds=15):
    """After choosing a plan: wait for the 'Total cost' bar's 'Continue without
    entertainment' / 'Continue' and click it. True when we moved on (or are on add-ons)."""
    start = page.url
    for i in range(seconds * 2):
        if "#add-ons" in page.url:
            log("  On the add-ons page")
            return True
        page.evaluate("() => document.querySelectorAll('[data-vm-barbtn]').forEach(e => e.removeAttribute('data-vm-barbtn'))")
        page.evaluate(BASKET_BAR_JS, r"continue")
        btn = page.locator("[data-vm-barbtn='1']").last
        if not btn.count():
            # the link-style 'Continue without entertainment' on the page itself
            # (under 'Explore plans', shown when the plan has no entertainment)
            btn = page.locator("button:visible, a:visible, [role='button']:visible").filter(
                has_text=CONTINUE_LINK_RE).last
        if btn.count():
            page.wait_for_timeout(1000)
            label = " ".join(btn.inner_text().split())
            log(f"  Clicking '{label}'...")
            before = page.url
            btn.scroll_into_view_if_needed(timeout=5000)
            btn.click(timeout=10000, force=True)
            try:
                page.wait_for_url(lambda u: u != before, timeout=20000)
            except PWTimeout:
                log("  Note: the web address did not change - capturing what's on screen")
            return True
        page.wait_for_timeout(500)
    return False


def pick_last_plan_and_continue(page):
    """Plans page: 'Choose plan' on the LAST plan card and continue past the
    entertainment step ('Continue without entertainment' / 'Continue').
    If no Continue button comes for that plan (some plans need an entertainment
    choice), try the plan before it, and so on."""
    click_popups_closed(page)
    hide_sticky(page, False)
    cars = [page.locator("[data-component-name='FunctionalCarousel']").nth(i)
            for i in range(page.locator("[data-component-name='FunctionalCarousel']").count())]
    cars = [c for c in cars if c.is_visible()]
    choose_sel = ("button[aria-label='Choose plan'], button:has-text('Choose plan'), "
                  "button:has-text('Switch plan'), button:has-text('Selected')")
    if cars:
        car = cars[-1]
        car.scroll_into_view_if_needed(timeout=10000)
        slides = car.locator(".slick-slide:not(.slick-cloned)")
        cards = [slides.nth(i) for i in range(slides.count())] or [car]
    else:
        car = None
        cards = [b.locator("xpath=ancestor::*[@data-component-name='CardBuilder'][1]")
                 for b in [page.locator("button[aria-label='Choose plan']").nth(i)
                           for i in range(page.locator("button[aria-label='Choose plan']").count())]]

    for card in reversed(cards):          # last card first
        try:
            plan = " ".join(card.locator("h2").first.inner_text(timeout=2000).split())
        except Exception:
            plan = "?"
        # bring the card on screen in the carousel (next / previous arrows)
        if car is not None:
            for direction in ("next", "prev"):
                arrow = car.locator(f"button[aria-label*='{direction}' i]").first
                for _ in range(15):
                    if card.evaluate("e => e.classList.contains('slick-active') || !e.classList.contains('slick-slide')"):
                        break
                    if not (arrow.count() and arrow.is_visible() and arrow.is_enabled()):
                        break
                    arrow.click(timeout=3000)
                    page.wait_for_timeout(900)
        btn = card.locator(choose_sel).first
        if not btn.count():
            log(f"  No 'Choose plan' button on '{plan}' - next one")
            continue
        label = " ".join(btn.inner_text().split())
        log(f"Choosing plan: {plan}" + ("" if label.lower().startswith("choose") else f" ('{label}')"))
        if not label.lower().startswith("selected"):
            btn.scroll_into_view_if_needed(timeout=10000)
            btn.click(timeout=10000)
        # let the site take the chosen plan in (the bar's price / button update)
        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except PWTimeout:
            pass
        page.wait_for_timeout(2000)
        if wait_and_continue_from_basket_bar(page, seconds=15):
            return True
        log(f"  No 'Continue' button came for '{plan}' - trying another plan")
    if add_entertainment_and_continue(page):
        return True
    buttons = page.evaluate("""() => [...document.querySelectorAll('button')]
        .filter(b => b.getBoundingClientRect().width > 0).map(b => b.innerText.trim()).filter(Boolean).slice(-15)""")
    bridge.error("add-ons page", f"no plan led to the add-ons page; buttons on screen: {buttons}")
    return False


def choose_last_plan(page, shots=True):
    """Plans page: click 'Choose plan' on the LAST plan card (moving the card
    carousel to the end first if needed), then 'Continue without entertainment',
    and take a full-page screenshot of the page that opens."""
    click_popups_closed(page)
    hide_sticky(page, False)
    if "#add-ons" in page.url:
        log("Already on the add-ons page (the site remembered the plan)")
    else:
        pick_last_plan_and_continue(page)
    wait_for_page(page)
    click_popups_closed(page)
    if not shots:
        return
    scroll_whole_page(page)
    page_shot(page, run_state.name)
    # card carousels on this page (accessories, watches...): the first cards are
    # already in the full-page picture, so only the groups after it
    screenshot_later_card_groups(page)


DROPDOWN_STATE_JS = """
  // 'open' / 'closed' for a dropdown's toggle, from its PANEL (Vodafone's
  // collapsible panels: class rah-static, aria-hidden / height-zero when closed)
  function dropdownState(t) {
    const box = t.closest('[data-component-name="CollapsibleContainer"]');
    if (box) {
      const rah = [...box.querySelectorAll('[class*="rah-static"]')]
        .find(r => r.closest('[data-component-name="CollapsibleContainer"]') === box);
      if (rah) return (rah.getAttribute('aria-hidden') === 'true' || /height-zero/.test(rah.className)) ? 'closed' : 'open';
    }
    const det = t.closest('details');
    if (t.tagName === 'SUMMARY' && det) return det.open ? 'open' : 'closed';
    const ex = t.getAttribute('aria-expanded');
    if (ex !== null) return ex === 'true' ? 'open' : 'closed';
    return 'closed';      // unknown: try clicking once
  }
"""

OPEN_CHEVRONS_JS = """
() => {""" + DROPDOWN_STATE_JS + """
  // every dropdown arrow (chevron-down icon) on the page, outside the site
  // header / menu / footer: return the clickable thing for the ones still closed
  const out = [];
  document.querySelectorAll('svg[data-src*="chevron-down"]').forEach(svg => {
    if (svg.closest('header, nav, footer, [role="dialog"], [aria-modal="true"]')) return;
    const t = svg.closest('button, summary, [role="button"], [aria-expanded], a');
    if (!t || t.dataset.vmOpened) return;
    const r = t.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    if (dropdownState(t) !== 'closed') return;   // already open - clicking would close it
    t.dataset.vmOpened = 'pending';
    out.push((t.innerText || t.getAttribute('aria-label') || '').trim().split('\\n')[0].slice(0, 60));
  });
  return out;
}
"""


def open_all_chevrons(page):
    """Click every closed dropdown (the ones with a chevron-down arrow)."""
    opened = 0
    for _ in range(4):            # opening one can reveal more
        titles = page.evaluate(OPEN_CHEVRONS_JS)
        if not titles:
            break
        items = page.locator("[data-vm-opened='pending']")
        for i in range(items.count()):
            item = items.nth(0)   # list shrinks as we mark them done
            title = titles[i] if i < len(titles) else ""
            try:
                item.scroll_into_view_if_needed(timeout=5000)
                item.click(timeout=5000)
                page.wait_for_timeout(700)
                opened += 1
                log(f"    opened: {title or '(dropdown)'}")
            except Exception as e:
                log(f"    could not open '{title}': {str(e).splitlines()[0]}")
            item.evaluate("e => e.dataset.vmOpened = 'done'")
    # check: anything still (or again) closed -> click it once more
    again = page.evaluate("""() => {""" + DROPDOWN_STATE_JS + """
        const out = [];
        document.querySelectorAll('[data-vm-opened="done"]').forEach(t => {
          if (dropdownState(t) === 'closed') { t.dataset.vmOpened = 'again';
            out.push((t.innerText || '').trim().split('\\n')[0].slice(0, 60)); } });
        return out; }""")
    for i, title in enumerate(again):
        item = page.locator("[data-vm-opened='again']").first
        try:
            item.scroll_into_view_if_needed(timeout=5000)
            item.click(timeout=5000)
            page.wait_for_timeout(700)
            log(f"    opened (2nd try): {title}")
        except Exception:
            pass
        item.evaluate("e => e.dataset.vmOpened = 'done'")
    # anything that closed again (only one open at a time) -> force it open
    page.evaluate("""() => document.querySelectorAll('[data-vm-opened="done"]').forEach(t => {
        const box = t.closest('[data-component-name="CollapsibleContainer"]');
        if (box) box.querySelectorAll('[class*="rah-static"]').forEach(r => {
          if (r.closest('[data-component-name="CollapsibleContainer"]') !== box) return;
          if (r.getAttribute('aria-hidden') !== 'true' && !/height-zero/.test(r.className)) return;
          r.setAttribute('aria-hidden', 'false'); r.style.height = 'auto'; r.style.overflow = 'visible';
          if (r.firstElementChild) r.firstElementChild.style.display = ''; });
        const det = t.closest('details'); if (t.tagName === 'SUMMARY' && det) det.open = true;
        const id = t.getAttribute('aria-controls'); const panel = id && document.getElementById(id);
        if (panel) { panel.hidden = false; panel.style.display = ''; panel.style.height = 'auto';
                     panel.querySelectorAll('[class*="rah-"]').forEach(r => { r.style.height = 'auto';
                       r.style.overflow = 'visible'; if (r.firstElementChild) r.firstElementChild.style.display = ''; }); }
    })""")
    log(f"  Opened {opened} dropdown(s)")
    page.wait_for_timeout(1000)


EMPTY_BASKET_BTN = "button[data-selector='empty-basket-button']"
CONFIRM_RE = re.compile(r"empty|yes|remove|confirm|continue", re.I)


def clear_basket(page, why=""):
    """Start from an empty basket, so an earlier phone / SIM plan isn't in it
    (and no multi-line discount shows on the next phone):
    1) on the basket page: 'Empty basket' (+ confirm), else each package's 'Remove'
    2) forget the site's memory of this visit (cookies + local/session storage),
       so the basket and 'Save with Vodafone Together' discounts start fresh.
    The cookie banner comes back after this - it is accepted automatically."""
    emptied = False
    try:
        btn = page.locator(f"{EMPTY_BASKET_BTN} >> visible=true").first
        if btn.count():
            btn.click(timeout=10000)
            page.wait_for_timeout(1500)
            ok = page.locator("[role='dialog'] button >> visible=true").filter(has_text=CONFIRM_RE).first
            if ok.count():
                ok.click(timeout=10000)
            page.wait_for_timeout(1500)
            emptied = True
        else:
            for _ in range(10):      # 'Remove' on each package, one by one
                rm = page.locator("button[data-selector^='basket-header-action-package'] >> visible=true").first
                if not rm.count():
                    break
                rm.click(timeout=10000)
                page.wait_for_timeout(1200)
                ok = page.locator("[role='dialog'] button >> visible=true").filter(has_text=CONFIRM_RE).first
                if ok.count():
                    ok.click(timeout=10000)
                    page.wait_for_timeout(1200)
                emptied = True
    except Exception as e:
        log(f"  (could not click 'Empty basket': {str(e).splitlines()[0]})")
    try:
        page.evaluate("() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }")
    except Exception:
        pass
    try:
        page.context.clear_cookies()
    except Exception:
        pass
    log(f"  Basket cleared{' (' + why + ')' if why else ''}"
          f"{' - Empty basket clicked' if emptied else ''}")


def basket_page(page):
    """Click 'Continue' in the basket bar, then on the next page open every
    dropdown and take a full-page screenshot."""
    click_popups_closed(page)
    start_url = page.url
    clicked = False
    go_basket = page.locator("button[aria-label='Go to basket']:visible, "
                             "button:has-text('Go to basket'):visible, a:has-text('Go to basket'):visible").first
    for _ in range(30):                   # up to ~30 s
        # the 'Total cost' bar's 'Continue' ...
        if click_basket_bar_button(page, r"^\s*continue\s*$", verbose=(_ == 29)):
            clicked = True
            break
        # ... or the 'Go to basket' button on the add-ons page
        if go_basket.count():
            log("  Clicking 'Go to basket'...")
            go_basket.scroll_into_view_if_needed(timeout=5000)
            go_basket.click(timeout=10000)
            clicked = True
            break
        page.wait_for_timeout(1000)
    if not clicked:
        raise RuntimeError(f"no 'Continue' / 'Go to basket' button ({page.url})")
    try:
        page.wait_for_url(lambda u: u != start_url, timeout=30000)
    except PWTimeout:
        log("  Note: the web address did not change - capturing what's on screen")
    wait_for_page(page)
    click_popups_closed(page)
    scroll_whole_page(page)
    open_all_chevrons(page)
    page_shot(page, run_state.name)
    # done with this phone: empty the basket so the next phone starts clean
    clear_basket(page, "after the basket screenshot")


def airtime_plans(page):
    """Airtime plans page: the plan card chosen by default first, then each other
    card. For each card, click every data amount left to right and take a
    full-page screenshot of each."""
    page.locator("input[name='plan-tier']").first.wait_for(state="attached", timeout=30000)
    click_popups_closed(page)
    scroll_whole_page(page)
    click_popups_closed(page)

    tiers = page.locator("label[id^='plan-tier-']")
    count = tiers.count()
    ids = [tiers.nth(i).get_attribute("id") for i in range(count)]
    checked = [i for i in ids if page.locator(f"label[id='{i}'] input").first.is_checked()]
    order = checked[:1] + [i for i in ids if i not in checked[:1]]   # default one first
    log(f"Plan cards: {', '.join(tier_title(page.locator(f'label[id={chr(39)}{i}{chr(39)}]')) for i in order)}")

    for tier_id in order:
        label = page.locator(f"label[id='{tier_id}']").first
        title = tier_title(label)
        box = label.locator("input").first
        if not box.is_checked():
            log(f"Choosing plan '{title}'...")
            label.scroll_into_view_if_needed(timeout=10000)
            label.click(timeout=10000)
            wait_for_page(page)
            if not box.is_checked():
                log(f"  Warning: '{title}' does not look selected")
        else:
            log(f"Plan '{title}' (chosen by default)")

        options = page.locator(DATA_OPTION_SEL)
        values = [options.nth(i).get_attribute("value") for i in range(options.count())]
        log(f"  Data amounts: {', '.join(values)}")
        for value in values:   # left to right, as on the page
            radio = page.locator(f"{DATA_OPTION_SEL}[value='{value}']").first
            log(f"  Choosing {value}...")
            radio.locator("xpath=ancestor::label[1]").scroll_into_view_if_needed(timeout=10000)
            radio.locator("xpath=ancestor::label[1]").click(timeout=10000)
            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except PWTimeout:
                pass
            page.wait_for_timeout(1500)   # plans list updates
            if not radio.is_checked():
                log(f"    Warning: {value} does not look selected")
            page_shot(page, f"{run_state.name}_{slugify(title)}_{slugify(value)}")
            # cards hidden behind the next arrow / dots: one picture per position
            screenshot_plan_carousels(page, f"{run_state.name}_{slugify(title)}_{slugify(value)}")


def click_through_to_page(page, via):
    """On the page we're on: choose the colour, click the button (e.g. "Build
    your own plan"). If a popup comes up (trade-in), screenshot it as part of
    THIS page, click "Continue without trade-in", and wait for the new page."""
    run_state.name = via["from_page"]     # the popup belongs to this page
    page_url = page.url
    button = page.locator(via["button"]).first

    def get_ready():
        """Popups answered, colour chosen, 'Build your own plan' on screen."""
        click_popups_closed(page)
        clear_blocking_modal(page)
        wait_for_page(page)                # answering 'Already with us?' can re-load the page
        clear_blocking_modal(page)
        if page.url.split("#")[0].split("?")[0] != page_url.split("#")[0].split("?")[0]:
            log(f"  Ended up on {page.url} - opening the phone page again")
            page.goto(page_url, wait_until="domcontentloaded", timeout=60000)
            wait_for_page(page)
            clear_blocking_modal(page)
        ensure_phone_page(page)
        if via.get("colour"):
            for attempt in range(2):
                log(f"Choosing colour '{via['colour']}'...")
                if select_colour(page, via["colour"]):
                    break
                page.wait_for_timeout(1500)
            click_popups_closed(page)
        try:
            button.wait_for(state="visible", timeout=20000)
            return True
        except PWTimeout:
            return False

    if not get_ready():
        log(f"  'Build your own plan' not found (page: {page.url}) - opening the phone page again")
        page.goto(page_url, wait_until="domcontentloaded", timeout=60000)
        wait_for_page(page)
        if not get_ready():
            raise RuntimeError(f"'Build your own plan' button not on the page ({page.url})")

    start_url = page.url
    clear_blocking_modal(page)
    log("Clicking 'Build your own plan'...")
    run_state.popups_paused = True          # the trade-in popup is wanted, don't auto-close it
    try:
        go_on_now = page.locator("button:visible, a:visible").filter(
            has_text=re.compile(via["continue"], re.I))
        popup_up = False
        if go_on_now.count() and page.evaluate(TAG_POPUP_JS, POPUP_SEL):
            # the trade-in popup is already showing (it came back by itself)
            log("  Trade-in popup is already open")
            popup_up = True
        else:
            button.scroll_into_view_if_needed(timeout=10000)
            button.click(timeout=10000)

        # wait for either a popup or the new page
        for _ in range(0 if popup_up else 30):
            page.wait_for_timeout(500)
            if page.url != start_url:
                break
            if page.evaluate(TAG_POPUP_JS, POPUP_SEL):
                popup_up = True
                break

        if popup_up:
            page.wait_for_timeout(1500)       # popup slides in, content loads
            log("  Trade-in popup came up")
            if via.get("screenshot_popup", True):
                popup_screenshot(page, f"{run_state.name}_trade_in_popup")
            go_on = page.locator(POPUP_SEL).get_by_role(
                "button", name=re.compile(via["continue"], re.I))
            if not go_on.count():
                go_on = page.locator(POPUP_SEL).locator("button, a").filter(
                    has_text=re.compile(via["continue"], re.I))
            if not go_on.count():   # anywhere on the page as a last resort
                go_on = page.locator("button, a").filter(has_text=re.compile(via["continue"], re.I))
            go_on = go_on.first
            log(f"  Clicking '{' '.join(go_on.inner_text().split())}'")
            go_on.scroll_into_view_if_needed(timeout=5000)
            go_on.click(timeout=10000)
        else:
            log("  No popup came up")
        show_hidden_modals(page)

        if page.url == start_url:
            try:
                page.wait_for_url(lambda u: u != start_url, timeout=30000)
            except PWTimeout:
                log("  Note: the web address did not change - capturing what's on screen")
        wait_for_page(page)
    finally:
        run_state.popups_paused = False


# ---------------------------------------------------------------------------
# What the app runs
# ---------------------------------------------------------------------------

def homepage(page, url):
    """Home page, each menu dropdown, then the pages behind the menu item after 'Support'."""
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    wait_for_page(page)
    capture_page(page)
    screenshot_menus(page, url)

    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    wait_for_page(page)
    for text, href in links_after_support(page, url):
        try:
            open_link_from_menu(page, text, href, url)
            run_state.name = f"{run_state.prefix}_menu_page_{slugify(text)}"
            log(f"{text}: {page.url}")
            capture_page(page)
        except Exception as e:
            bridge.error(f"menu page {text}", e)


def product_journey(page, url, colour):
    """A phone: its page, 'Build your Phone Plan', the airtime plans, the add-ons page, the basket.
    Each step carries on from the one before; after a failed step the next one clicks through again."""
    steps = phone_steps("phone", url, colour)
    last_ok = None
    for name, url, options in steps:
        ok_now = None
        try:
            run_state.name = name
            carry_on = options.get("after") and last_ok == options["after"]
            # a step starting afresh begins with an empty basket (no multi-line discount)
            if not carry_on and (options.get("colour") or options.get("via")):
                clear_basket(page, f"before '{name}'")
            if carry_on:
                log(f"--- {name}: carrying on ({page.url})")
            else:
                log(f"--- {name}: opening {url}")
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                wait_for_page(page)
            # the site can remember an earlier basket and open straight on its add-ons step
            if (not carry_on and (options.get("choose_plan") or options.get("basket"))
                    and "#add-ons" in page.url):
                carry_on = True
            if options.get("via") and not carry_on:
                click_through_to_page(page, options["via"])
                run_state.name = name
            if options.get("plan_start") and not (carry_on and options.get("already_on_plans")):
                start_airtime(page, options["plan_start"])
            if options.get("configurator"):
                build_phone_plan(page, options["configurator"])
            elif options.get("airtime"):
                airtime_plans(page)
            elif options.get("choose_plan"):
                choose_last_plan(page)
            elif options.get("basket"):
                if not carry_on:     # get to the extras page without screenshots
                    choose_last_plan(page, shots=False)
                basket_page(page)
            else:
                capture_page(page, {k: v for k, v in options.items() if k != "via"})
            ok_now = name
        except Exception as e:
            bridge.error(name.replace("_", " "), e)
        last_ok = ok_now
