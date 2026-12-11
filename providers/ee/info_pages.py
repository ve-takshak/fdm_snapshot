"""EE information pages: plan tabs, contract tabs, accordions, the roaming help pages, Why EE."""

from playwright.sync_api import Page, TimeoutError as PWTimeout

from . import bridge
from .bridge import log

from .home_mobile import (
    scroll_into_view_below_header,
    already_captured,
    dismiss_popups,
    screenshot_sections,
    build_output_path,
    slugify,
)
from .home_mobile import wait_for_page, capture_slide_banner
from .sim_only import preload_banner_backgrounds
from .safer_sims import full_page, _click, _visible_slides, _SEEN_CAROUSELS

# Pages that only get ONE full-page screenshot (no FAQs, no clicking)
FULL_PAGE_ONLY = {"plans_and_packs", "inclusive_extras", "free_sim"}

# Pages with the big sliding hero banners (Previous / "1 of 3" / Pause / Next):
# each banner gets its own screenshot, same as EE One in part 2
HERO_BANNER_PAGES = {"why_ee"}

# Help hub pages: for every accordion (open it -> full page), visit every link
# inside it (full page + its FAQs one at a time). Each linked page only once.
HELP_HUB_PAGES = {"help_roaming"}
HUB_ITEMS = ".lc-AccordionGroupEE .accordion-item"
_VISITED_PAGES = bridge.PerBrowserSet()

# Pages whose accordions are opened ONE AT A TIME (screenshot after each)
ONE_BY_ONE_ACCORDIONS = {"international_calls"}
# in the country-list block AND on their own (e.g. "The legal bit")
ACCORDION_HEADERS = ".accordion__panel-header"


def capture_new_cards_only(page: Page, number: int, prefix: str) -> list:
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
        if label.lower().startswith("undefined"):  # EE leaves some sliders unnamed
            label = f"carousel {i}"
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


# Plan-type tabs ("30-day Saver Plan / 30-day Plan / Talk and Text Plan /
# Safer SIMs"): the one already selected is in the first full-page shot, so
# click each OTHER tab and take a full-page screenshot of it
PLAN_TABS = "#custom-fog-tabs [role='tab']"


def capture_plan_tabs(page: Page, number: int, name: str) -> None:
    tabs = page.locator(PLAN_TABS)
    if not tabs.count():
        log("  Plan-type tabs not found - skipping")
        return
    labels = [tabs.nth(i).inner_text().strip() for i in range(tabs.count())]
    log(f"  Plan-type tabs: {labels}")
    for i, label in enumerate(labels):
        tab = page.locator(PLAN_TABS).nth(i)
        if tab.get_attribute("aria-selected") == "true":
            log(
                f"  Tab '{label}' was already selected - in the full-page shot")
            continue
        dismiss_popups(page)
        _click(tab)
        page.wait_for_timeout(2500)  # plan cards below update
        log(f"  Tab '{label}'")
        full_page(page, number, f"{name}_{slugify(label)}")


# Data SIM page: contract-length tabs ("1 Months / 24 Months") above the plan
# table. The open one is in the first full-page shot -> click each OTHER one
LENGTH_TABS = ".available-plans ul.tabs__tab-list li.tabs__tab"


def capture_length_tabs(page: Page, number: int, name: str) -> None:
    tabs = page.locator(f"{LENGTH_TABS}:visible")
    if not tabs.count():
        log("  Contract-length tabs not found - skipping")
        return
    labels = [tabs.nth(i).inner_text().strip() for i in range(tabs.count())]
    log(f"  Contract-length tabs: {labels}")
    for i, label in enumerate(labels):
        li = page.locator(f"{LENGTH_TABS}:visible").nth(i)
        if "tabs__tab--on" in (li.get_attribute("class") or ""):
            log(f"  Tab '{label}' was already open - in the full-page shot")
            continue
        dismiss_popups(page)
        _click(li.locator("a.tabTitle").first)
        page.wait_for_timeout(2500)  # plan table switches
        log(f"  Tab '{label}'")
        full_page(page, number, f"{name}_{slugify(label)}")


def capture_accordions_one_by_one(page: Page, number: int, name: str) -> list:
    """Open one accordion (e.g. 'The International: 50 countries'), screenshot
    the accordion list with it open, close it, open the next ... until done."""
    saved = []
    headers = page.locator(ACCORDION_HEADERS)
    count = headers.count()
    if not count:
        log("  No accordions found - skipping")
        return saved
    # for each header, the block it sits in -> what goes in its screenshot
    # (the country lists share one block; "The legal bit" has its own)
    page.evaluate(
        """sel => document.querySelectorAll(sel).forEach((h, i) => {
            const li = h.closest('li.accordion-item, li');
            const block = li ? (li.parentElement || li) : (h.parentElement.parentElement || h.parentElement);
            block.setAttribute('data-ss-acc-' + i, '1');
        })""",
        ACCORDION_HEADERS,
    )
    log(f"  Accordions: {count}, opening one at a time")

    def close_all():
        for j in range(count):
            h = headers.nth(j)
            if h.get_attribute("aria-expanded") == "true":
                _click(h)
                page.wait_for_timeout(500)

    for i in range(count):
        h = headers.nth(i)
        title = h.inner_text().strip()
        if already_captured("faq", title):
            log(f"  '{title}' - already captured, skipping")
            continue
        close_all()
        dismiss_popups(page)
        _click(h)
        try:
            page.wait_for_function(
                "el => el.getAttribute('aria-expanded') === 'true'",
                arg=h.element_handle(), timeout=3000)
        except PWTimeout:
            pass
        page.wait_for_timeout(800)  # open animation
        h.evaluate("el => el.blur()")
        page.mouse.move(5, 5)
        out = build_output_path(
            number, f"{name}_faq_{i + 1:02d}_{slugify(title)[:40]}")
        block = page.locator(f"[data-ss-acc-{i}='1']").first
        screenshot_sections(page, [block], out, "section")
        log(f"  '{title}' -> {out}")
        saved.append(out)
    close_all()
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


