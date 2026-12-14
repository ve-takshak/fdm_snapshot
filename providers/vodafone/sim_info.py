"""Vodafone SIM only (plans and baskets), Vodafone Basics, terms, help and the other pages."""

import json
import re

from . import bridge
from . import mobile as v
from .bridge import log, run_state

PAGES = [
    # (name, url, options for vm_part1.capture_page)
    # whole page only - its banners are NOT captured separately
    ("sim_only", "https://www.vodafone.co.uk/sim-only", {"no_banners": True}),
    ("best_sim_only_deals", "https://www.vodafone.co.uk/sim-only/best-sim-only-deals", {}),
    # every SIM only plan card, for each plan type (default one first, then the
    # other), on 24 Months: 'Choose this plan' -> (popup dismissed) -> basket
    # with every dropdown opened -> full-page screenshot; basket emptied after
    ("sim_plans", "https://www.vodafone.co.uk/sim-only/best-sim-only-deals", {"sim_plans": True}),
    # Vodafone Basics: whole page, then every plan ('Choose 60GB plan' ...) ->
    # basket with every dropdown opened -> full-page screenshot; basket emptied after
    ("vodafone_basics", "https://www.vodafone.co.uk/sim-only/vodafone-basics", {}),
    ("basics_plans", "https://www.vodafone.co.uk/sim-only/vodafone-basics", {"basics_plans": True}),
    # Data only SIM: click every 'Select Data Plans Length' option (24 Months,
    # 30 Days, ... however many there are) and take a full-page screenshot of each
    ("data_only_sim", "https://www.vodafone.co.uk/data-only-sim", {"length_options": "duration-filter-group"}),
    # Broadband + SIM only deals: whole page (legal terms left closed - only one
    # can be open at a time), then each 'Our legal terms' item opened and
    # screenshotted one by one
    ("broadband_sim_only_deals", "https://www.vodafone.co.uk/broadband-sim-only-deals",
     {"accordions_one_by_one": ["legal"]}),
    # Pay monthly terms and conditions: whole page first (as it loads), then every
    # question / dropdown (Main terms, Trade-in..., TV..., Other terms, OneNumber)
    # opened one by one -> screenshot of each
    ("terms_pay_monthly", "https://www.vodafone.co.uk/terms-and-conditions/mobile/pay-monthly",
     {"accordions_one_by_one": True,
      # then only the LATEST PDF of the 'Vodafone Together' dropdown (the HBO Max
      # Standard with Ads / Vodafone Together terms): every page as a picture
      "pdfs_latest": ["Vodafone Together"]}),
    # Pay as you go SIM: whole page, then the plan cards slider - only the groups
    # AFTER the first one (Next button / dots); the first cards are in the full page
    ("pay_as_you_go_sim", "https://www.vodafone.co.uk/sim-only/pay-as-you-go-sim",
     {"later_groups_only": True}),
    # Free SIM campaign page: open the 'Learn more about our Pay as you go Plus
    # plans and free SIM' dropdown (and any other closed one), then the whole page
    ("freesim_payg_campaign", "https://freesim.vodafone.co.uk/check-out-payasyougo-campaign",
     {"open_collapse": True}),
    # Extras: a long page - scrolled to the bottom first so everything loads,
    # FAQs / terms opened, then joined from several screens (no repeated sticky
    # bars), plus banners / card carousels / tabs if any
    ("mobile_extras", "https://www.vodafone.co.uk/mobile/extras", {}),
    # Network: every dropdown opened (Stations with 4G and 5G connectivity, all
    # Legal terms ...) and then the whole page (+ banners / carousels / tabs)
    ("network", "https://www.vodafone.co.uk/network", {}),
    # Coverage map: whole page
    ("coverage_map", "https://www.vodafone.co.uk/network/coverage-map", {}),
    # Content control help page: every dropdown opened ('How does it work?',
    # 'How do I manage the bar?', 'Found a website you think should be
    # restricted?' ...), then the whole page
    ("content_control", "https://www.vodafone.co.uk/help/account/content-control", {}),
    # Secure Net: every FAQ + Legal terms dropdown opened, then the whole page
    ("securenet", "https://www.vodafone.co.uk/network/securenet", {}),
    # VeryMe Rewards: whole page
    # + every card slider (festival cards etc.): one picture per group after the first
    ("veryme_rewards", "https://www.vodafone.co.uk/my-vodafone-account/my-vodafone-app/vodafone-veryme-rewards",
     {"later_groups_only": True}),
    # Music, TV & sport: 'Terms and conditions' dropdown opened -> whole page,
    # then every card slider (Netflix, HBO Max, ... 4 groups): each group after the first
    # then 'Vodafone Entertainment terms and conditions' -> that T&C page with the
    # Entertainment dropdown open (whole page) + the latest Entertainment PDF
    ("music_tv_and_sport", "https://www.vodafone.co.uk/mobile/music-tv-and-sport",
     {"later_groups_only": True, "entertainment_terms": True}),
    # All for you: 2 tabs ('Benefits and rewards' = default, 'Vodafone EVO').
    # For each tab: whole page, then every card slider in it: each group after the first
    ("all_for_you", "https://www.vodafone.co.uk/all-for-you", {"tabs_full_page": True}),
    # Global roaming: zone tabs ('Pay monthly zones' = default, 'Pay as you go zones').
    # For each tab: whole page, then each 'See all ... destinations' button one by one
    # -> popup screenshot -> close
    ("global_roaming", "https://www.vodafone.co.uk/mobile/global-roaming",
     {"tabs_full_page": True, "tab_match": "pay monthly zones|pay as you go zones",
      "tab_popup_buttons": "button[aria-label^='See all' i]"}),
    # My Vodafone app: whole page
    ("my_vodafone_app", "https://www.vodafone.co.uk/my-vodafone-account/my-vodafone-app", {}),
    # New phones: whole page, then every card slider (Latest Apple phones, ...):
    # each group after the first. Then Terms and conditions per brand tab
    # (Apple = default, Samsung, Google, HONOR): all dropdowns open -> one picture each
    ("new_phones", "https://www.vodafone.co.uk/mobile/new-phones",
     {"later_groups_only": True, "no_tabs": True, "tab_sections": r"\bhonor\b|\bsamsung\b"}),
    # Apple Watch: dropdowns opened -> whole page, then banners one by one,
    # card sliders (each group after the first) and tabs
    ("apple_watch", "https://www.vodafone.co.uk/mobile/brands/apple/apple-watch",
     {"later_groups_only": True}),
    # iPads and tablets: tabs 'Tablets' (default) and 'Laptops'. For each tab:
    # whole page + later groups of any slider; banners (only sliding ones /
    # more than one) on the first tab
    ("ipads_and_tablets", "https://www.vodafone.co.uk/mobile/ipads-and-tablets",
     {"tabs_full_page": True, "tab_match": r"\b(tablets|laptops)\b", "tab_banners": True}),
    # Mobile broadband tablets: whole page; then in the default category
    # (Tablets) click each brand logo -> whole page; then the other category
    # (Laptops): whole page + each of its brand logos
    ("mobile_broadband_tablets", "https://www.vodafone.co.uk/mobile-broadband/tablets",
     {"device_list_brands": r"\b(tablets|laptops)\b"}),
    # Pay as you go: whole page (+ later groups of any slider, banners if sliding/several)
    ("pay_as_you_go", "https://www.vodafone.co.uk/mobile/pay-as-you-go", {"later_groups_only": True}),
    # Family: 'Phone deals for all the family' tabs (Basic phones = default,
    # Refurbished phones, Smartphones). Each tab: whole page, then every group
    # of its cards after the first (Next / dots)
    ("family", "https://www.vodafone.co.uk/family",
     {"tabs_full_page": True, "tab_match": r"basic phones|refurbished phones|smartphones"}),
    # Price changes: whole page, then each FAQ opened one at a time -> one picture each
    ("price_changes", "https://www.vodafone.co.uk/pricechanges",
     {"accordions_one_by_one": True, "later_groups_only": True, "decision_flow": True}),
    # Terms and conditions hub: dropdowns opened -> whole page (+ later card groups)
    ("terms_and_conditions", "https://www.vodafone.co.uk/terms-and-conditions", {"later_groups_only": True}),
    # Offers T&Cs: whole page, open this year's dropdown (2026), then every
    # unique link in it -> that offer page, whole page each
    ("terms_offers", "https://www.vodafone.co.uk/terms-and-conditions/mobile/offers", {"year_links": True}),
]

