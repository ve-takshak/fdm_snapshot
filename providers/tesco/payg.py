"""Tesco Mobile "Pay as you go essentials" page: fixed flow for URL rows with page type "Pay as you go SIM".

1. page          sorted by lowest price: full-page screenshot.
2. offers        for every plan with a Clubcard offer badge: click the badge, screenshot the popover, close it.
3. plan-<slug>   basket journey (qty 1) for every offer plan, plus the cheapest non-offer plan (or cheapest plan if none).

The names on the left are step ids: each step can be retried on its own, and a failed one ends its
error label with "[step id]".
"""
import re

from ..base import RunCancelled, SiteUnavailable, slugify


class PaygFlow:
    """Mixed into TescoProvider, which supplies the pop-up and basket helpers."""

    PAYG_CARD_SELECTOR = ".product-item.payg-essentials"
    PAYG_SORT_SELECTOR = "select.ais-SortBy-select"
    PAYG_ATTEMPTS = 3

    _PAYG_CARDS_JS = """(sel) => [...document.querySelectorAll(sel)]
        .filter(c => c.getBoundingClientRect().height > 0).map(c => {
            const t = (s) => { const e = c.querySelector(s); return e ? e.innerText.replace(/\\s+/g, ' ').trim() : ''; };
            const id = c.querySelector('input[name="product"]');
            const offerEl = c.querySelector('.free-gift.label, [class*="clubcard-stripe"]');
            return {id: id ? id.value : '', title: t('.result-title'),
                    price: t('.price-wrapper'),
                    offer: !!offerEl || /clubcard\\s*price/i.test(c.innerText),
                    offerText: offerEl ? offerEl.innerText.replace(/\\s+/g, ' ').trim() : ''}; })"""

    def _payg_page(self, ctx, u):
        steps = u.get("steps")
        want = lambda sid: not steps or any(sid == s or sid.startswith(s + "-") for s in steps)  # noqa: E731

        if want("page"):
            self._payg_step(ctx, u, "page", "urls", lambda: self._payg_overview(ctx, u))
        if steps and all(s == "page" for s in steps):
            return

        try:
            self._payg_listing(ctx, u)
            plans = ctx.page.evaluate(self._PAYG_CARDS_JS, self.PAYG_CARD_SELECTOR)
            if not plans:
                raise RuntimeError("no Pay as you go plans found on the page")
        except (RunCancelled, SiteUnavailable):
            raise
        except Exception as exc:
            err_id = f" [{steps[0]}]" if steps and len(steps) == 1 else " plans"
            ctx.record_error(f"{u['name']}{err_id}", "urls", exc, url=u["url"],
                             image=ctx.page.url != "about:blank")
            return

        offers = [p for p in plans if p["offer"]]
        non_offers = [p for p in plans if not p["offer"]]
        single_plans = list(offers) + (non_offers[:1] if offers else plans[:1])

        what = (f"Clubcard offer on {', '.join(p['title'] for p in offers)}" if offers
                else "no Clubcard offer")
        ctx.log(f"{u['name']}: {len(plans)} plans; {what}; "
                f"basket journeys: {', '.join(p['title'] for p in single_plans)}")

        if want("offers"):
            self._payg_step(ctx, u, "offers", "offers", lambda: self._payg_offers(ctx, u, offers))

        need_clear = False
        used = set()
        for plan in single_plans:
            sid = f"plan-{slugify(plan['title'])}"
            if sid in used:
                sid = f"{sid}-{plan['id']}"
            used.add(sid)
            if want(sid):
                need_clear = True
                if self._payg_step(ctx, u, sid, "basket",
                                   lambda plan=plan: self._payg_single(ctx, u, plan)):
                    need_clear = False

        if need_clear:
            self._clear_basket(ctx, u)

    def _payg_step(self, ctx, u, sid, section, fn):
        """Run one step, up to PAYG_ATTEMPTS times. Screenshots already taken are not repeated."""
        self._basket_taken = set()
        for attempt in range(1, self.PAYG_ATTEMPTS + 1):
            ctx.check_cancel()
            try:
                fn()
                return True
            except (RunCancelled, SiteUnavailable):
                raise
            except Exception as exc:
                msg = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
                if attempt == self.PAYG_ATTEMPTS:
                    no_img = ctx.page.url == "about:blank" or (section == "basket" and self._payg_basket_empty(ctx))
                    ctx.record_error(f"{u['name']} [{sid}]", section, exc, url=u["url"], image=not no_img)
                else:
                    ctx.log(f"{u['name']} [{sid}] failed ({msg}); trying again "
                            f"({attempt}/{self.PAYG_ATTEMPTS - 1})", "WARNING")
        return False

    # ---- listing & overview ----------------------------------------------
    def _payg_listing(self, ctx, u):
        """Open the page (reloading up to 5 times if plans fail to load) and sort by lowest price."""
        page = ctx.page
        cards = page.locator(self.PAYG_CARD_SELECTOR)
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
                ctx.log(f"{u['name']}: the list of plans did not load; reloading the page ({attempt}/4)", "WARNING")
        sort = page.locator(self.PAYG_SORT_SELECTOR).first
        if sort.count():
            sort.select_option(label="Lowest price")
            page.wait_for_function("() => location.href.includes('price_default_asc')", timeout=10000)
            page.wait_for_timeout(2500)

    def _payg_overview(self, ctx, u):
        self._payg_listing(ctx, u)
        self._open_filters(ctx)
        self._open_accordions(ctx)
        label = f"{u['name']} lowest price first"
        if self._once(label):
            ctx.shot(label, "urls", full_page=True, url=u["url"])

    # ---- offers ----------------------------------------------------------
    def _payg_offers(self, ctx, u, offers):
        """Open the Clubcard offer popover on every qualifying plan, screenshot it, and close it."""
        if not offers:
            ctx.log(f"{u['name']}: no plans with a Clubcard offer found")
            return
        page = ctx.page
        self._payg_listing(ctx, u)
        base = page.viewport_size or {"width": 1440, "height": 900}
        for plan in offers:
            ctx.check_cancel()
            card = page.locator(self.PAYG_CARD_SELECTOR).filter(
                has=page.locator(f'input[name="product"][value="{plan["id"]}"]')
            ).first
            badge = card.locator(".free-gift.label, [class*='clubcard-stripe']").first
            if not badge.count():
                raise RuntimeError(f"no clickable Clubcard offer found on {plan['title']}")
            badge.evaluate("e => e.scrollIntoView({block: 'start'})")
            page.wait_for_timeout(300)
            page.evaluate("window.scrollBy(0, -200)")
            page.wait_for_timeout(300)
            badge.click(timeout=5000)
            tooltip = card.locator(".free-gift-tooltip").first
            tooltip.wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(500)
            try:
                box = tooltip.bounding_box()
                if box and (box["y"] < 0 or box["y"] + box["height"] > base["height"]):
                    need_h = min(max(base["height"], int(box["y"] + box["height"] + 60)), 3000)
                    if box["y"] < 0:
                        page.evaluate(f"window.scrollBy(0, {int(box['y']) - 40})")
                        page.wait_for_timeout(300)
                    elif need_h > base["height"]:
                        page.set_viewport_size({"width": base["width"], "height": need_h})
                        page.wait_for_timeout(400)
                label = f"{u['name']} offer {plan['title']}"
                if self._once(label):
                    ctx.shot(label, "offers", full_page=False, url=u["url"])
            finally:
                page.set_viewport_size(base)
                close = tooltip.locator(".close").first
                if close.count() and close.is_visible():
                    close.click(timeout=4000)
                else:
                    page.keyboard.press("Escape")
                try:
                    tooltip.wait_for(state="hidden", timeout=4000)
                except Exception:
                    pass
                page.wait_for_timeout(400)

    # ---- basket ----------------------------------------------------------
    def _payg_add(self, ctx, u, plan, shot_prefix=None):
        """Click Buy now on a plan and handle any pop-ups until the basket page loads.

        The site allows one Pay as you go item at a time: if an older basket exists, it is dropped
        with "Keep my new basket".
        """
        page = ctx.page
        self._payg_listing(ctx, u)
        card = page.locator(self.PAYG_CARD_SELECTOR).filter(
            has=page.locator(f'input[name="product"][value="{plan["id"]}"]')
        ).first
        button = card.locator('button[title="Buy now"], button[title="Add"]').first
        button.scroll_into_view_if_needed(timeout=8000)
        button.click(timeout=8000)

        modal = page.locator(self.MODAL_SELECTOR)
        new_cust = modal.get_by_role("button", name="New customer").locator("visible=true")
        yes = modal.get_by_role("button", name=re.compile(r"^Yes, pay", re.I)).locator("visible=true")
        keep_new = modal.get_by_role("button", name="Keep my new basket").locator("visible=true")

        for _ in range(80):  # 40 seconds
            ctx.check_cancel()
            if keep_new.count():
                keep_new.first.click(timeout=5000)
                ctx.log(f"{u['name']}: an older basket was found; chose 'Keep my new basket'")
                page.wait_for_timeout(3000)
            elif new_cust.count():
                if shot_prefix:
                    self._joining_shot(ctx, u, f"{shot_prefix} 1 joining or existing customer")
                new_cust.first.click(timeout=5000)
                page.wait_for_timeout(2000)
            elif yes.count():
                if shot_prefix:
                    self._modal_shot(ctx, u, f"{shot_prefix} 2 clubcard membership")
                yes.first.click(timeout=5000)
                page.wait_for_timeout(2000)
            elif "/checkout/cart" in page.url:
                break
            page.wait_for_timeout(500)
        else:
            raise RuntimeError("Buy now did not lead to the basket page")

        for second in range(45):
            if page.locator("a.remove-modal-btn").locator("visible=true").count():
                break
            if second >= 15 and self._payg_basket_empty(ctx):
                break
            page.wait_for_timeout(1000)
        if not self._payg_cart_count(ctx):
            raise RuntimeError("the basket page shows no items")

        # wait for network idle + 5 seconds so the basket finishes saving before leaving
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(5000)

        # handle insurance pop-up if Tesco ever adds one to PAYG
        dont_need = self._wait_visible(modal.locator('input[value="I don\'t need insurance"]'), 2000)
        if dont_need:
            more = self._wait_visible(modal.get_by_text("Show more", exact=True), 1500)
            if more:
                more.click()
                page.wait_for_timeout(1000)
            if shot_prefix:
                self._modal_shot(ctx, u, f"{shot_prefix} 3 insurance")
            dont_need.click()
            cont = self._wait_visible(modal.get_by_text("Continue", exact=True), 10000)
            if cont:
                if shot_prefix:
                    self._modal_shot(ctx, u, f"{shot_prefix} 4 no insurance warning")
                cont.click()
                page.wait_for_timeout(2000)

    def _payg_basket_empty(self, ctx):
        try:
            return ("/checkout/cart" in ctx.page.url
                    and ctx.page.get_by_text("Your basket is empty").locator("visible=true").count() > 0)
        except Exception:
            return False

    def _payg_cart_count(self, ctx):
        return ctx.page.locator("a.remove-modal-btn").locator("visible=true").count()

    def _payg_cart_shot(self, ctx, u, label, expected):
        items = self._payg_cart_count(ctx)
        if items != expected:
            raise RuntimeError(f"expected {expected} item(s) in the basket, found {items}")
        self._open_basket_sections(ctx, u)
        if self._once(label):
            ctx.shot(label, "basket", full_page=True, url=ctx.page.url)

    def _payg_single(self, ctx, u, plan):
        """Empty basket -> add one plan -> capture pop-ups and basket -> empty it."""
        self._clear_basket(ctx, u)
        label = f"{u['name']} {plan['title']}"
        self._payg_add(ctx, u, plan, shot_prefix=label)
        self._payg_cart_shot(ctx, u, f"{label} basket", 1)
        self._clear_basket(ctx, u)