def reset_memory() -> None:
    _VISITED_PAGES.clear()


def _norm(url: str) -> str:
    """Same page = same address without #part, ?query or trailing slash."""
    return url.split("#")[0].split("?")[0].rstrip("/").lower()


def _open_hub_item(page: Page, i: int) -> str:
    """Make sure accordion i is open; returns its title."""
    item = page.locator(HUB_ITEMS).nth(i)
    header = item.locator("button.lc-AccordionEE-header").first
    title = header.inner_text().strip()
    if "lc-AccordionEE--expanded" not in (item.get_attribute("class") or ""):
        dismiss_popups(page)
        _click(header)
        page.wait_for_timeout(1500)  # open animation
    return title


def capture_help_hub(page: Page, number: int, name: str, url: str) -> None:
    _VISITED_PAGES.add(_norm(url))
    count = page.locator(HUB_ITEMS).count()
    if not count:
        log("  No accordions found on the help page - skipping")
        return
    log(f"  Help accordions: {count}")

    for i in range(count):
        # come back to the hub page for every accordion after the first
        if i > 0:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            wait_for_page(page)
            dismiss_popups(page)
        item = page.locator(HUB_ITEMS).nth(i)
        was_open = "lc-AccordionEE--expanded" in (
            item.get_attribute("class") or "")
        title = _open_hub_item(page, i)
        aslug = slugify(title)[:30]
        log(f"  Accordion {i + 1}/{count}: '{title}'")
        if i > 0 or not was_open:
            # the default-open one is already in the first full-page shot
            full_page(page, number, f"{name}_{aslug}")

        # every link inside this accordion (full addresses, in order, no repeats)
        links = item.evaluate(
            """it => [...it.querySelectorAll('.lc-AccordionEE-panel a[href]')]
                     .map(a => ({href: a.href, text: a.innerText.trim()}))"""
        )
        for link in links:
            href, text = link["href"], link["text"] or link["href"]
            if "ee.co.uk" not in href:
                log(f"    '{text}' is not an EE page - skipping")
                continue
            key = _norm(href)
            if key in _VISITED_PAGES:
                log(f"    '{text}' - already captured, skipping")
                continue
            _VISITED_PAGES.add(key)
            log(f"    Link '{text}': {href}")
            try:
                page.goto(href, wait_until="domcontentloaded", timeout=60000)
                _VISITED_PAGES.add(_norm(page.url))  # if it redirected
                lname = f"{name}_{aslug}_{slugify(text)[:40]}"
                full_page(page, number, lname)
                # FAQs on that page: open one at a time, screenshot each
                capture_faqs_one_by_one_stable(page, number, lname)
            except Exception as e:
                bridge.error(f"help link {text}", e)


def capture_page(page: Page, number: int, name: str, url: str) -> None:
    log(f"[{number}] {name}: {url}")
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    # 1. whole page (popups closed, images loaded, FAQs left closed)
    full_page(page, number, name)
    # every carousel on the page (found automatically; already-captured ones
    # are skipped, so the later calls below don't repeat them)
    if name not in HERO_BANNER_PAGES:
        capture_new_cards_only(page, number, name)
    if name == "data_sim":
        # 2. the other contract-length tab(s) -> full page each
        capture_length_tabs(page, number, name)
        return
    if name in HELP_HUB_PAGES:
        # 2. each accordion -> full page, then every link inside it
        capture_help_hub(page, number, name, url)
        return
    if name in HERO_BANNER_PAGES:
        # 2. every hero banner, one by one
        preload_banner_backgrounds(page)
        capture_slide_banner(page, number, name)
        # 3. card carousels: Next until no card is left unseen
        #    (first cards already in the full-page shot)
        capture_new_cards_only(page, number, name)
        return
    if name in FULL_PAGE_ONLY:
        return  # just the full page
    if name in ONE_BY_ONE_ACCORDIONS:
        # 2. open the accordions one at a time, screenshot each
        capture_accordions_one_by_one(page, number, name)
        return
    # 2. every carousel with Previous / Next (e.g. "Why Pay as you go with EE"):
    #    the first cards are already in the full-page shot, so click Next and
    #    screenshot only when NEW cards come in, until every card has been shown
    capture_new_cards_only(page, number, name)
    # 3. plan-type tabs: every tab except the one already selected -> full page
    capture_plan_tabs(page, number, name)