BASICS_URL = "https://www.vodafone.co.uk/sim-only/vodafone-basics"
BASICS_BUTTON = "a[aria-label^='Choose '][href*='basket'], button[aria-label^='Choose ']"

SIM_URL = "https://www.vodafone.co.uk/sim-only/best-sim-only-deals"
CARD_BUTTON = "button[data-testid^='plan-card-submit-button_']"


def screenshot_loose_banners(page):
    """Banners that are NOT inside a banner carousel (e.g. the 'New Vodafone TV'
    PartnerBannerApple banners in a plain list): one picture per banner.
    Banners inside a BannerCarousel are already done by capture_page."""
    banners = page.locator("[data-component-name^='PartnerBanner']")
    loose = []
    for i in range(banners.count()):
        b = banners.nth(i)
        if b.evaluate("e => !!e.closest('[data-component-name=\"BannerCarousel\"]')"):
            continue
        if not b.is_visible():
            continue
        loose.append(b)
    log(f"Banners outside a carousel: {len(loose)}")
    if len(loose) <= 1:
        if loose:
            log("  Only one banner and it doesn't slide - it is already in the full page")
        return
    v.hide_sticky(page, True)
    try:
        for k, b in enumerate(loose, start=1):
            try:
                title = " ".join(b.locator("h1, h2, h3").first.inner_text(timeout=2000).split())
            except Exception:
                title = ""
            name = f"{run_state.name}_banner_{k:02d}" + (f"_{v.slugify(title)}" if title else "")
            # the whole list item if the banner sits in one (keeps its spacing)
            box = b.locator("xpath=ancestor::li[1]")
            target = box if box.count() else b
            try:
                target.scroll_into_view_if_needed(timeout=5000)
                page.wait_for_timeout(600)
                v.element_screenshot(page, target, name)
            except Exception as e:
                bridge.error(f"banner {k}", e)
    finally:
        v.hide_sticky(page, False)


def visible_first(page, sel):
    """The first VISIBLE match (the page has hidden copies of some controls)."""
    loc = page.locator(f"{sel} >> visible=true").first
    return loc if loc.count() else page.locator(sel).first


def choose_tier(page, tier_id):
    label = visible_first(page, f"label[id='{tier_id}']")
    box = label.locator("input").first
    if not box.is_checked():
        label.scroll_into_view_if_needed(timeout=10000)
        label.click(timeout=10000)
        v.wait_for_page(page)


def choose_length(page, value=None):
    """Select a contract length (value like '24 Months' / '1 Months'); default 24 Months."""
    value = value or "24 Months"
    sel = f"label:has(input[name='contract-length-group'][value='{value}'])"
    if not page.locator(sel).count():
        log(f"  No '{value}' option - skipped")
        return
    label = visible_first(page, sel)
    radio = label.locator("input").first
    if not radio.is_checked():
        label.scroll_into_view_if_needed(timeout=10000)
        label.click(timeout=10000)
        v.wait_for_page(page)
    if not radio.is_checked():
        log(f"  '{value}' does NOT look selected")


def choose_24_months(page):
    radio = page.locator("input[name='contract-length-group'][value='24 Months']").first
    if not radio.count():
        log("  No '24 Months' option - skipped")
        return
    if not radio.is_checked():
        radio.locator("xpath=ancestor::label[1]").click(timeout=10000)
        v.wait_for_page(page)
    log(f"  24 Months {'selected' if radio.is_checked() else 'NOT selected?'}")


def other_lengths(page, tier):
    """Click every contract length except 24 Months and take a full-page
    screenshot of each (no cards / baskets for these)."""
    radios = page.locator("input[name='contract-length-group']")
    lengths = [(radios.nth(i).get_attribute("value"),
                radios.nth(i).get_attribute("aria-label") or radios.nth(i).get_attribute("value"))
               for i in range(radios.count())]
    for value, label in lengths:
        if value == "24 Months":
            continue
        log(f"  Contract length: {label}")
        radio = page.locator(f"input[name='contract-length-group'][value='{value}']").first
        try:
            radio.locator("xpath=ancestor::label[1]").click(timeout=10000)
            v.wait_for_page(page)
            if not radio.is_checked():
                log(f"    '{label}' does not look selected")
            set_sort(page)                  # keep Data (low to high) for this length too
            v.click_popups_closed(page)
            v.scroll_whole_page(page)
            v.page_shot(page, f"{run_state.name}_{tier}_{v.slugify(label)}")
        except Exception as e:
            bridge.error(f"contract length {label}", e)


SORT_OPTION = "dataAllowance.asc"      # Sort by: Data (low to high)


def set_sort(page, option=SORT_OPTION):
    """Set 'Sort by' (e.g. Data (low to high)) before the plans are captured."""
    if not page.locator("#sort-by").count():
        log("  No 'Sort by' box on the page")
        return
    btn = visible_first(page, "#sort-by")          # (there is a hidden copy too)
    any_item = page.locator(f"li[role='option'][id='{option}']").first
    want = (any_item.get_attribute("aria-label") or option).replace("Sort by:", "").strip() \
        if any_item.count() else option
    try:
        if " ".join(btn.inner_text(timeout=3000).split()).lower() == want.lower():
            return                                  # already sorted that way
        for attempt in range(3):
            btn.scroll_into_view_if_needed(timeout=5000)
            btn.click(timeout=5000)
            try:
                item = page.locator(f"li[role='option'][id='{option}'] >> visible=true").first
                item.wait_for(state="visible", timeout=4000)
                item.click(timeout=5000)
                break
            except Exception:
                page.keyboard.press("Escape")
                page.wait_for_timeout(800)
        v.wait_for_page(page)
        page.wait_for_timeout(800)
        now = " ".join(btn.inner_text(timeout=3000).split())
        log(f"  Sort by: {now}" + ("" if now.lower() == want.lower() else f"  (wanted '{want}')"))
    except Exception as e:
        log(f"  Could not set 'Sort by' to '{want}': {str(e).splitlines()[0]}")


TEST_VERSION_TRIES = 6     # times the SIM only page is opened to get its normal version


def plan_types_visible(page, wait_ms=8000):
    """True on the normal version of the SIM only page (plan type boxes showing);
    False on the 'Build your own plan' test version (they are hidden)."""
    try:
        page.locator("label[id^='plan-tier-'] >> visible=true").first.wait_for(state="visible", timeout=wait_ms)
        return True
    except Exception:
        return False


def forget_test_version(page, keep_basket):
    """Make Vodafone pick the page version again. On the plain SIM only page
    (basket empty anyway) forget the whole visit, like emptying the basket does.
    On the Vodafone Together page only the test data, so the plan in the basket
    (basketId / basketInfo cookies) stays: the Adobe Target 'mbox' cookies and the
    experiment dice rolls kept in the browser storage ('ggt-experience-dicerolls',
    'tobi:ld-context-bucket') - those decide which version is shown."""
    try:
        if keep_basket:
            page.context.clear_cookies(name=re.compile(r"^mbox", re.I))
            page.evaluate("() => { try { localStorage.removeItem('ggt-experience-dicerolls');"
                          " localStorage.removeItem('tobi:ld-context-bucket'); } catch (e) {} }")
        else:
            page.evaluate("() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }")
            page.context.clear_cookies()
    except Exception as e:
        log(f"    (could not clear the test cookies: {str(e).splitlines()[0]})")


