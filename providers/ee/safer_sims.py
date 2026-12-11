"""EE Safer SIMs: full page, sliding cards, the other tab."""

from playwright.sync_api import Page, TimeoutError as PWTimeout

from .bridge import log

from .home_mobile import (
    wait_for_page,
    dismiss_popups,
    plain_full_page,
    wait_for_all_images,
    screenshot_sections,
    build_output_path,
    slugify,
)

# Tab bar on the page: the tab that is already open is captured with the page
# itself; every OTHER tab is clicked -> full page + its sliding cards
TABS = {
    "safer_sims": ["Pay monthly", "Pay as you go"],
}

# Carousels already captured (by their cards' text) - so a carousel that
# doesn't change when a tab is switched isn't captured again
from .home_mobile import _SEEN_CARDS_P1 as _SEEN_CAROUSELS  # shared by every part


def _click(el) -> None:
    """Normal click; if covered/off-screen, click via JS."""
    try:
        el.scroll_into_view_if_needed(timeout=3000)
        el.click(timeout=4000)
    except Exception:
        el.evaluate("e => e.click()")


def full_page(page: Page, number: int, file_name: str) -> None:
    """Close popups (no screenshots of them), let images load, full-page shot.
    FAQs are NOT opened."""
    wait_for_page(page)
    dismiss_popups(page)
    wait_for_all_images(page)
    dismiss_popups(page)
    plain_full_page(page, number, file_name)


def _visible_slides(carousel) -> dict:
    """Which cards (by 'Slide 3 of 7' number) are fully inside the carousel now."""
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


def capture_all_carousels(page: Page, number: int, prefix: str) -> list:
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
                // banner sliders are captured banner by banner elsewhere - not here
                if (car.querySelector("[data-testid='hero-carousel-banner']")) continue;
                if (btn.getAttribute('aria-controls') === 'hero-carousel') continue;
                if (car.id === 'hero-carousel' || car.querySelector('#hero-carousel')) continue;
                if (car.closest('[data-ss-hero], [data-ss-slide-banner]') ||
                    car.querySelector('[data-ss-hero], [data-ss-slide-banner]')) continue;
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
        label = (car.get_attribute("aria-label")
                 or f"carousel {i}").replace(" Carousel", "")
        cslug = slugify(label)[:40] or f"carousel_{i}"

        # same carousel (same cards) already captured, e.g. before a tab switch?
        sig = car.evaluate(
            "c => [...c.querySelectorAll('.swiper-slide')].map(s => s.innerText.trim()).join('|')")
        if sig in _SEEN_CAROUSELS:
            log(f"  '{label}' - already captured, skipping")
            continue
        _SEEN_CAROUSELS.add(sig)

        # mark the section around it (heading + cards) for the screenshot
        car.evaluate(
            """c => {
                document.querySelectorAll('[data-ss-carsec]').forEach(e => e.removeAttribute('data-ss-carsec'));
                (c.closest('.lc-Container--section') || c.parentElement).setAttribute('data-ss-carsec', '1');
            }"""
        )
        section = page.locator("[data-ss-carsec='1']").first

        if pause.count() and pause.is_visible():
            _click(pause)  # stop auto-sliding
        if nxt.is_disabled() and (not prv.count() or prv.is_disabled()):
            log(f"  '{label}' - all cards already on show, nothing to click")
            continue
        rewound = False
        for _ in range(20):  # back to the first card
            if not prv.count() or prv.is_disabled():
                break
            _click(prv)
            rewound = True
            page.wait_for_timeout(600)

        log(f"  Carousel '{label}'")
        # The full-page screenshot already shows the carousel's first cards, so
        # those count as captured: only screenshot after Next brings NEW cards.
        # (If we had to rewind it, the full page showed other cards -> shoot it.)
        page.wait_for_timeout(900)
        start = _visible_slides(car)
        seen = set() if rewound else set(start["visible"])
        step = 1
        if not rewound:
            log(
                f"    cards {sorted(seen)} of {start['total']} already in the full-page shot")
            if len(seen) < start["total"] and not nxt.is_disabled():
                _click(nxt)
        for _ in range(40):
            page.wait_for_timeout(900)
            dismiss_popups(page)
            info = _visible_slides(car)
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
            # one (or it can't move further) -> no shots that repeat most cards
            first_unseen = min(set(range(1, total + 1)) - seen)
            for _ in range(total):
                _click(nxt)
                page.wait_for_timeout(600)
                now = _visible_slides(car)["visible"]
                if (now and min(now) >= first_unseen) or nxt.is_disabled() or \
                        (now and max(now) >= total):
                    break
    return saved


def capture_other_tabs(page: Page, number: int, name: str) -> list:
    """Click every tab that isn't already open: full page, then its carousels."""
    saved = []
    for label in TABS.get(name, []):
        tab = page.locator("[role='tab']").filter(has_text=label).first
        if not tab.count():
            log(f"  Tab '{label}' not found - skipping")
            continue
        if tab.get_attribute("aria-selected") == "true":
            log(f"  Tab '{label}' was already open - captured with the page")
            continue
        dismiss_popups(page)
        _click(tab)
        page.wait_for_timeout(2500)
        log(f"  Tab '{label}'")
        tslug = slugify(label)
        full_page(page, number, f"{name}_{tslug}_full_page")
        saved += capture_all_carousels(page, number, f"{name}_{tslug}")
    return saved


def capture_page(page: Page, number: int, name: str, url: str) -> None:
    log(f"[{number}] {name}: {url}")
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    full_page(page, number, name)                 # 1. whole page (no FAQs)
    capture_all_carousels(page, number, name)     # 2. sliding cards
    capture_other_tabs(page, number, name)        # 3. other tab(s): same again
