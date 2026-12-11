"""Tesco Mobile "SIM only contracts" page: a fixed flow for URL rows with the page type "SIM only".

1. page          sorted by lowest price: full-page screenshot, then one screenshot per FAQ.
Then, for every contract length offered in the filter (12, 24, ...):
2. <n>m-list     full-page screenshot of the plans of that length.
3. <n>m-<plan>   basket journey for every Clubcard Price plan (if there is none: the cheapest plan),
                 and for the Unlimited plan.
4. <n>m-family   four Unlimited plans in one basket: family perk pop-up, then the basket.

The names on the left are step ids: each step can be retried on its own, and a failed one ends its
error label with "[step id]". "<n>m" stands for all steps of that contract length.
"""
import re

from ..base import RunCancelled, SiteUnavailable, slugify

CART_URL = "https://www.tescomobile.com/checkout/cart/"


class SimOnlyFlow:
    """Mixed into TescoProvider, which supplies the pop-up and basket helpers."""

    SIM_CARD_SELECTOR = ".product-item.simo"
    SIM_SORT_SELECTOR = "select.ais-SortBy-select"
    SIM_TENURE_SELECTOR = ".is-widget-container-tm_tariff_tenure label.ais-RefinementList-label"
    PERKS_SELECTOR = "aside.percs-modal._show"
    FAMILY_PLANS = 4
    SIM_ATTEMPTS = 3

    _SIM_CARDS_JS = """(sel) => [...document.querySelectorAll(sel)]
        .filter(c => c.getBoundingClientRect().height > 0).map(c => {
            const t = (s) => { const e = c.querySelector(s); return e ? e.innerText.replace(/\\s+/g, ' ').trim() : ''; };
            const id = c.querySelector('input[name="product"]');
            return {id: id ? id.value : '', title: t('.result-title'), contract: t('.contract'),
                    price: t('.price-wrapper'), offer: !!c.querySelector('[class*="clubcard-stripe"]')
                    || /clubcard\\s*price/i.test(c.innerText)}; })"""

    def _sim_only_page(self, ctx, u):
        steps = u.get("steps")
        want = lambda sid: not steps or any(sid == s or sid.startswith(s + "-") for s in steps)  # noqa: E731

        if want("page"):
            self._sim_step(ctx, u, "page", "urls", lambda: self._sim_overview(ctx, u))
        if steps and all(s == "page" for s in steps):
            return

        try:
            self._sim_listing(ctx, u)
            lengths = self._sim_contract_lengths(ctx)
            if not lengths:
                raise RuntimeError("no 'Contract length' options in the filter")
        except (RunCancelled, SiteUnavailable):
            raise
        except Exception as exc:
            ctx.record_error(f"{u['name']} contract lengths", "urls", exc, url=u["url"])
            return
        ctx.log(f"{u['name']}: contract lengths on the page: {', '.join(f'{m} months' for m in lengths)}")

        for months in lengths:
            prefix = f"{months}m"
            if steps and not any(s == prefix or s.startswith(prefix + "-") for s in steps):
                continue
            self._sim_length(ctx, u, months, want)
        self._clear_basket(ctx, u)

    def _sim_length(self, ctx, u, months, want):
        prefix = f"{months}m"
        found = {}

        def listing():
            self._sim_listing(ctx, u, months)
            found["plans"] = ctx.page.evaluate(self._SIM_CARDS_JS, self.SIM_CARD_SELECTOR)
            if want(f"{prefix}-list"):
                self._open_filters(ctx)
                ctx.shot(f"{u['name']} {months} months", "urls", full_page=True, url=u["url"])

        # the list is always read (the basket steps need it); a failure here stops this contract length
        if not self._sim_step(ctx, u, f"{prefix}-list" if want(f"{prefix}-list") else prefix, "urls", listing):
            return
        plans = found["plans"]
        offers = [p for p in plans if p["offer"]]
        unlimited = next((p for p in plans if p["title"].lower().startswith("unlimited")), None)  # sorted: cheapest
        targets = list(offers) if offers else plans[:1]
        if unlimited and unlimited["id"] not in [p["id"] for p in targets]:
            targets.append(unlimited)
        what = (f"Clubcard Price on {', '.join(p['title'] for p in offers)}" if offers
                else "no Clubcard Price, so the cheapest plan is used")
        ctx.log(f"{u['name']} {months} months: {len(plans)} plans; {what}; "
                f"basket journeys: {', '.join(p['title'] for p in targets)}, then {self.FAMILY_PLANS} x Unlimited")

        used = set()
        for plan in targets:
            sid = f"{prefix}-{slugify(plan['title'])}"
            if sid in used:  # two plans with the same name
                sid = f"{sid}-{plan['id']}"
            used.add(sid)
            if want(sid):
                self._sim_step(ctx, u, sid, "basket",
                               lambda plan=plan: self._sim_single(ctx, u, months, plan))
        if not unlimited:
            ctx.log(f"{u['name']} {months} months: no Unlimited plan; family basket skipped", "WARNING")
        elif want(f"{prefix}-family"):
            self._sim_step(ctx, u, f"{prefix}-family", "basket",
                           lambda: self._sim_family(ctx, u, months, unlimited))

    def _sim_step(self, ctx, u, sid, section, fn):
        """Run one step, up to SIM_ATTEMPTS times. Screenshots already taken are not repeated."""
        self._basket_taken = set()
        for attempt in range(1, self.SIM_ATTEMPTS + 1):
            ctx.check_cancel()
            try:
                fn()
                return True
            except (RunCancelled, SiteUnavailable):
                raise
            except Exception as exc:
                msg = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
                if attempt == self.SIM_ATTEMPTS:
                    # a picture of an empty basket is of no use: record the failure without one
                    ctx.record_error(f"{u['name']} [{sid}]", section, exc, url=u["url"],
                                     image=not self._sim_basket_empty(ctx))
                else:
                    ctx.log(f"{u['name']} [{sid}] failed ({msg}); trying again "
                            f"({attempt}/{self.SIM_ATTEMPTS - 1})", "WARNING")
        return False

    # ---- the listing -----------------------------------------------------
    def _sim_listing(self, ctx, u, months=None):
        """Open the page, sort by lowest price and, if given, tick that contract length in the filter."""
        page = ctx.page
        cards = page.locator(self.SIM_CARD_SELECTOR)
        for attempt in range(1, 6):
            status = ctx.goto(u["url"])
            if status >= 400:
                raise RuntimeError(f"{u['url']} answered HTTP {status}")
            try:
                cards.first.wait_for(state="visible", timeout=10000)
                break
            except Exception:
                if attempt == 5:
                    raise RuntimeError("the list of plans did not load")
                ctx.log(f"{u['name']}: the list of plans did not load; reloading the page", "WARNING")
        page.locator(self.SIM_SORT_SELECTOR).first.select_option(label="Lowest price")
        page.wait_for_function("() => location.href.includes('price_default_asc')", timeout=10000)
        page.wait_for_timeout(2500)
        if months is None:
            return
        self._open_filters(ctx)
        page.locator(self.SIM_TENURE_SELECTOR).filter(has_text=re.compile(rf"^\s*{months}\b")).first.click(timeout=8000)
        page.wait_for_function(
            """([sel, m]) => { const c = [...document.querySelectorAll(sel + ' .contract')];
                return c.length && c.every(e => e.innerText.trim().startsWith(m + '-month')); }""",
            arg=[self.SIM_CARD_SELECTOR, str(months)], timeout=15000)
        page.wait_for_timeout(1500)

    def _sim_contract_lengths(self, ctx):
        self._open_filters(ctx)
        texts = ctx.page.locator(self.SIM_TENURE_SELECTOR).all_text_contents()
        found = [re.match(r"\s*(\d+)", t) for t in texts]
        return sorted({int(m.group(1)) for m in found if m})

    def _sim_overview(self, ctx, u):
        self._sim_listing(ctx, u)
        self._open_filters(ctx)
        label = f"{u['name']} lowest price first"
        if self._once(label):
            ctx.shot(label, "urls", full_page=True, url=u["url"])
        if u.get("accordion_shots", 1):
            self._sim_faqs(ctx, u)

    def _sim_faqs(self, ctx, u):
        """One screenshot of the FAQ list for each question, with only that answer open."""
        page = ctx.page
        counts = page.evaluate(self._TAG_JS, [self.accordion_header_selector, self.accordion_group_selector])
        if not counts:
            ctx.log(f"{u['name']}: no FAQs found on the page", "WARNING")
            return
        ctx.log(f"{u['name']}: opening {sum(counts)} FAQs one by one")
        for gi, n in enumerate(counts):
            group = page.locator(f'[data-snap-grp="{gi}"]').first
            for hi in range(n):
                ctx.check_cancel()
                head = page.locator(f'[data-snap-acc="{gi}-{hi}"]')
                title = " ".join(head.inner_text(timeout=3000).split())[:50]
                label = f"{u['name']} FAQ {gi + 1}-{hi + 1} {title}"
                for other in range(n):
                    if other != hi:
                        o = page.locator(f'[data-snap-acc="{gi}-{other}"]')
                        if self._is_open(o):
                            self._toggle(ctx, o, False)
                if not self._toggle(ctx, head, True):
                    raise RuntimeError(f"FAQ '{title}' would not open")
                if self._once(label):
                    group.scroll_into_view_if_needed(timeout=5000)
                    ctx.shot(label, "accordion", locator=group, url=u["url"])

    # ---- basket ----------------------------------------------------------
    def _sim_add(self, ctx, u, months, plan, shot_prefix=None):
        """Press Add on a plan and answer the pop-ups until the basket page shows.

        With shot_prefix, each pop-up is captured first.
        """
        page = ctx.page
        self._sim_listing(ctx, u, months)
        card = page.locator(self.SIM_CARD_SELECTOR).filter(has=page.locator(f'input[name="product"][value="{plan["id"]}"]'))
        button = card.first.locator('button[title="Add"]')
        button.scroll_into_view_if_needed(timeout=8000)
        button.click(timeout=8000)

        modal = page.locator(self.MODAL_SELECTOR)
        new_cust = modal.get_by_role("button", name="New customer").locator("visible=true")
        yes = modal.get_by_role("button", name=re.compile(r"^Yes, pay")).locator("visible=true")
        for _ in range(80):  # 40 seconds
            ctx.check_cancel()
            if new_cust.count():
                if shot_prefix:
                    self._joining_shot(ctx, u, f"{shot_prefix} 1 joining or existing customer")
                new_cust.first.click(timeout=5000)
                page.wait_for_timeout(1500)
            elif yes.count():
                if shot_prefix:
                    self._modal_shot(ctx, u, f"{shot_prefix} 2 clubcard membership")
                yes.first.click(timeout=5000)
                page.wait_for_timeout(1500)
            elif "/checkout/cart" in page.url:
                break
            page.wait_for_timeout(500)
        else:
            raise RuntimeError("Add did not lead to the basket page")
        for second in range(45):
            if page.locator("a.remove-modal-btn").locator("visible=true").count():
                break
            if second >= 15 and self._sim_basket_empty(ctx):
                break
            page.wait_for_timeout(1000)
        if not self._sim_cart_count(ctx):
            raise RuntimeError("the basket page shows no items")
        # the basket page keeps saving for a while; leaving it too early can lose the whole basket
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(5000)

    def _sim_basket_empty(self, ctx):
        try:
            return ("/checkout/cart" in ctx.page.url
                    and ctx.page.get_by_text("Your basket is empty").locator("visible=true").count() > 0)
        except Exception:
            return False

    def _sim_perks_shot(self, ctx, u, perks, label):
        """Screenshot of the family perk pop-up, with the window made tall enough to show every plan."""
        if not self._once(label):
            return
        page = ctx.page
        base = page.viewport_size or {"width": 1440, "height": 900}
        content = perks.locator(".modal-content").first
        height = base["height"]
        try:
            # the pop-up grows more slowly than the window, so repeat until nothing is left to scroll
            for _ in range(6):
                hidden = content.evaluate("e => e.scrollHeight - e.clientHeight")
                if hidden <= 0 or height >= 4000:
                    break
                height = min(height + int(hidden) + 80, 4000)
                page.set_viewport_size({"width": base["width"], "height": height})
                page.wait_for_timeout(800)
            content.evaluate("e => e.scrollTop = 0")
            ctx.shot(label, "basket", full_page=False, url=u["url"])
        finally:
            page.set_viewport_size(base)

    def _sim_wait_spinner(self, ctx):
        """Wait until the page has finished saving: network quiet and no loading spinner showing."""
        page = ctx.page
        page.wait_for_timeout(1000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        try:
            page.wait_for_function(
                """() => ![...document.querySelectorAll('.loading-mask, .tm-loader, img[src*="loader"]')].some(e => {
                    const r = e.getBoundingClientRect(), st = getComputedStyle(e);
                    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden'; })""", timeout=60000)
        except Exception:
            ctx.log("A loading spinner did not go away; carrying on", "WARNING")
        page.wait_for_timeout(1000)

    def _sim_cart_count(self, ctx):
        return ctx.page.locator("a.remove-modal-btn").locator("visible=true").count()

    def _sim_cart_shot(self, ctx, u, label, expected):
        items = self._sim_cart_count(ctx)
        if items != expected:
            raise RuntimeError(f"expected {expected} item(s) in the basket, found {items}")
        self._open_basket_sections(ctx, u)
        if self._once(label):
            ctx.shot(label, "basket", full_page=True, url=u["url"])

    def _sim_single(self, ctx, u, months, plan):
        """Empty basket -> add one plan -> capture pop-ups and basket -> remove it."""
        self._clear_basket(ctx, u)
        label = f"{u['name']} {months} months {plan['title']}"
        self._sim_add(ctx, u, months, plan, shot_prefix=label)
        self._sim_cart_shot(ctx, u, f"{label} 3 basket", 1)
        self._clear_basket(ctx, u)

    def _sim_family(self, ctx, u, months, plan):
        """Four of the Unlimited plan -> choose the money-off family perk for each -> capture the basket."""
        page = ctx.page
        n = self.FAMILY_PLANS
        label = f"{u['name']} {months} months {n} x {plan['title']}"
        self._clear_basket(ctx, u)
        # The site now and then ignores an Add, so go by what the basket holds, not by how often we pressed it.
        have = 0
        for _ in range(n * 2):
            try:
                self._sim_add(ctx, u, months, plan)
            except (RunCancelled, SiteUnavailable):
                raise
            except Exception as exc:
                ctx.log(f"{label}: an Add did not work ({str(exc).splitlines()[0]})", "WARNING")
                continue
            have = self._sim_cart_count(ctx)
            ctx.log(f"{label}: {have} of {n} in the basket")
            if have >= n:
                break
        if have != n:
            raise RuntimeError(f"wanted {n} plans in the basket, it has {have}")

        perks = page.locator(self.PERKS_SELECTOR).first
        try:
            perks.wait_for(state="visible", timeout=20000)
        except Exception:
            page.goto(CART_URL, wait_until="domcontentloaded", timeout=45000)
            perks.wait_for(state="visible", timeout=30000)
        groups = perks.locator(".perc-group")
        groups.nth(n - 1).wait_for(state="attached", timeout=15000)
        for i in range(groups.count()):
            options = groups.nth(i).locator("label.choice")
            money_off = options.filter(has_text=re.compile(r"£\s*[\d.]+\s*off", re.I))
            choice = money_off.first if money_off.count() else options.first
            # the pop-up covers itself with a spinner while it saves each choice, so allow the click time
            choice.scroll_into_view_if_needed(timeout=30000)
            choice.click(timeout=30000)
            page.wait_for_timeout(1500)
        ctx.log(f"{label}: chose a family perk for {groups.count()} plans")
        self._sim_wait_spinner(ctx)
        self._sim_perks_shot(ctx, u, perks, f"{label} 1 family perks")
        # saving the perks reloads the basket page, which can take a long time
        perks.get_by_role("button", name="Choose these perks").click(timeout=60000)
        perks.wait_for(state="hidden", timeout=90000)
        page.wait_for_timeout(3000)
        for _ in range(60):
            if self._sim_cart_count(ctx) >= n:
                break
            page.wait_for_timeout(1000)
        self._sim_wait_spinner(ctx)
        self._sim_cart_shot(ctx, u, f"{label} 2 basket", n)
        self._clear_basket(ctx, u)
