"""EE One and SIM only (every tab and contract filter, and a basket journey per plan)."""

from playwright.sync_api import Page

from .home_mobile import (
    full_page_screenshot,
    plain_full_page,
    wait_for_page,
    dismiss_popups,
    wait_for_all_images,
    capture_slide_banner,
    capture_carousel_group,
    screenshot_sections,
    build_output_path,
    get_visible_slides,
    capture_popup_if_any,
    pause_dialog_handler,
    resume_dialog_handler,
    slugify,
    choose_plan,
    click_option,
    BASKET_DRAWER,
    stamp_url,
    _handle_accessory_popup,
    capture_all_new_cards,
)
from playwright.sync_api import TimeoutError as PWTimeout

from . import bridge
from .bridge import log

# Pages whose first full-page screenshot should NOT open the FAQs
NO_FAQ_PAGES = {"ee_one"}

# Pages with the sliding hero banner (Previous / "1 of 2" / Pause / Next):
# screenshot every banner one by one, same as the /mobile banner in part 1
SLIDE_BANNER_PAGES = {"ee_one"}

# Card carousels with Previous / Next buttons: screenshot the section, click Next
# until every card has been shown (no card captured twice), same as part 1.
# "sections" = the heading above the cards; crop "section" = just that section.
CAROUSEL_GROUPS = {
    "ee_one": [
        {"name": "benefits",
         "sections": ["Benefits of having broadband, mobile and TV with EE"],
         "crop": "section"},
    ],
}


# Tabbed sections (e.g. "Discover EE One": I'm new to EE / I'm an EE Mobile
# customer / ...): click every tab; for each tab screenshot the section, open the
# and click the tab's own Next button (if it has a
# sliding row of cards) until every card has been shown.
TAB_SECTIONS = {
    "ee_one": [
        {"name": "discover_ee_one", "heading": "Discover EE One"},
    ],
}


def _load_lazy_images(page: Page, section) -> None:
    """Images here use data-src (lazyload) - load them all and wait."""
    section.evaluate(
        """s => s.querySelectorAll('img[data-src]').forEach(i => {
               if (!i.src || i.src.startsWith('data:')) i.src = i.dataset.src; })"""
    )
    try:
        page.wait_for_function(
            """sel => [...document.querySelectorAll(sel + ' img')]
                    .filter(i => i.offsetParent !== null)
                    .every(i => i.complete && i.naturalWidth > 0)""",
            arg=f"[data-ss-tabsection]",
            timeout=8000,
        )
    except PWTimeout:
        pass
    page.wait_for_timeout(600)


def capture_tab_section(page: Page, number: int, name: str, cfg: dict) -> list:
    found = page.evaluate(
        """heading => {
            const h = [...document.querySelectorAll('h1, h2, h3, .lc-Heading')]
                .find(e => e.textContent.trim().toLowerCase() === heading.toLowerCase());
            if (!h) return false;
            const sec = h.closest('.lc-Container--section') || h.parentElement;
            sec.setAttribute('data-ss-tabsection', '1');
            return true;
        }""",
        cfg["heading"],
    )
    if not found:
        log(f"  '{cfg['heading']}' section not found - skipping")
        return []
    section = page.locator("[data-ss-tabsection='1']").first
    tabs = section.locator("[role='tab']")
    log(f"  '{cfg['heading']}': {tabs.count()} tab(s)")

    saved = []
    try:
        for t in range(tabs.count()):
            tab = tabs.nth(t)
            label = tab.inner_text().strip()
            tslug = slugify(label)[:40]
            tab.scroll_into_view_if_needed(timeout=5000)
            dismiss_popups(page)
            tab.click(timeout=5000)
            page.wait_for_timeout(1500)
            log(f"  Tab '{label}'")
            panel = page.locator(f"#{tab.get_attribute('aria-controls')}")

            # sliding cards in this tab? (look ONLY inside this tab's panel -
            # the tabs reuse the same carousel id, so ids can't be trusted)
            carousel = panel.locator(
                "[aria-roledescription='carousel']:visible").first
            has_carousel = carousel.count() > 0
            nxt = panel.locator("button[aria-label='Next']:visible").first
            prv = panel.locator("button[aria-label='Previous']:visible").first

            def slides_now() -> dict:
                if not has_carousel:
                    return {"visible": [], "total": 0}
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

            def can_click(btn) -> bool:
                return btn.count() > 0 and btn.is_visible() and btn.is_enabled()

            if has_carousel:
                for _ in range(20):  # rewind to the first card
                    if not can_click(prv):
                        break
                    prv.click(timeout=3000)
                    page.wait_for_timeout(600)

            seen, step = set(), 1
            for _ in range(30):
                _load_lazy_images(page, section)
                info = slides_now()
                visible, total = set(info["visible"]), info["total"]
                new = visible - seen
                if step == 1 or new:
                    page.mouse.move(5, 5)
                    if can_click(nxt):
                        nxt.evaluate("b => b.blur()")
                    sliding = has_carousel and total > len(visible)
                    suffix = f"_{step:02d}" if sliding else ""
                    out = build_output_path(
                        number, f"{name}_{cfg['name']}_{tslug}{suffix}")
                    screenshot_sections(page, [section], out, "section")
                    log(f"  -> {out}  (cards {sorted(visible)} of {total})" if has_carousel
                          else f"  -> {out}")
                    saved.append(out)
                    seen |= visible
                    step += 1
                # more cards to slide in? click Next until a new card shows
                if not has_carousel or len(seen) >= total or not can_click(nxt):
                    break
                nxt.click(timeout=3000)
                page.wait_for_timeout(900)
    except Exception as e:
        bridge.error(cfg["heading"], e)
    return saved