def open_sim_page(page, tier_id=None, length=None, url=None):
    """Best SIM only deals page, plan type chosen, 24 Months, all cards loaded.
    url: another address of the same page (e.g. the Vodafone Together one,
    ...best-sim-only-deals?continueShopping=true).
    Vodafone runs an A/B test on this page: one version ('Build your own
    personalised plan') hides the plan types / contract lengths / Sort by.
    If that version comes up, the page is opened again (up to TEST_VERSION_TRIES)."""
    url = url or run_state.sim_url
    for version_try in range(1, TEST_VERSION_TRIES + 1):
        for attempt in range(3):
            try:
                # 'commit' = don't wait for every script/picture; we wait for the
                # plan cards ourselves below (the page can take very long to 'load')
                page.goto(url, wait_until="commit", timeout=60000)
                page.locator("input[name='plan-tier']").first.wait_for(state="attached", timeout=45000)
                break
            except Exception as e:
                log(f"  Page did not load ({str(e).splitlines()[0][:80]}) - trying again")
                page.wait_for_timeout(3000)
        v.wait_for_page(page)
        v.clear_blocking_modal(page)
        v.click_popups_closed(page)
        page.locator("input[name='plan-tier']").first.wait_for(state="attached", timeout=30000)
        if plan_types_visible(page):
            break
        if version_try == TEST_VERSION_TRIES:
            raise RuntimeError(f"the SIM only page came up in Vodafone's 'Build your own plan' test "
                               f"version {TEST_VERSION_TRIES} times (plan types hidden) - try again later")
        log(f"  The page came up in Vodafone's 'Build your own plan' test version (plan types "
              f"hidden) - opening it again ({version_try}/{TEST_VERSION_TRIES - 1})")
        forget_test_version(page, keep_basket=url != run_state.sim_url)
    if tier_id:
        choose_tier(page, tier_id)
    choose_length(page, length)
    set_sort(page)                      # Data (low to high), every time the page opens
    v.scroll_whole_page(page)
    page.evaluate("window.scrollTo(0, 0)")


POPUP_SLIDE_STATE_JS = """
() => {
  const m = document.querySelector('[data-vm-popup="1"]');
  if (!m) return '';
  const t = m.querySelector('.slick-track, [style*="translate"]');
  const act = [...m.querySelectorAll('.slick-active, [aria-current="true"], [aria-selected="true"]')]
    .map(e => e.dataset.index || (e.innerText || '').slice(0, 20)).join(',');
  return (t ? t.style.transform : '') + '|' + act + '|' + (m.innerText || '').slice(0, 300);
}
"""


def popup_key(panel):
    """The popup's heading (same popup = same heading, whatever plan opened it)."""
    try:
        h = panel.locator("h1, h2, h3, h4").first
        if h.count():
            return " ".join(h.inner_text(timeout=2000).split())[:80]
        return " ".join(panel.inner_text(timeout=2000).split())[:60]
    except Exception:
        return "popup"


def handle_plan_popup(page, prefix=None):
    """A popup after 'Choose this plan' (e.g. the sliding entertainment banner).
    The FIRST time a popup shows up: screenshot every slide (Next button).
    It comes up again for other plans - then no screenshots, just dismiss it."""
    try:
        if not page.evaluate(v.TAG_POPUP_JS, v.POPUP_SEL):
            return False
    except Exception:          # the page is changing (going to the basket)
        return False
    page.wait_for_timeout(1500)
    panel = page.locator("[data-vm-popup='1']").first
    key = popup_key(panel)
    if key not in run_state.seen_popups and prefix:
        run_state.seen_popups.add(key)
        log(f"    popup '{key}': screenshot of every slide (first time only)")
        name = f"{run_state.name}_popup_{v.slugify(key) or 'banner'}"
        nxt = panel.locator("button[aria-label*='next' i], [data-selector*='next-arrow'] button, "
                            "button[aria-label*='go to slide' i]").first
        seen = set()
        for k in range(1, 21):
            try:
                state = page.evaluate(POPUP_SLIDE_STATE_JS)
            except Exception:
                break
            if state in seen:          # did not move - last slide reached
                break
            seen.add(state)
            v.popup_screenshot(page, f"{name}_{k:02d}")
            page.evaluate(v.TAG_POPUP_JS, v.POPUP_SEL)
            panel = page.locator("[data-vm-popup='1']").first
            nxt = panel.locator("button[aria-label*='next' i], [data-selector*='next-arrow'] button").first
            if not (nxt.count() and nxt.is_visible() and nxt.is_enabled()):
                break
            try:
                nxt.click(timeout=3000)
            except Exception:
                break
            page.wait_for_timeout(900)
    # dismiss it: carry on (e.g. 'Continue without entertainment') or close it
    panel = page.locator("[data-vm-popup='1']").first
    go = panel.locator("button:visible, a:visible").filter(
        has_text=re.compile(r"continue|basket|no thanks|not now|skip|maybe later", re.I)).first
    if go.count():
        log(f"    popup: clicking '{' '.join(go.inner_text().split())}'")
        go.click(timeout=10000)
    else:
        log("    popup: closing it")
        v.close_open_popup(page)
    page.wait_for_timeout(1500)
    return True


def empty_basket(page):
    """Empty the basket so the next plan's basket shows only that plan
    ('Empty basket' + forget the visit, see vm_part1.clear_basket)."""
    v.clear_basket(page, "after this plan")


def tier_order(page):
    """[(tier id, title)] of the plan types on the open SIM page:
    SuperMobile first, then the rest in page order."""
    tiers = page.locator("label[id^='plan-tier-']")
    ids = list(dict.fromkeys(tiers.nth(i).get_attribute("id") for i in range(tiers.count())))
    titles = {i: v.tier_title(visible_first(page, f"label[id='{i}']")) for i in ids}
    order = [i for i in ids if "supermobile" in (i + titles[i]).lower()] + \
            [i for i in ids if "supermobile" not in (i + titles[i]).lower()]
    return [(i, titles[i]) for i in order]


def contract_lengths(page):
    """[(value, label)] of the contract lengths on the open SIM page (24 Months, 30 Days ...)."""
    radios = page.locator("input[name='contract-length-group']")
    lengths = [(radios.nth(i).get_attribute("value"),
                radios.nth(i).get_attribute("aria-label") or radios.nth(i).get_attribute("value"))
               for i in range(radios.count())]
    return list(dict.fromkeys(lengths)) or [(None, "")]   # no duplicates (hidden copies)


def card_ids_on_page(page):
    buttons = page.locator(CARD_BUTTON)
    return list(dict.fromkeys(buttons.nth(i).get_attribute("data-testid").split("_")[-1]
                              for i in range(buttons.count())))


def sim_plans(page):
    """'Sort by' = Data (low to high). Plan types: Vodafone SuperMobile first,
    then the other(s). For each plan type, every contract length from the
    FIRST one (24 Months, 30 Days, ...): whole page, then every plan card ->
    'Choose this plan' -> popup -> basket (dropdowns open) -> basket emptied.
    On the very LAST plan's basket: 'Save with Vodafone Together' ->
    'Add ... SIM only plans' -> every plan type x contract length, whole page.
    --together-only: skip the normal plans, do just the Vodafone Together part."""
    run_state.together_done = False
    together_only = False
    run_state.popups_paused = False
    open_sim_page(page)
    order = tier_order(page)
    log(f"Plan types (in this order): {[t for _, t in order]}")
    if not order:
        log("  No plan types found")
        return
    if not together_only:
        for n, (tier_id, title) in enumerate(order):
            tier = v.slugify(title)
            log(f"Plan type: {title}")
            open_sim_page(page, tier_id)
            lengths = contract_lengths(page)
            log(f"  Contract lengths: {[l for _, l in lengths]}")
            for m, (length, length_label) in enumerate(lengths):   # always from the FIRST length again
                # the last plan of the last plan type + last length -> Vodafone Together
                last = n == len(order) - 1 and m == len(lengths) - 1
                try:
                    sim_plan_cards(page, tier_id, tier, length, length_label, together=last)
                except Exception as e:
                    bridge.error(f"{title} {length_label}", e)
    if not run_state.together_done:
        if not together_only:
            log("Vodafone Together was not captured on the last plan - trying again with that plan")
        together_from_scratch(page, *order[-1])


def sim_plan_cards(page, tier_id, tier, length, length_label, together=False):
    """One plan type + one contract length: whole page, then every card's basket.
    together=True: on the LAST card's basket also capture the Vodafone Together pages."""
    lt = v.slugify(length_label) if length_label else ""
    log(f"  Contract length: {length_label or '(only one)'}")
    open_sim_page(page, tier_id, length)
    v.page_shot(page, "_".join(x for x in (run_state.name, tier, lt) if x))
    open_sim_page(page, tier_id, length)          # fresh page for the cards
    card_ids = card_ids_on_page(page)
    log(f"    {len(card_ids)} plan card(s)")
    tier = "_".join(x for x in (tier, lt) if x)   # file names: <tier>_<length>_<nn>_<plan>
    for k, cid in enumerate(card_ids, start=1):
        try:
            prefix = card_to_basket(page, tier_id, length, cid, tier, k, len(card_ids), reopen=k > 1)
            if not prefix:
                continue
            v.scroll_whole_page(page)
            v.open_all_chevrons(page)
            v.page_shot(page, f"{prefix}_basket")
            if together and k == len(card_ids):
                together_plans(page)         # basket still has this plan in it
            empty_basket(page)
        except Exception as e:
            run_state.popups_paused = False
            bridge.error(f"plan card {k}", e)