# Pages with a tab bar (Deals / Standard / Additional SIMs ...) and, under it,
# filter chips (24 months / 12 months ... ; "Sort" is ignored).
# For every tab -> for every chip -> full-page screenshot   (n tabs x m chips)
TABS_X_CHIPS_PAGES = {"sim_only"}
TAB_BAR_TABS = "[class*='TabsBar'] [role='tab']"
FILTER_CHIPS = "#dynamic-filter-chips [data-testid='dynamic-filter-item'] button.lc-Chip"


def _click(page: Page, el) -> None:
    """Normal click; if the element is covered/off-screen, click it via JS."""
    try:
        el.scroll_into_view_if_needed(timeout=3000)
        el.click(timeout=4000)
    except Exception:
        el.evaluate("e => e.click()")


def _chip_labels(page: Page) -> list:
    chips = page.locator(FILTER_CHIPS)
    labels = []
    for i in range(chips.count()):
        lab = (chips.nth(i).get_attribute("aria-label")
               or chips.nth(i).inner_text()).strip()
        if lab and lab.lower() != "sort" and lab not in labels:
            labels.append(lab)
    return labels


def capture_tabs_x_chips(page: Page, number: int, name: str) -> list:
    saved = []
    tabs = page.locator(TAB_BAR_TABS)
    try:
        tabs.first.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        log("  Tab bar not found - skipping tabs x chips")
        return saved
    tab_labels = [tabs.nth(i).inner_text().strip()
                  for i in range(tabs.count())]
    log(f"  Tabs: {tab_labels}")

    for t_label in tab_labels:
        tab = page.locator(TAB_BAR_TABS).filter(has_text=t_label).first
        dismiss_popups(page)
        _click(page, tab)
        page.wait_for_timeout(2500)
        log(f"  Tab '{t_label}'")

        chip_labels = _chip_labels(page)
        if not chip_labels:
            # no month chips under this tab -> one screenshot of the tab
            wait_for_all_images(page)
            saved.append(plain_full_page(
                page, number, f"{name}_{slugify(t_label)}"))
            continue
        log(f"    Chips: {chip_labels}")

        for c_label in chip_labels:
            chip = page.locator(
                f"{FILTER_CHIPS}[aria-label='{c_label}']").first
            if not chip.count():
                chip = page.locator(FILTER_CHIPS).filter(
                    has_text=c_label).first
            if not chip.count():
                log(f"    Chip '{c_label}' disappeared - skipping")
                continue
            # don't click a chip that is already on (that could switch it off)
            if chip.get_attribute("aria-pressed") != "true":
                dismiss_popups(page)
                _click(page, chip)
                page.wait_for_timeout(2500)
            log(f"    Chip '{c_label}'")
            wait_for_all_images(page)
            saved.append(plain_full_page(
                page, number, f"{name}_{slugify(t_label)}_{slugify(c_label)}"))
    return saved


# After the tabs x chips: for each basket journey (tab + 24 months), pick a plan
# card, choose Physical SIM, the sticky bar's Continue, then on the next page:
# Scam Guard No thanks -> Continue without Scam Guard -> Choose later ->
# Spend Cap No -> full-page screenshot -> Add to basket -> basket screenshot
SIM_PLAN_PAGES = {"sim_only"}

# Which (tab, contract chip) combinations go all the way to the basket - EVERY
# plan card on them gets its own basket journey.
# Every other chip (12 months ...) only gets its full-page shot in tabs x chips.
SIMO_BASKETS = [
    ("Deals", "24 months"),
    ("Standard", "24 months"),
    ("Safer SIMs", "24 months"),
]


def fresh_start(page: Page, url: str) -> None:
    """Empty basket for the next journey: forget cookies + site storage, reload."""
    page.context.clear_cookies()
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.evaluate(
            "() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }")
    except Exception:
        pass
    page.reload(wait_until="domcontentloaded", timeout=60000)
    wait_for_page(page)
    dismiss_popups(page)


PLAN_INPUTS = "[data-testid='plan-select-group'] input[name='plan-select-group']"


def _plans_on_tab(page: Page, tab_label: str, chip_label: str) -> list:
    """Open the tab + chip and list its plan cards: [(input value, plan name)]."""
    _open_tab_and_chip(page, tab_label, chip_label)
    try:
        page.locator(PLAN_INPUTS).first.wait_for(
            state="attached", timeout=15000)
    except PWTimeout:
        return []
    return page.locator(PLAN_INPUTS).evaluate_all(
        """els => els.map(e => {
            const l = document.querySelector(`label[for='${e.id}']`);
            const n = l && l.querySelector("[data-testid='plan-name']");
            return [e.value, n ? n.innerText.trim() : e.value];
        })""")


def simo_baskets(page: Page, number: int, name: str, url: str) -> list:
    """Deals / Standard / Safer SIMs on 24 months: EVERY plan card gets its own
    journey: plan -> Physical SIM -> Continue -> extras -> full page -> Add to
    basket -> basket. Each journey starts with an empty basket, so its basket
    screenshot shows only that plan."""
    saved = []
    for tab_label, chip_label in SIMO_BASKETS:
        try:
            fresh_start(page, url)
            plans = _plans_on_tab(page, tab_label, chip_label)
        except Exception as e:
            bridge.error(f"{tab_label} / {chip_label} plans", e)
            continue
        log(f"  {tab_label} / {chip_label}: {len(plans)} plan(s) -> "
              f"{[p_name for _, p_name in plans]}")
        for n_, (value, plan_name) in enumerate(plans, 1):
            log(
                f"  --- Basket journey {n_}/{len(plans)}: {tab_label} / {chip_label} / {plan_name} ---")
            try:
                fresh_start(page, url)
                saved += choose_sim_plan_and_continue(
                    page, number, name, tab_label, chip_label,
                    plan_value=value, plan_name=plan_name, plan_no=n_)
            except Exception as e:
                bridge.error(f"basket journey {tab_label} / {plan_name}", e)
    return saved


def _open_tab_and_chip(page: Page, tab_label: str, chip_label: str) -> str:
    """Click the tab (and the contract chip). Returns the tab's text ('' if not found)."""
    tabs = page.locator(TAB_BAR_TABS)
    try:
        tabs.first.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        log("  Tab bar not found")
        return ""
    tab = tabs.filter(has_text=tab_label).first if tab_label else tabs.first
    if not tab.count():
        log(f"  Tab '{tab_label}' not found")
        return ""
    label = tab.inner_text().strip()
    dismiss_popups(page)
    _click(page, tab)
    page.wait_for_timeout(2500)
    if chip_label:
        chip = page.locator(f"{FILTER_CHIPS}[aria-label='{chip_label}']").first
        if not chip.count():
            chip = page.locator(FILTER_CHIPS).filter(has_text=chip_label).first
        if chip.count():
            if chip.get_attribute("aria-pressed") != "true":
                _click(page, chip)
                page.wait_for_timeout(2500)
        else:
            log(
                f"  Chip '{chip_label}' not on this tab - using the plans as shown")
    return label