def card_to_basket(page, tier_id, length, cid, tier, k, total, reopen=True, retry=True):
    """SIM page -> plan card `cid` -> 'Choose this plan' -> popup -> basket page.
    Returns the file-name prefix of the plan, or None if the basket was not reached."""
    if reopen:
        open_sim_page(page, tier_id, length)
    card = visible_first(page, f"[id='plan-card-{cid}'][data-testid='plan-card']")
    try:
        plan = " ".join(card.locator("h2").first.inner_text(timeout=3000).split())
    except Exception:
        plan = cid
    prefix = f"{run_state.name}_{tier}_{k:02d}_{v.slugify(plan)}"
    btn = visible_first(page, f"button[data-testid='plan-card-submit-button_{cid}']")
    log(f"  [{k}/{total}] {plan}: '{' '.join(btn.inner_text().split())}'")
    start = page.url
    run_state.popups_paused = True           # a popup here is wanted (screenshot)
    try:
        btn.scroll_into_view_if_needed(timeout=10000)
        btn.click(timeout=10000)
        for _ in range(40):              # up to ~20 s: basket page or a popup
            page.wait_for_timeout(500)
            if page.url != start:
                break
            try:
                if handle_plan_popup(page, prefix):
                    break
            except Exception:            # navigating to the basket right now
                pass
    finally:
        run_state.popups_paused = False
    if page.url == start:
        try:
            page.wait_for_url(lambda u: u != start, timeout=20000)
        except v.PWTimeout:
            if retry:  # the site sometimes ignores the click: open the page again and press it once more
                log(f"  The basket did not open for {plan} - trying once more")
                return card_to_basket(page, tier_id, length, cid, tier, k, total, reopen=True, retry=False)
            bridge.error(f"{plan} basket", "the basket did not open")
            return None
    try:
        page.wait_for_load_state("domcontentloaded", timeout=60000)
    except Exception:
        pass
    v.wait_for_page(page)
    handle_plan_popup(page, prefix)  # a popup on the basket page too
    v.click_popups_closed(page)
    return prefix


# ---------------------------------------------------------------------------
# Vodafone Together: from the basket (a SIM plan in it), 'Save with Vodafone
# Together' -> 'Add 100GB SIM only plans from £10 a month' -> the SIM only page
# again (?continueShopping=true) with the extra-line prices: every plan type x
# every contract length -> whole page. No plans chosen, no baskets.
# ---------------------------------------------------------------------------

TOGETHER_ITEM = "[data-selector^='multi-cross-sell-banner-item-']"
TOGETHER_TEXT = re.compile(r"sim only", re.I)


def together_plans(page):
    """On the basket page: open the Vodafone Together SIM only offer and take a
    whole-page picture of every plan type x contract length."""
    base = run_state.name
    log("Vodafone Together: 'Add ... SIM only plans' in the basket")
    try:
        item = page.locator(TOGETHER_ITEM).filter(has_text=TOGETHER_TEXT).first
        try:
            item.wait_for(state="visible", timeout=20000)
        except v.PWTimeout:
            log("  No 'Add ... SIM only plans' item in 'Save with Vodafone Together' - skipped")
            return
        try:
            heading = " ".join(item.locator("h2").first.inner_text(timeout=3000).split())
        except Exception:
            heading = "SIM only plans"
        log(f"  Clicking '{heading}'")
        start = page.url
        v.close_popups_quietly(page)
        # the whole item is the link; its chevron as a second try
        for target in (item, item.locator("[data-component-name='InteractiveIcon']").first):
            try:
                if not target.count():
                    continue
                target.scroll_into_view_if_needed(timeout=5000)
                target.click(timeout=5000)
                page.wait_for_url(lambda u: u != start, timeout=20000)
                break
            except Exception:
                continue
        if page.url == start:
            log(f"  The SIM only page did not open (still on {page.url}) - skipped")
            return
        url = page.url
        log(f"  Opened {url}")
        open_sim_page(page, url=url)
        tiers = tier_order(page)
        log(f"  Plan types: {[t for _, t in tiers]}")
        shots = 0
        for tier_id, title in tiers:
            open_sim_page(page, tier_id, url=url)
            lengths = contract_lengths(page)
            log(f"  {title}: contract lengths {[l for _, l in lengths]}")
            for length, label in lengths:
                try:
                    open_sim_page(page, tier_id, length, url=url)
                    v.page_shot(page, "_".join(x for x in (base, "together", v.slugify(title),
                                                           v.slugify(label) if label else "") if x))
                    shots += 1
                except Exception as e:
                    bridge.error(f"Vodafone Together {title} {label}", e)
        log(f"  Vodafone Together: {shots} picture(s)")
        run_state.together_done = shots > 0
    except Exception as e:
        bridge.error("Vodafone Together", e)


def together_from_scratch(page, tier_id, title):
    """Last plan type, last contract length, last plan card -> basket ->
    Vodafone Together (when it wasn't done during the normal run, or --together-only)."""
    try:
        open_sim_page(page, tier_id)
        length, label = contract_lengths(page)[-1]
        open_sim_page(page, tier_id, length)
        ids = card_ids_on_page(page)
        if not ids:
            log("  No plan cards - Vodafone Together skipped")
            return
        tier = "_".join(x for x in (v.slugify(title), v.slugify(label) if label else "") if x)
        if card_to_basket(page, tier_id, length, ids[-1], tier, len(ids), len(ids), reopen=False):
            together_plans(page)
            empty_basket(page)
    except Exception as e:
        run_state.popups_paused = False
        bridge.error("Vodafone Together", e)


def basket_screenshot(page, name):
    """On the basket page: popup dismissed, every dropdown opened, full-page
    screenshot, then the basket emptied for the next plan."""
    try:
        page.wait_for_load_state("domcontentloaded", timeout=60000)
    except Exception:
        pass
    v.wait_for_page(page)
    handle_plan_popup(page)
    v.click_popups_closed(page)
    v.scroll_whole_page(page)
    v.open_all_chevrons(page)
    v.page_shot(page, name)
    empty_basket(page)


def open_basics_page(page):
    for attempt in range(3):
        try:
            page.goto(run_state.basics_url, wait_until="commit", timeout=60000)
            page.locator(BASICS_BUTTON).first.wait_for(state="attached", timeout=45000)
            break
        except Exception as e:
            log(f"  Page did not load ({str(e).splitlines()[0][:80]}) - trying again")
            page.wait_for_timeout(3000)
    v.wait_for_page(page)
    v.clear_blocking_modal(page)
    v.click_popups_closed(page)


def basics_plans(page):
    """Vodafone Basics: each plan's 'Choose ... plan' -> basket (dropdowns
    opened) -> full-page screenshot -> basket emptied -> next plan."""
    open_basics_page(page)
    buttons = page.locator(BASICS_BUTTON)
    labels = []
    for i in range(buttons.count()):
        label = buttons.nth(i).get_attribute("aria-label") or buttons.nth(i).inner_text()
        if label not in labels:
            labels.append(label)
    log(f"  {len(labels)} plan(s): {labels}")
    for k, label in enumerate(labels, start=1):
        try:
            if k > 1:
                open_basics_page(page)
            btn = page.locator(f"[aria-label='{label}']").first
            plan = re.sub(r"(?i)^choose\s+|\s+plan$", "", label).strip()
            log(f"  [{k}/{len(labels)}] {label}")
            start = page.url
            run_state.popups_paused = True
            btn.scroll_into_view_if_needed(timeout=10000)
            btn.click(timeout=10000)
            for _ in range(40):              # up to ~20 s: basket page or a popup
                page.wait_for_timeout(500)
                if page.url != start:
                    break
                try:
                    if handle_plan_popup(page, f"{run_state.name}"):
                        break
                except Exception:
                    pass
            run_state.popups_paused = False
            if page.url == start:
                try:
                    page.wait_for_url(lambda u: u != start, timeout=20000)
                except v.PWTimeout:
                    bridge.error(f"{plan} basket", "the basket did not open")
                    continue
            basket_screenshot(page, f"{run_state.name}_{k:02d}_{v.slugify(plan)}_basket")
        except Exception as e:
            run_state.popups_paused = False
            bridge.error(f"{label}", e)


def each_length_option(page, group):
    """Click every radio in the group (e.g. 24 Months, 30 Days) one by one and
    take a full-page screenshot of the page for each."""
    radios = page.locator(f"input[type='radio'][name='{group}']")
    options = []
    for i in range(radios.count()):
        r = radios.nth(i)
        rid, value = r.get_attribute("id"), r.get_attribute("value")
        label = value
        if rid:
            lab = page.locator(f"label[for='{rid}']").first
            if lab.count():
                label = " ".join(lab.inner_text().split()) or value
        options.append((value, label, rid))
    log(f"  Options: {[o[1] for o in options]}")
    for value, label, rid in options:
        log(f"  Choosing '{label}'...")
        try:
            lab = page.locator(f"label[for='{rid}']").first if rid else None
            radio = page.locator(f"input[type='radio'][name='{group}'][value='{value}']").first
            if lab is not None and lab.count():
                lab.scroll_into_view_if_needed(timeout=10000)
                lab.click(timeout=10000)
            else:
                radio.check(force=True, timeout=10000)
            v.wait_for_page(page)
            if not radio.is_checked():
                log(f"    '{label}' does not look selected")
            v.click_popups_closed(page)
            v.scroll_whole_page(page)
            v.page_shot(page, f"{run_state.name}_{v.slugify(label)}")
        except Exception as e:
            bridge.error(f"option {label}", e)


PDF_LINKS_JS = """
() => {
  // every PDF link inside the dropdowns (also the closed ones - the links are in
  // the page even when hidden), with the dropdown's title
  const out = [];
  document.querySelectorAll('[data-component-name="CollapsibleContainer"] a[href]').forEach(a => {
    const href = a.href;
    if (!/\\.pdf(\\?|#|$)/i.test(href) && !/\\(PDF\\)/i.test(a.textContent)) return;
    const box = a.closest('[data-component-name="CollapsibleContainer"]');
    const h = box && box.querySelector('button h1, button h2, button h3, button h4');
    // no heading inside the button: the button's own first line ('Vodafone Together')
    const b = !h && box && box.querySelector(':scope > button, :scope > summary, button');
    out.push({href, text: (a.textContent || '').trim().replace(/\\s+/g, ' '),
              section: h ? h.textContent.trim() : (b ? b.innerText.trim().split('\\n')[0].trim() : '')});
  });
  return out;
}
"""

MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"


def start_year(text):
    """Year the PDF starts from: 'From 1 September 2026' / '26 March 2026 to 2 Sept...' -> 2026.
    The FIRST year written in the link text; None if it has no year."""
    m = re.search(r"\b(19|20)\d{2}\b", text)
    return int(m.group(0)) if m else None


def render_pdf(data, name, url=None):
    """Every page of the PDF as a picture, each stamped with the PDF's web address."""
    run_state.stamp_url = url
    try:
        return _render_pdf(data, name)
    finally:
        run_state.stamp_url = None


def _render_pdf(data, name):
    """Every page of the PDF -> one PNG each. Uses pypdfium2 (pip install pypdfium2),
    or PyMuPDF (pip install pymupdf) if that is installed instead."""
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
        count = len(pdf)
        for i in range(count):
            img = pdf[i].render(scale=2).to_pil()
            path = v.build_screenshot_path(f"{name}_page_{i + 1:02d}")
            img.save(path)
            v.stamp_url(path)
            log(f"      Saved: {path.name}")
        return count
    except ImportError:
        pass
    try:
        import fitz
        doc = fitz.open(stream=data, filetype="pdf")
        for i, pg in enumerate(doc):
            path = v.build_screenshot_path(f"{name}_page_{i + 1:02d}")
            pg.get_pixmap(matrix=fitz.Matrix(2, 2)).save(str(path))
            v.stamp_url(path)
            log(f"      Saved: {path.name}")
        return len(doc)
    except ImportError:
        log("      Can't turn PDFs into pictures: run  pip install pypdfium2  and try again")
        return 0


def screenshot_pdfs(page, year=None):
    """Open every PDF linked in the dropdowns that is from this year (newest ones),
    skip duplicates, and save every page of each as a picture."""
    import datetime
    year = year or datetime.date.today().year
    years = {year, year + 1}            # this year and next (e.g. 2026 and 2027)
    links = page.evaluate(PDF_LINKS_JS)
    seen, picked, no_date = set(), [], []
    for link in links:
        key = link["href"].split("#")[0].split("?")[0]
        if key in seen:
            continue                       # same PDF linked twice
        seen.add(key)
        y = start_year(link["text"])
        if y is None:   # no date in the link text: try the file name (…-september-2026.pdf)
            y = start_year(re.sub(r"[-_]", " ", key.rsplit("/", 1)[-1]))
            if y is None:
                no_date.append(link)
        if y in years:
            picked.append(link)
    sections = sorted({l["section"] for l in links if l["section"]})
    log(f"PDFs: {len(seen)} different PDF link(s) in {len(sections)} dropdown(s), {len(picked)} from {' / '.join(map(str, sorted(years)))}")
    if no_date:
        log(f"  ({len(no_date)} PDF link(s) have no date in their text or file name - skipped, e.g. "
              f"'{no_date[0]['text']}' in '{no_date[0]['section']}')")
    for k, link in enumerate(picked, start=1):
        log(f"  [{k}/{len(picked)}] {link['section']} - {link['text']}")
        try:
            resp = page.request.get(link["href"], timeout=90000)
            data = resp.body()
            if not data.startswith(b"%PDF"):
                log(f"      Not a PDF (status {resp.status}) - skipped")
                continue
            text = re.sub(r"\(pdf\)", "", link["text"], flags=re.I)
            name = f"{run_state.name}_pdf_{v.slugify(link['section'])}_{v.slugify(text)}"
            pages = render_pdf(data, name, link["href"])
            log(f"      {pages} page(s)")
        except Exception as e:
            bridge.error(f"PDF {link['text']}", e)


def latest_section_pdf(page, section):
    """The newest PDF in one T&C dropdown (e.g. 'Vodafone Together'): the one
    that says 'From ...' (the site lists the newest first), else the first one."""
    links = [l for l in page.evaluate(PDF_LINKS_JS) if l["section"].lower() == section.lower()]
    if not links:
        return None
    return next((l for l in links if re.match(r"(?i)\s*from\b", l["text"])), links[0])


def download_pdf(page, url):
    """The PDF's bytes: through the browser's request client, or - if that fails
    (e.g. 'self-signed certificate in certificate chain' on an office network) -
    with Python's own downloader, which uses the Windows certificates."""
    try:
        return page.request.get(url, timeout=90000).body()
    except Exception as e:
        log(f"      (browser download failed: {str(e).splitlines()[0][:80]} - trying again directly)")
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return r.read()


def screenshot_latest_pdfs(page, sections, prefix=None):
    """For each dropdown name: only its LATEST PDF -> every page as a picture."""
    prefix = prefix or run_state.name
    for section in sections:
        link = latest_section_pdf(page, section)
        if not link:
            log(f"  No PDF in the '{section}' dropdown - skipped")
            continue
        log(f"  Latest '{section}' PDF: {link['text']}")
        try:
            data = download_pdf(page, link["href"])
            if not data.startswith(b"%PDF"):
                log("      Not a PDF - skipped")
                continue
            text = re.sub(r"\(pdf\)", "", link["text"], flags=re.I)
            name = f"{prefix}_pdf_{v.slugify(section)}_{v.slugify(text)}"
            log(f"      {render_pdf(data, name, link['href'])} page(s)")
        except Exception as e:
            bridge.error(f"PDF {link['text']}", e)


# ---------------------------------------------------------------------------
# Entertainment page -> its T&C page ('Vodafone Entertainment terms and
# conditions' = Pay monthly T&Cs, Entertainment dropdown): whole page with
# that dropdown open, then the latest Entertainment PDF
# ---------------------------------------------------------------------------

ENTERTAINMENT_TERMS_URL = "https://www.vodafone.co.uk/terms-and-conditions/mobile/pay-monthly#entertainment"