def _choose_plan_by_value(page: Page, value: str, plan_name: str) -> bool:
    """Select the plan card with this value (clicks near its top-left corner so
    the (i) 'Learn more' button isn't hit) and confirm it's selected."""
    box = page.locator(f"{PLAN_INPUTS}[value='{value}']").first
    try:
        box.wait_for(state="attached", timeout=15000)
    except PWTimeout:
        log(f"  Plan '{plan_name}' not found")
        return False
    label = page.locator(f"label[for='{box.get_attribute('id')}']").first

    def selected() -> bool:
        try:
            return box.is_checked() or box.evaluate("el => !!el.closest('.lc-SelectPanel--checked')")
        except Exception:
            return False

    for _ in range(3):
        if selected():
            break
        label.scroll_into_view_if_needed(timeout=5000)
        dismiss_popups(page)
        label.click(position={"x": 25, "y": 25}, timeout=5000)
        for _ in range(30):
            if selected():
                break
            page.wait_for_timeout(100)
    page.wait_for_timeout(1500)
    log(
        f"  Plan: {plan_name} {'(selected)' if selected() else '(could not confirm selection)'}")
    return True


_UNCLIP_DIALOG_JS = """
(dlg) => {
  // remove the scroll limit on the popup content (and its parents) so all of it shows
  const changed = [];
  const els = [dlg, ...dlg.querySelectorAll('*')];
  let p = dlg.parentElement;
  while (p && p !== document.body) { els.push(p); p = p.parentElement; }
  for (const el of els) {
    const cs = getComputedStyle(el);
    const scrolls = /(auto|scroll|hidden)/.test(cs.overflowY) && el.scrollHeight > el.clientHeight + 2;
    if (scrolls || cs.maxHeight !== 'none') {
      changed.push([el, el.getAttribute('style')]);
      el.style.setProperty('max-height', 'none', 'important');
      el.style.setProperty('overflow', 'visible', 'important');
      if (scrolls) el.style.setProperty('height', 'auto', 'important');
    }
  }
  window.__eeDialogRestore = () => {
    for (const [el, st] of changed) {
      if (st === null) el.removeAttribute('style'); else el.setAttribute('style', st);
    }
  };
  const r = dlg.getBoundingClientRect();
  return Math.ceil(r.height);
}
"""


def _screenshot_full_dialog(page: Page, number: int, file_name: str) -> list:
    """Screenshot a popup whose content has its own scroll bar: unclip it, make the
    window tall enough for the whole popup, take ONE shot, then put it all back."""
    dialog = page.locator(
        "[role='dialog']:visible, [aria-modal='true']:visible").last
    try:
        dialog.wait_for(state="visible", timeout=8000)
    except PWTimeout:
        log("  Plan popup didn't open")
        return []
    page.wait_for_timeout(1000)  # open animation + image
    original = page.viewport_size or {"width": 1440, "height": 900}
    out = build_output_path(number, file_name)
    try:
        h = dialog.evaluate(_UNCLIP_DIALOG_JS)
        need = min(max(original["height"], h + 200), 15000)
        if need > original["height"]:
            page.set_viewport_size(
                {"width": original["width"], "height": need})
        page.wait_for_timeout(1200)
        wait_for_all_images(page)
        page.screenshot(path=str(out), animations="disabled")
        stamp_url(out, page.url)
        log(f"  Popup (whole content) -> {out}")
    finally:
        try:
            page.evaluate(
                "() => window.__eeDialogRestore && window.__eeDialogRestore()")
        except Exception:
            pass
        page.set_viewport_size(original)
        page.wait_for_timeout(800)
    return [out]