OPEN_SECTION_JS = """
(name) => {
  // tag the dropdown whose button says exactly `name`
  document.querySelectorAll('[data-vm-section]').forEach(e => e.removeAttribute('data-vm-section'));
  const box = [...document.querySelectorAll('[data-component-name="CollapsibleContainer"]')].find(c => {
    const b = c.querySelector(':scope > button, :scope > summary, button');
    return b && b.innerText.trim().split('\\n')[0].trim().toLowerCase() === name.toLowerCase();
  });
  if (!box) return false;
  box.setAttribute('data-vm-section', '1');
  return true;
}
"""


def entertainment_terms(page):
    base = run_state.name
    try:
        url = page.evaluate("""() => { const a = [...document.querySelectorAll("a[href*='terms-and-conditions']")]
            .find(a => /entertainment terms/i.test(a.textContent)); return a ? a.href : null; }""")
    except Exception:
        url = None
    url = url or ENTERTAINMENT_TERMS_URL
    log(f"Entertainment T&Cs: {url}")
    try:
        goto_retry(page, url)
        v.wait_for_page(page)
        v.clear_blocking_modal(page)
        v.close_popups(page)
        v.scroll_whole_page(page)
        v.close_popups(page)
        if page.evaluate(OPEN_SECTION_JS, "Entertainment"):
            box = page.locator("[data-vm-section='1']").first
            if v.collapsible_is_closed(box):
                btn = box.locator(":scope > summary, button").first
                btn.scroll_into_view_if_needed(timeout=5000)
                btn.click(timeout=5000)
                page.wait_for_timeout(1500)
            log(f"  'Entertainment' dropdown {'still closed?' if v.collapsible_is_closed(box) else 'open'}")
        else:
            log("  No 'Entertainment' dropdown found - whole page as it is")
        v.page_shot(page, f"{base}_terms_entertainment")
        screenshot_latest_pdfs(page, ["Entertainment"], prefix=f"{base}_terms")
    except Exception as e:
        bridge.error("entertainment terms", e)


def find_frame_with(page, selector, timeout_s=60):
    """The page OR the embedded frame (iframe) that has `selector` - this page's
    content may sit inside an iframe and load slowly. Waits up to timeout_s."""
    for _ in range(timeout_s):
        for fr in [page.main_frame] + [f for f in page.frames if f != page.main_frame]:
            try:
                if fr.locator(selector).count():
                    return fr
            except Exception:
                pass
        page.wait_for_timeout(1000)
    return None


UNCLIP_SCROLLERS_JS = """
() => {
  // the page scrolls INSIDE a box (html/body or a wrapper with its own
  // scrollbar) instead of the window: a full-page picture then shows only one
  // screen of it and white below. Let those boxes grow to their full height.
  const fix = (e, css) => { for (const [k, v] of Object.entries(css)) e.style.setProperty(k, v, 'important'); };
  let n = 0;
  for (const e of [document.documentElement, document.body, ...document.body.querySelectorAll('*')]) {
    const cs = getComputedStyle(e);
    const scrolls = ['auto', 'scroll', 'overlay'].includes(cs.overflowY) || ((e === document.body || e === document.documentElement) && cs.overflowY === 'hidden');
    if (!scrolls) continue;
    if (e.scrollHeight <= e.clientHeight + 50) continue;
    if (e.clientHeight < innerHeight * 0.5) continue;            // small boxes (lists, menus) - leave
    fix(e, {'overflow-y': 'visible', 'height': 'auto', 'max-height': 'none'});
    n++;
  }
  fix(document.documentElement, {'height': 'auto', 'overflow-y': 'visible'});
  fix(document.body, {'height': 'auto', 'overflow-y': 'visible'});
  return n;
}
"""


def unclip_scrollers(scope):
    try:
        n = scope.evaluate(UNCLIP_SCROLLERS_JS)
        if n:
            log(f"  Page scrolls inside {n} box(es) - let them grow to full height")
        return n
    except Exception as e:
        log(f"  Could not unclip: {str(e).splitlines()[0]}")
        return 0


def grow_iframe(page, frame):
    """If the content is in an iframe with its own scrollbar, make the iframe as
    tall as its content so the full-page picture shows all of it."""
    try:
        el = frame.frame_element()
        h = frame.evaluate("() => Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
        el.evaluate("(e, h) => { e.style.height = h + 'px'; e.setAttribute('scrolling', 'no'); }", h)
        page.wait_for_timeout(800)
        log(f"  Content is in an embedded frame - made it {h}px tall")
    except Exception as e:
        log(f"  Could not resize the frame: {str(e).splitlines()[0]}")


def open_bootstrap_dropdowns(page):
    """Old-style (Bootstrap) dropdowns: <div data-toggle="collapse" aria-expanded="false">.
    Click each closed one; if it still isn't open, force its panel open."""
    heads = page.locator("[data-toggle='collapse']")
    for i in range(heads.count()):
        head = heads.nth(i)
        target = head.get_attribute("href") or head.get_attribute("data-target") or ""
        title = " ".join(head.inner_text().split())[:70]
        panel_open = lambda: page.evaluate(
            "t => { const p = t && document.querySelector(t); return !!p && p.classList.contains('in') "
            "&& p.getBoundingClientRect().height > 0; }", target)
        if panel_open():
            continue
        log(f"  Opening '{title}'")
        try:
            head.scroll_into_view_if_needed(timeout=10000)
            head.click(timeout=10000)
            page.wait_for_timeout(1200)            # slide-down animation
        except Exception as e:
            log(f"    click failed: {str(e).splitlines()[0]}")
        if not panel_open():
            page.evaluate("""t => { const p = t && document.querySelector(t); if (!p) return;
                p.classList.add('in'); p.style.height = 'auto'; p.setAttribute('aria-expanded', 'true'); }""",
                          target)
            log("    forced open")


# ---------------------------------------------------------------------------
# Page with tabs (All for you): whole page per tab + later card-slider groups
# ---------------------------------------------------------------------------

MAIN_TABS_JS = """
(match) => {
  // the first visible tab list with 2+ tabs (and, if given, a tab whose text matches); tag it
  document.querySelectorAll('[data-vm-maintabs]').forEach(e => e.removeAttribute('data-vm-maintabs'));
  const re = match ? new RegExp(match, 'i') : null;
  for (const list of document.querySelectorAll('[role="tablist"]')) {
    const tabs = list.querySelectorAll('[role="tab"]');
    const r = list.getBoundingClientRect();
    if (tabs.length < 2 || r.width <= 0 || r.height <= 0) continue;
    if (re && ![...tabs].some(t => re.test(t.innerText))) continue;
    list.setAttribute('data-vm-maintabs', '1');
    return tabs.length;
  }
  return 0;
}
"""


def tabs_full_pages(page, tab_match=None, popup_buttons=None, banners=False):
    """For each tab (default one first): whole page, later card-slider groups,
    and - if popup_buttons is given - click each of those buttons inside the
    tab's own panel one by one and screenshot the popup it opens."""
    base = run_state.name
    v.close_popups(page)
    v.scroll_whole_page(page)
    v.close_popups(page)
    count = page.evaluate(MAIN_TABS_JS, tab_match)
    if not count:
        log("  No tabs found - taking the page as it is")
        v.capture_page(page, {"later_groups_only": True})
        return
    tabs = page.locator("[data-vm-maintabs='1'] [role='tab']")
    labels = [v.tab_label(tabs.nth(i)) or f"tab_{i + 1}" for i in range(count)]
    selected = [tabs.nth(i).get_attribute("aria-selected") == "true" for i in range(count)]
    order = [i for i in range(count) if selected[i]] + [i for i in range(count) if not selected[i]]
    log(f"  Tabs: {labels} (default: {labels[order[0]]})")
    seen_sliders = set()   # fingerprints of the sliders already captured on this page
    try:
        for i in order:
            label = labels[i]
            run_state.name = f"{base}_{v.slugify(label)}"
            try:
                if not selected[i]:
                    v.close_popups_quietly(page)
                    tabs.nth(i).scroll_into_view_if_needed(timeout=5000)
                    tabs.nth(i).click(timeout=5000)
                    page.wait_for_timeout(2000)
                    v.scroll_whole_page(page)     # this tab's images / cards load
                    v.close_popups(page)
                v.expand_all_faqs(page)
                v.close_popups(page)
                log(f"  Tab '{label}': whole page")
                v.page_shot(page, run_state.name)
                if banners and i == order[0]:
                    v.screenshot_banners(page)
                    screenshot_loose_banners(page)
                panel_id = tabs.nth(i).get_attribute("aria-controls")
                panel = f"[id='{panel_id}']" if panel_id else "[role='tabpanel'][aria-hidden='false']"
                # every slider on the page, but one whose cards are exactly the
                # same as on an earlier tab is skipped (if any card differs, it's taken)
                v.later_card_groups(page, seen=seen_sliders)
                if popup_buttons:
                    scope = panel + " "
                    v.screenshot_offer_popups(page, scope + popup_buttons, prefix="destinations")
            except Exception as e:
                bridge.error(f"tab {label}", e)
    finally:
        run_state.name = base


TAG_TAB_BLOCK_JS = """
() => {
  // the whole tabbed block around the tagged tab list (heading + tabs + open panel)
  document.querySelectorAll('[data-vm-tabblock]').forEach(e => e.removeAttribute('data-vm-tabblock'));
  const list = document.querySelector('[data-vm-maintabs="1"]');
  if (!list) return false;
  let block = list.closest('[data-component-name="Tabs"]') || list.parentElement;
  // take in the heading above it ('Terms and conditions') if it sits just outside
  const up = block.parentElement;
  if (up && up.querySelector(':scope > h2, :scope > h3')) block = up;
  block.setAttribute('data-vm-tabblock', '1');
  return true;
}
"""


def tab_sections(page, tab_match):
    """A tabbed section (e.g. Terms and conditions: Apple / Samsung / Google / HONOR):
    for each tab (default first), open every dropdown in it and take ONE picture
    of the whole section with all of them open."""
    count = page.evaluate(MAIN_TABS_JS, tab_match)
    if not count:
        log(f"  Tabbed section '{tab_match}' not found")
        return
    tabs = page.locator("[data-vm-maintabs='1'] [role='tab']")
    labels = [v.tab_label(tabs.nth(i)) or f"tab_{i + 1}" for i in range(count)]
    selected = [tabs.nth(i).get_attribute("aria-selected") == "true" for i in range(count)]
    order = [i for i in range(count) if selected[i]] + [i for i in range(count) if not selected[i]]
    log(f"  Tabbed section: {labels} (default: {labels[order[0]]})")
    for i in order:
        label = labels[i]
        try:
            v.close_popups_quietly(page)
            tabs.nth(i).scroll_into_view_if_needed(timeout=5000)
            if tabs.nth(i).get_attribute("aria-selected") != "true":
                tabs.nth(i).click(timeout=5000)
                page.wait_for_timeout(1500)
            v.expand_all_faqs(page)                 # every dropdown in the open tab
            page.wait_for_timeout(800)
            page.evaluate(MAIN_TABS_JS, tab_match)  # tag again (the page may have re-drawn)
            if not page.evaluate(TAG_TAB_BLOCK_JS):
                log(f"  Could not find the section for '{label}'")
                continue
            log(f"  Tab '{label}': all dropdowns open")
            v.element_screenshot(page, page.locator("[data-vm-tabblock='1']").first,
                                 f"{run_state.name}_terms_{v.slugify(label)}")
        except Exception as e:
            bridge.error(f"tab {label}", e)


# ---------------------------------------------------------------------------
# Device list with categories + brand logos (mobile broadband tablets):
# whole page, then each brand logo; then the next category and the same
# ---------------------------------------------------------------------------

BRAND_SEL = "[data-selector^='brand-filter__']"


def device_list_shot(page, name):
    v.close_popups(page)
    v.scroll_whole_page(page)
    try:
        v.load_all_products(page)
    except Exception:
        pass
    v.close_popups(page)
    v.page_shot(page, name)


def open_device_list(page, url, tab_match, tab_index):
    """Open the list page and (if needed) switch to category number tab_index.
    Returns the tab labels and which one is selected by default."""
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    v.wait_for_page(page)
    v.clear_blocking_modal(page)
    v.close_popups(page)
    count = page.evaluate(MAIN_TABS_JS, tab_match)
    tabs = page.locator("[data-vm-maintabs='1'] [role='tab']")
    labels = [v.tab_label(tabs.nth(i)) or f"tab_{i + 1}" for i in range(count)]
    selected = [tabs.nth(i).get_attribute("aria-selected") == "true" for i in range(count)]
    if tab_index is not None and count and not selected[tab_index]:
        tabs.nth(tab_index).scroll_into_view_if_needed(timeout=5000)
        tabs.nth(tab_index).click(timeout=5000)
        v.wait_for_page(page)
        v.close_popups(page)
    return labels, selected


def device_list_brands(page, url, tab_match):
    base = run_state.name
    labels, selected = open_device_list(page, url, tab_match, None)
    log(f"  Categories: {labels or '(none found)'}")
    log("  Whole page (default category)")
    device_list_shot(page, base)
    order = [i for i in range(len(labels)) if selected[i]] + [i for i in range(len(labels)) if not selected[i]]
    for i in (order or [None]):
        label = labels[i] if i is not None else ""
        prefix = f"{base}_{v.slugify(label)}" if label else base
        try:
            if i is not None and not selected[i]:
                open_device_list(page, url, tab_match, i)
                log(f"  Category '{label}': whole page")
                device_list_shot(page, prefix)
            brands = [b for b in page.locator(BRAND_SEL).evaluate_all(
                "els => els.filter(e => e.getBoundingClientRect().width > 0)"
                ".map(e => e.getAttribute('data-selector'))")]
            brands = list(dict.fromkeys(brands))
            log(f"  Category '{label or 'default'}': brands {[b.split('__')[-1] for b in brands]}")
            for sel in brands:
                brand = sel.split("__")[-1]
                try:
                    open_device_list(page, url, tab_match, i)
                    logo = page.locator(f"[data-selector='{sel}']").first
                    logo.scroll_into_view_if_needed(timeout=5000)
                    logo.click(timeout=5000)
                    v.wait_for_page(page)
                    log(f"    Brand '{brand}': whole page ({page.url})")
                    device_list_shot(page, f"{prefix}_{v.slugify(brand)}")
                except Exception as e:
                    bridge.error(f"brand {brand}", e)
        except Exception as e:
            bridge.error(f"category {label}", e)


# ---------------------------------------------------------------------------
# Decision flow ('Which type of plan do you have?' -> 'When did your plan
# start?' -> ...): every combination of answers, one whole-page picture each
# ---------------------------------------------------------------------------

FLOW_SEL = ".diagnostic-flow"


def _flow_blocks(page, f):
    # only real questions: blocks that have answer buttons
    return page.locator(FLOW_SEL).nth(f).locator(".decision-block:has(.decision-button)")


def _click_answer(page, f, depth, name):
    block = _flow_blocks(page, f).nth(depth)
    btn = block.locator(f".decision-button[data-name={json.dumps(name)}]").first
    btn.scroll_into_view_if_needed(timeout=5000)
    btn.click(timeout=5000)
    page.wait_for_timeout(1500)


def _walk_flow(page, f, depth, path, done, limit=80):
    blocks = _flow_blocks(page, f)
    if blocks.count() <= depth:
        return
    block = blocks.nth(depth)
    try:
        question = " ".join(block.locator(".title").first.inner_text(timeout=2000).split())
    except Exception:
        question = f"question {depth + 1}"
    names = block.locator(".decision-button").evaluate_all("els => els.map(e => e.getAttribute('data-name') || e.innerText.trim())")
    log(f"  {'  ' * depth}{question} {names}")
    for name in names:
        if len(done) >= limit:
            return
        try:
            # re-pick every earlier answer so the flow is on the right path
            for d, earlier in enumerate(path):
                if _flow_blocks(page, f).nth(d).locator(
                        f".decision-button[data-name={json.dumps(earlier)}][aria-checked='true']").count() == 0:
                    _click_answer(page, f, d, earlier)
            _click_answer(page, f, depth, name)
        except Exception as e:
            log(f"  {'  ' * depth}Could not choose '{name}': {str(e).splitlines()[0]}")
            continue
        new_path = path + [name]
        if _flow_blocks(page, f).count() > depth + 1:
            _walk_flow(page, f, depth + 1, new_path, done, limit)    # another question follows
        else:
            shot = "_".join([run_state.name] + [v.slugify(p)[:40] for p in new_path])
            log(f"  {'  ' * depth}-> {' / '.join(new_path)}: whole page")
            try:
                v.page_shot(page, shot)
                done.append(shot)
            except Exception as e:
                bridge.error("answer " + " / ".join(new_path), e)


def decision_flow(page):
    flows = page.locator(FLOW_SEL)
    total = flows.count()
    log(f"Decision flows found: {total}")
    for f in range(total):
        if _flow_blocks(page, f).count() == 0:
            continue
        flows.nth(f).scroll_into_view_if_needed(timeout=5000)
        done = []
        try:
            _walk_flow(page, f, 0, [], done)
        except Exception as e:
            log(f"  Flow {f + 1} stopped: {str(e).splitlines()[0]}")
        log(f"  {len(done)} picture(s) for flow {f + 1}")


# ---------------------------------------------------------------------------
# Offers T&Cs: whole page, open this year's dropdown, then every unique link
# in it -> that page as one full-page picture (long pages are joined with PIL)
# ---------------------------------------------------------------------------

YEAR_LINKS_JS = """
(year) => {
  document.querySelectorAll('[data-vm-yearbox]').forEach(e => e.removeAttribute('data-vm-yearbox'));
  const box = [...document.querySelectorAll('[data-component-name="CollapsibleContainer"]')].find(c => {
    const h = c.querySelector('button h1, button h2, button h3, button h4');
    if (h) return h.textContent.trim() === year;
    // no heading inside the button: the button's own first line ('2026')
    const b = c.querySelector(':scope > button, :scope > summary, button');
    return !!b && b.innerText.trim().split('\\n')[0].trim() === year;
  });
  if (!box) return null;
  box.setAttribute('data-vm-yearbox', '1');
  const out = [], seen = new Set();
  box.querySelectorAll('a[href]').forEach(a => {
    const href = a.href.trim().split('#')[0];
    if (!href || seen.has(href)) return;
    seen.add(href);
    // the bold group name above the list (Google, Samsung, ...)
    let group = '', ul = a.closest('ul');
    for (let p = ul && ul.previousElementSibling; p; p = p.previousElementSibling) {
      const t = p.textContent.trim();
      if (t) { group = t; break; }
    }
    out.push({href, text: a.textContent.trim().replace(/\\s+/g, ' '), group});
  });
  return out;
}
"""


def year_links(page, url, years=None):
    """Whole page, then for this year and next (2026, 2027): open that year's
    dropdown and capture every unique link in it."""
    import datetime
    this = datetime.date.today().year
    years = years or [this, this + 1]
    base = run_state.name
    v.close_popups(page)
    v.scroll_whole_page(page)
    v.close_popups(page)
    log("  Whole page")
    v.page_shot(page, base)
    done = set()
    for year in years:
        if page.url.split("#")[0].rstrip("/") != url.rstrip("/"):
            goto_retry(page, url)
            v.wait_for_page(page)
            v.close_popups(page)
        _year_links(page, base, str(year), done)


def goto_retry(page, url, tries=3):
    """page.goto that tries again if the page was still busy navigating."""
    for i in range(tries):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            return
        except Exception as e:
            if i == tries - 1:
                raise
            log(f"      (opening again: {str(e).splitlines()[0][:80]})")
            page.wait_for_timeout(2000)


def _year_links(page, base, year, done):
    links = page.evaluate(YEAR_LINKS_JS, year)
    if links is not None:
        links = [l for l in links if l["href"] not in done]   # unique across the years too
    if links is None:
        log(f"  No '{year}' dropdown found")
        return
    box = page.locator("[data-vm-yearbox='1']").first
    try:   # open the year's dropdown and take a picture of it
        # the dropdown is <details><summary> now (it used to be a <button>)
        btn = box.locator(":scope > summary, :scope > button, button").first
        btn.scroll_into_view_if_needed(timeout=5000)
        if v.collapsible_is_closed(box):
            btn.click(timeout=5000)
            page.wait_for_timeout(1200)
        v.element_screenshot(page, box, f"{base}_{year}_dropdown")
    except Exception as e:
        log(f"  Could not open the {year} dropdown: {str(e).splitlines()[0]}")

    log(f"  {year}: {len(links)} unique link(s)")
    for k, link in enumerate(links, start=1):
        name = f"{base}_{year}_{k:02d}_{v.slugify(link['group'])[:20]}_{v.slugify(link['text'])[:70]}".replace("__", "_")
        log(f"  [{k}/{len(links)}] {link['group']} - {link['text']}")
        try:
            if re.search(r"\.pdf(\?|#|$)", link["href"], re.I) or "(PDF)" in link["text"].upper():
                # a PDF, not a page: every page of it as a picture
                data = download_pdf(page, link["href"])
                if data.startswith(b"%PDF"):
                    log(f"      PDF: {render_pdf(data, name, link['href'])} page(s)")
                    done.add(link["href"])
                else:
                    log("      Not a PDF - skipped")
                continue
            goto_retry(page, link["href"])
            v.wait_for_page(page)
            v.clear_blocking_modal(page)
            v.close_popups(page)
            v.scroll_whole_page(page)
            v.expand_all_faqs(page)      # any dropdowns on the offer page
            v.close_popups(page)
            v.page_shot(page, name)      # long pages: pieces joined with PIL
            done.add(link["href"])
        except Exception as e:
            bridge.error(f"{year} link {link['text']}", e)


# ---------------------------------------------------------------------------
# What the app runs
# ---------------------------------------------------------------------------

def capture(page, url, options):
    """Open the page and capture it the way its options say (see PAGES)."""
    v.clear_basket(page, "before this page")
    log(f"Opening {url}")
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    v.wait_for_page(page)
    v.clear_blocking_modal(page)
    if options.get("sim_plans"):
        sim_plans(page)
    elif options.get("year_links"):
        year_links(page, url)
    elif options.get("device_list_brands"):
        device_list_brands(page, url, options["device_list_brands"])
    elif options.get("tabs_full_page"):
        tabs_full_pages(page, options.get("tab_match"), options.get("tab_popup_buttons"),
                        options.get("tab_banners", False))
    elif options.get("basics_plans"):
        basics_plans(page)
    elif options.get("open_collapse"):
        framed_page(page)
    elif options.get("length_options"):
        v.click_popups_closed(page)
        page.locator(f"input[name='{options['length_options']}']").first.wait_for(
            state="attached", timeout=45000)
        each_length_option(page, options["length_options"])
    else:
        # full page (popups closed, FAQs opened), banners one at a time, card carousels, tabs
        v.capture_page(page, options)
        if not (options.get("no_banners") or options.get("no_loose_banners")):
            screenshot_loose_banners(page)
        if options.get("pdfs_this_year"):
            screenshot_pdfs(page)
        if options.get("pdfs_latest"):
            screenshot_latest_pdfs(page, options["pdfs_latest"])
        if options.get("entertainment_terms"):
            entertainment_terms(page)
        if options.get("tab_sections"):
            tab_sections(page, options["tab_sections"])
        if options.get("decision_flow"):
            decision_flow(page)


def framed_page(page):
    """The free SIM campaign page: its content sits in a frame, with old-style dropdowns."""
    # DON'T use the popup remover here: it can take the whole page away -> blank picture
    v.clear_blocking_modal(page)
    log("  Waiting for the page content (up to 60 s)...")
    frame = find_frame_with(page, "[data-toggle='collapse']")
    if frame is None:
        v.clear_blocking_modal(page)        # cookie banner came back?
        frame = find_frame_with(page, "[data-toggle='collapse']", 30)
    if frame is None:
        log("  Warning: the page content did not show up")
        frame = page.main_frame
    if frame != page.main_frame and frame.url.startswith("http"):
        # a frame only gets drawn one screen deep in the picture, so open that page on its own
        log(f"  Content is in an embedded frame: opening it directly ({frame.url})")
        page.goto(frame.url, wait_until="domcontentloaded", timeout=60000)
        v.wait_for_page(page)
        v.clear_blocking_modal(page)
        frame = find_frame_with(page, "[data-toggle='collapse']", 30) or page.main_frame
    open_bootstrap_dropdowns(frame)
    page.wait_for_timeout(1500)
    unclip_scrollers(frame)
    if frame != page.main_frame:
        unclip_scrollers(page.main_frame)
        grow_iframe(page, frame)
    v.scroll_whole_page(page)            # load pictures further down
    page.wait_for_timeout(1500)
    unclip_scrollers(page.main_frame)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(800)
    path = v.build_screenshot_path(run_state.name)
    v.full_page_screenshot(page, path, max_single=1)  # screen by screen: every part is drawn first
    v.stamp_url(path)
    log(f"  Saved: {path.name}")