def _choose_safer_plan(page: Page, number: int, name: str, value: str,
                       plan_name: str) -> list:
    """Safer SIMs: click the (i) button on the plan card -> screenshot the plan
    popup -> 'Choose this plan'. Falls back to clicking the card if needed."""
    saved = []
    box = page.locator(f"{PLAN_INPUTS}[value='{value}']").first
    try:
        box.wait_for(state="attached", timeout=15000)
    except PWTimeout:
        log(f"  Plan '{plan_name}' not found")
        return saved
    # the (i) button sits in the plan card: nearest ancestor that has a button
    info = box.locator("xpath=ancestor::*[.//button][1]").locator(
        "button.lc-IconButton, button:has(.lc-IconButton-content), button:has(svg)").first
    try:
        info.wait_for(state="visible", timeout=8000)
        info.scroll_into_view_if_needed(timeout=5000)
        dismiss_popups(page)
        _click(page, info)
        log(f"  Plan '{plan_name}': (i) clicked")
        # screenshot the WHOLE popup (its content scrolls), then 'Choose this plan'
        saved += _screenshot_full_dialog(page,
                                         number, f"{name}_popup_plan_info")
        choose = page.locator("[role='dialog']:visible, [aria-modal='true']:visible").last \
            .locator("button[aria-label='Choose this plan']").first
        if choose.count() and choose.is_visible():
            choose.click(timeout=5000)
            log("  Popup answered: Choose this plan")
        else:
            log("  'Choose this plan' not found in popup")
            dismiss_popups(page)
        page.wait_for_timeout(1500)
    except PWTimeout:
        log(f"  Plan '{plan_name}': (i) button not found")
    # make sure the plan really is selected (falls back to clicking the card)
    try:
        chosen = box.is_checked() or box.evaluate(
            "el => !!el.closest('.lc-SelectPanel--checked')")
    except Exception:
        chosen = False
    if chosen:
        log(f"  Plan: {plan_name} (selected)")
    else:
        _choose_plan_by_value(page, value, plan_name)
        saved += capture_popup_if_any(page, number, name, "plan",
                                      prefer=("Choose this plan", "Cancel"),
                                      wait_ms=4000)
    return saved


def choose_sim_plan_and_continue(page: Page, number: int, name: str,
                                 tab_label: str = None, chip_label: str = None,
                                 plan_value: str = None, plan_name: str = None,
                                 plan_no: int = 1) -> list:
    saved = []
    first_label = _open_tab_and_chip(page, tab_label, chip_label)
    if not first_label:
        return saved
    log(f"  Tab '{first_label}'" +
          (f" / '{chip_label}'" if chip_label else ""))
    # file names for this journey, e.g. sim_only_standard_24_months_03_25gb_sim_basket
    name = f"{name}_{slugify(first_label)}" + \
        (f"_{slugify(chip_label)}" if chip_label else "") + \
        (f"_{plan_no:02d}_{slugify(plan_name)[:30]}" if plan_name else "")

    pause_dialog_handler(page)  # popups from here on get screenshotted
    try:
        # 1) the plan card for this journey (or the first one)
        safer = bool(tab_label and "safer" in tab_label.lower())
        if safer and plan_value:
            # Safer SIMs: (i) on the plan card -> popup (screenshot) -> Choose this plan
            saved += _choose_safer_plan(page, number, name, plan_value,
                                        plan_name or plan_value)
        else:
            ok = (_choose_plan_by_value(page, plan_value, plan_name or plan_value)
                  if plan_value else choose_plan(page, 0))
            if not ok:
                return saved
            # a popup can open here, e.g. "What to expect from Safer SIMs"
            # (Cancel / Continue with this plan) -> screenshot it, then press Cancel
            saved += capture_popup_if_any(page, number, name, "plan",
                                          prefer=("Cancel",), wait_ms=4000)

        # 2) Physical SIM
        if click_option(page, "input[name='sim-type-selector'][value='SIM']", "Physical SIM", 20000):
            page.wait_for_timeout(1500)
            saved += capture_popup_if_any(page, number, name, "physical_sim")
        wait_for_all_images(page)
        saved.append(plain_full_page(
            page, number, f"{name}_plan_physical_sim"))

        # 3) Continue (the one in the sticky bar at the bottom)
        cont = page.locator(
            "button[data-testid='continue-button']:visible").first
        try:
            cont.wait_for(state="visible", timeout=15000)
        except PWTimeout:
            log("  'Continue' didn't appear")
            return saved
        start_url = page.url
        dismiss_popups(page)
        _click(page, cont)
        log("  Continue: clicked")
        try:
            page.wait_for_url(lambda u: u != start_url, timeout=30000)
        except PWTimeout:
            pass
        page.wait_for_load_state("domcontentloaded", timeout=60000)
        wait_for_page(page)
        saved += capture_popup_if_any(page, number, name, "continue")
        log(f"  Now on: {page.url}")

        # 3b) some plans (with Netflix / Apple / Google AI / TNT Sports etc.) start
        #     with "1 Choose Inclusive Extra" -> Choose later. Scam Guard, Add-ons
        #     and Spend Cap stay locked until this step is done.
        saved += _choose_later_inclusive_extra(page, number, name)

        # 4) Scam Guard -> No thanks -> popup "Continue without Scam Guard"
        if click_option(page, "[data-testid='no-thanks-ctn'] input[name='addon-select-group']",
                        "Scam Guard: No thanks", 30000):
            saved += capture_popup_if_any(
                page, number, name, "no_scam_guard",
                prefer=("[data-testid='bottom-cta']",
                        "Continue without Scam Guard"),
                wait_ms=5000)

        # 5) Add-ons -> Choose later
        later = page.locator("#entertainment button[data-testid='addonSelectBtn'], "
                             "#entertainment button:has-text('Choose later')").first
        try:
            later.wait_for(state="visible", timeout=15000)
            _click(page, later)
            log("  Add-ons: Choose later")
            page.wait_for_timeout(1500)
            saved += capture_popup_if_any(page, number, name, "choose_later")
        except PWTimeout:
            log("  'Choose later' not found - skipping")

        # 6) Spend Cap -> No, I don't want a spend cap
        if click_option(page, "input[name='spend-cap-opt-in'][value='no']", "Spend Cap: No", 15000):
            saved += capture_popup_if_any(page, number, name, "spend_cap")

        # 7) whole page
        wait_for_all_images(page)
        saved.append(plain_full_page(
            page, number, f"{name}_checkout_full_page"))

        # 8) Add to basket -> accessory popup (No thanks) -> basket drawer ->
        #    View full details -> ONE screenshot: the whole page with the full basket open
        saved += capture_basket_whole_page(page, number, name)
    finally:
        resume_dialog_handler(page)
    return saved


def _choose_later_inclusive_extra(page: Page, number: int, name: str) -> list:
    """'Choose Inclusive Extra' step (only on some plans): press its 'Choose later'.
    The page shows this step first; the Add-ons 'Choose later' (#entertainment)
    is handled later, so that one is left alone here."""
    heading = page.get_by_text("Choose Inclusive Extra", exact=False).first
    try:
        heading.wait_for(state="visible", timeout=8000)
    except PWTimeout:
        return []  # this plan has no Inclusive Extra step
    log("  Inclusive Extra step found")
    # first visible, enabled 'Choose later' button that is NOT the Add-ons one
    btn = None
    for _ in range(20):  # up to 10s
        buttons = page.locator("button:visible", has_text="Choose later")
        for i in range(buttons.count()):
            b = buttons.nth(i)
            try:
                if b.is_enabled() and not b.evaluate(
                        "el => !!el.closest('#entertainment')"):
                    btn = b
                    break
            except Exception:
                continue
        if btn:
            break
        page.wait_for_timeout(500)
    try:
        if not btn:
            raise PWTimeout("no button")
        btn.scroll_into_view_if_needed(timeout=5000)
        _click(page, btn)
        log("  Inclusive Extra: Choose later")
        page.wait_for_timeout(2000)
        return capture_popup_if_any(page, number, name, "inclusive_extra_later")
    except PWTimeout:
        log("  Inclusive Extra 'Choose later' not found - skipping")
        return []


def capture_basket_whole_page(page: Page, number: int, name: str) -> list:
    """Add to basket -> accessory popup (screenshot + No thanks) -> basket drawer
    -> 'View full details' (if there) -> ONE screenshot of the whole page with the
    full basket open on top of it."""
    saved = []
    add = page.locator(
        "button[data-testid='inline-add-to-basket-button']").first
    try:
        add.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        log("  'Add to basket' not found - skipping basket")
        return saved

    pause_dialog_handler(page)
    drawer = page.locator(BASKET_DRAWER).last
    original = page.viewport_size or {"width": 1440, "height": 900}
    try:
        for attempt in range(1, 4):
            if drawer.count() and drawer.is_visible():
                break
            _click(page, add)
            log(f"  Add to basket: clicked (try {attempt})")
            for _ in range(90):  # up to 45s
                if drawer.count() and drawer.is_visible():
                    break
                saved += _handle_accessory_popup(page, number, name)
                page.wait_for_timeout(500)
            if not (drawer.count() and drawer.is_visible()):
                log("  Basket didn't open - trying again")
        if not (drawer.count() and drawer.is_visible()):
            bridge.error(f"{name} basket", RuntimeError("the basket never opened"))
            return saved
        log("  Basket opened")
        page.wait_for_timeout(1500)

        details = drawer.locator("[data-testid='show-package']").first
        if details.count() and details.is_visible():
            _click(page, details)
            log("  Basket: View full details")
            page.wait_for_timeout(2000)

        # window as tall as the whole page (page behind shows top to bottom) ...
        page_h = page.evaluate("document.documentElement.scrollHeight")
        page.set_viewport_size({"width": original["width"],
                                "height": min(max(page_h, original["height"]), 15000)})
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(1500)
        # ... and tall enough that the basket itself no longer has to scroll
        find_scroller = """d => [d, ...d.querySelectorAll('*')].find(e =>
                             e.scrollHeight > e.clientHeight + 5 &&
                             ['auto', 'scroll'].includes(getComputedStyle(e).overflowY)) || null"""
        for _ in range(4):
            sc = drawer.evaluate_handle(find_scroller).as_element()
            if not sc:
                break
            extra = sc.evaluate("e => e.scrollHeight - e.clientHeight")
            vp = page.viewport_size
            page.set_viewport_size(
                {"width": vp["width"], "height": vp["height"] + extra + 40})
            page.wait_for_timeout(1000)

        page.mouse.move(5, 5)
        page.wait_for_timeout(800)
        out = build_output_path(number, f"{name}_basket")
        page.screenshot(path=str(out), animations="disabled")
        stamp_url(out, page.url)
        log(f"  Basket (whole page) -> {out}")
        saved.append(out)
    finally:
        page.set_viewport_size(original)
        resume_dialog_handler(page)
    return saved


def preload_banner_backgrounds(page: Page) -> None:
    """These banners are CSS background images (not <img>), so load every
    slide's picture up front - otherwise a slide can be shot half-drawn."""
    page.evaluate(
        """async () => {
            const urls = [...document.querySelectorAll("[data-testid='banner-image']")]
                .map(el => (getComputedStyle(el).backgroundImage.match(/url\\(["']?(.*?)["']?\\)/) || [])[1])
                .filter(Boolean);
            await Promise.all(urls.map(u => new Promise(res => {
                const img = new Image();
                img.onload = img.onerror = res;
                img.src = u;
                setTimeout(res, 10000);
            })));
        }"""
    )
    page.wait_for_timeout(500)


def open_from_top_menu(page: Page, label: str) -> None:
    """Click a link in the top menu (e.g. 'SIM-only') and wait for its page."""
    link = page.locator(
        f"a[data-testid='primary-link-item'][aria-label='{label}']").first
    link.wait_for(state="attached", timeout=15000)
    href = link.get_attribute("href")
    page.evaluate("window.scrollTo(0, 0)")
    dismiss_popups(page)
    try:
        link.click(timeout=5000)
        page.wait_for_url(href, timeout=30000)
        log(f"  Clicked '{label}' in the menu -> {page.url}")
    except Exception:
        # menu link hidden/covered - open the same page directly
        log(f"  Couldn't click '{label}' - opening {href}")
        page.goto(href, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_load_state("domcontentloaded", timeout=60000)


def capture_page(page: Page, number: int, name: str, url: str) -> None:
    """Open the page, close popups, let every image load, open FAQs, full-page
    screenshot, then (where set) each hero banner one by one."""
    log(f"[{number}] {name}: {url}")
    if url.startswith("nav:"):
        open_from_top_menu(page, url[4:])
    else:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
    # where this page really is (e.g. after clicking SIM-only)
    sim_url = page.url
    wait_for_page(page)
    dismiss_popups(page)
    wait_for_all_images(page)
    if name in NO_FAQ_PAGES:
        dismiss_popups(page)
        plain_full_page(page, number, name)        # page as it is, FAQs closed
    else:
        full_page_screenshot(page, number, name)   # opens every FAQ first

    if name in SLIDE_BANNER_PAGES:
        preload_banner_backgrounds(page)
        capture_slide_banner(page, number, name)

    for group in CAROUSEL_GROUPS.get(name, []):
        capture_carousel_group(page, number, name, group)

    for cfg in TAB_SECTIONS.get(name, []):
        capture_tab_section(page, number, name, cfg)

    # every OTHER carousel with Previous / Next (e.g. carousel-2): cards already
    # in the full-page shot are skipped, Next until every card has been shown
    capture_all_new_cards(page, number, name)

    if name in TABS_X_CHIPS_PAGES:
        capture_tabs_x_chips(page, number, name)

    if name in SIM_PLAN_PAGES:
        simo_baskets(page, number, name, sim_url)
