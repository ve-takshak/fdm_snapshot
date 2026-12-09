"""Tesco Mobile (https://www.tescomobile.com/): page captures plus the product-page data options."""
import re

from .common import SiteProvider


class TescoProvider(SiteProvider):
    key = "tesco"

    menu_item_selector = "nav.main-menu-custom > ul > li"
    carousel_selector = ".cmp-carousel"
    carousel_item_selector = ".cmp-carousel__item"
    carousel_next_selector = ".cmp-carousel__action--next"
    carousel_pause_selector = ".cmp-carousel__action--pause"
    carousel_prev_selector = ".cmp-carousel__action--previous"
    carousel_active_class = "cmp-carousel__item--active"
    filter_toggle_selector = ".filter.action.secondary"
    filter_panel_selector = ".filter-holder"
    accordion_header_selector = ".cmp-accordion__button, h3[aria-expanded]"
    accordion_group_selector = ".cmp-accordion, ul"
    listing_card_selector = ".product-item .result-thumbnail img"

    # ---- product pages ---------------------------------------------------
    # Fixed choices, applied on every page ticked as "Product page". The key is matched against the
    # option group's heading ("Choose how you'd like to pay", "Colour", "Storage"); a group that is not
    # on a page is skipped. Colour falls back to the darkest swatch, the others keep the page default.
    PRODUCT_FIXED = {"pay": "Pay monthly", "colour": "Black", "storage": "256GB"}
    PRODUCT_GROUP_SELECTOR = ".swatch-attribute"
    PRODUCT_OPTION_SELECTOR = "a.swatch-option, a.swatch-option-item"
    DATA_INPUT_SELECTOR = "input.radio.bundle.option"

    def _product_prepare(self, ctx, u):
        page = ctx.page
        groups = page.locator(self.PRODUCT_GROUP_SELECTOR)
        for gi in range(groups.count()):
            g = groups.nth(gi)
            head = g.locator(".swatch-attribute-label").first
            title = (head.inner_text() if head.count() else "").strip()
            key = next((k for k in self.PRODUCT_FIXED if k in title.lower()
                        or (k == "colour" and "color" in title.lower())), None)
            if key is None:
                ctx.log(f"{u['name']}: option group '{title}' has no fixed choice; keeping the page default")
                continue
            opts = g.locator(self.PRODUCT_OPTION_SELECTOR)
            names = [(opts.nth(i).inner_text() or "").strip() for i in range(opts.count())]
            want = self.PRODUCT_FIXED[key].lower().replace(" ", "")
            idx = next((i for i, n in enumerate(names) if n.lower().replace(" ", "") == want), None)
            if idx is None and key == "colour" and opts.count():
                idx = self._darkest(g)
                if idx is not None:
                    ctx.log(f"{u['name']}: '{self.PRODUCT_FIXED[key]}' not found in {title}; using darkest swatch '{names[idx]}'", "WARNING")
            if idx is None:
                ctx.log(f"{u['name']}: '{self.PRODUCT_FIXED[key]}' not found in {title} {names}; keeping the page default", "WARNING")
                continue
            opt = opts.nth(idx)
            cls = opt.get_attribute("class") or ""
            if "selected" in cls.split():
                ctx.log(f"{u['name']}: {title} already '{names[idx]}'")
                continue
            if "disabled" in cls.split():
                ctx.log(f"{u['name']}: '{names[idx]}' in {title} is not available; keeping the page default", "WARNING")
                continue
            opt.scroll_into_view_if_needed()
            opt.click()
            page.wait_for_timeout(2000)
            ctx.log(f"{u['name']}: {title} -> {names[idx]}")

        self._show_full_overview(ctx, u)

    def _show_full_overview(self, ctx, u):
        """Click 'Show full overview' in the Overview tab so the whole text is in the full-page screenshot."""
        link = ctx.page.locator("a.toggle-more-less-text", has_text="full overview").first
        try:
            if link.count() and link.is_visible():
                link.scroll_into_view_if_needed()
                link.click(timeout=4000)
                ctx.page.wait_for_timeout(800)
                ctx.log(f"{u['name']}: opened 'Show full overview'")
        except Exception as exc:
            ctx.log(f"{u['name']}: could not open 'Show full overview': {str(exc).splitlines()[0]}", "WARNING")

    def _darkest(self, group):
        return group.evaluate(
            """(g) => { const opts = [...g.querySelectorAll('a.swatch-option, a.swatch-option-item')];
                const lum = (c) => { const m = c.match(/\\d+(\\.\\d+)?/g); if (!m || (m.length > 3 && +m[3] === 0)) return null;
                    return 0.2126 * m[0] + 0.7152 * m[1] + 0.0722 * m[2]; };
                let best = -1, bestL = 1e9;
                opts.forEach((o, i) => { for (const e of [o, ...o.querySelectorAll('*')]) {
                    const l = lum(getComputedStyle(e).backgroundColor);
                    if (l !== null && l < bestL) { bestL = l; best = i; } } });
                return best < 0 ? null : best; }""")

    _AREA_JS = """() => {
        let el = document.querySelector('.swatch-attribute');
        while (el && el.parentElement) {
            const t = el.innerText || '';
            if (t.includes('Choose your data') && t.includes('Contract length')) break;
            el = el.parentElement;
        }
        if (!el || el === document.body) return 0;
        return Math.ceil(el.getBoundingClientRect().bottom + window.scrollY);
    }"""

    _HIDE_FIXED_JS = """() => { document.querySelectorAll('body *').forEach(e => {
        const st = getComputedStyle(e);
        if ((st.position === 'fixed' || st.position === 'sticky') && e.getBoundingClientRect().top > 60) {
            e.setAttribute('data-snap-hidden', e.style.visibility || '-'); e.style.visibility = 'hidden'; } }); }"""
    _SHOW_FIXED_JS = """() => document.querySelectorAll('[data-snap-hidden]').forEach(e => {
        const v = e.getAttribute('data-snap-hidden'); e.style.visibility = v === '-' ? '' : v;
        e.removeAttribute('data-snap-hidden'); })"""

    _TOTALS_JS = """() => {
        const t = document.body.innerText.replace(/\\s+/g, ' ');
        const g = (re) => { const m = t.match(re); return m ? m[1] : ''; };
        return {monthly: g(/Monthly total\\s*£\\s*([\\d.,]+)/i), upfront: g(/Upfront cost\\s*£\\s*([\\d.,]+)/i),
                contract: g(/Contract length\\s*(\\d+)\\s*months/i)};
    }"""

    def _monthly_total(self, ctx, wait_ms=0):
        """The 'Monthly total' number as a float; 0.0 while the page prices are not loaded."""
        end = wait_ms
        while True:
            val = ctx.page.evaluate(self._TOTALS_JS)["monthly"].replace(",", "")
            try:
                num = float(val)
            except ValueError:
                num = 0.0
            if num > 0 or end <= 0:
                return num
            ctx.page.wait_for_timeout(500)
            end -= 500

    def _product_ready(self, ctx):
        return self._monthly_total(ctx, wait_ms=6000) > 0

    OFFER_ITEM_SELECTOR = ".promo-items .sale-type"
    OFFER_PANEL_SELECTOR = "aside.modal-slide._show"

    def _product_offers(self, ctx, u):
        """Click each offer in the list under the product image; each opens a panel on the right."""
        page = ctx.page
        items = page.locator(self.OFFER_ITEM_SELECTOR)
        total = items.count()
        if not total:
            ctx.log(f"{u['name']}: no offers listed under the product image")
            return
        shown = [i for i in range(total) if items.nth(i).is_visible()]
        ctx.log(f"{u['name']}: {len(shown)} offers to open ({total - len(shown)} hidden ones skipped)")
        base_h = (page.viewport_size or {"height": 900})["height"]
        width = (page.viewport_size or {"width": 1440})["width"]
        for n, i in enumerate(shown, 1):
            ctx.check_cancel()
            item = items.nth(i)
            title = " ".join((item.inner_text() or "").split()) or f"offer {n}"
            try:
                item.scroll_into_view_if_needed()
                item.locator("a").first.click(timeout=5000)
                panel = page.locator(self.OFFER_PANEL_SELECTOR).first
                panel.wait_for(state="visible", timeout=6000)
                page.wait_for_timeout(1200)
                # a long offer scrolls inside the panel: make the window as tall as the text so all of it shows
                need = panel.evaluate(
                    "p => Math.max(p.scrollHeight, ...[...p.querySelectorAll('*')].map(e => e.scrollHeight))")
                if need > base_h:
                    page.set_viewport_size({"width": width, "height": min(int(need) + 40, 4000)})
                    page.wait_for_timeout(700)
                ctx.shot(f"{u['name']} offer {n} {title[:50]}", "offers", full_page=False, url=u["url"])
            except Exception as exc:  # one bad offer must not stop the others
                if exc.__class__.__name__ in ("RunCancelled", "SiteUnavailable"):
                    raise
                ctx.record_error(f"{u['name']} offer {n}", "offers", exc, url=u["url"])
            finally:
                page.set_viewport_size({"width": width, "height": base_h})
                self._close_offer(ctx)

    def _close_offer(self, ctx):
        page = ctx.page
        panel = page.locator(self.OFFER_PANEL_SELECTOR)
        if not panel.count():
            return
        try:
            panel.first.locator(".action-close, [class*=close]").first.click(timeout=3000)
        except Exception:
            page.keyboard.press("Escape")
        try:
            panel.first.wait_for(state="hidden", timeout=3000)
        except Exception:
            ctx.log("An offer panel did not close", "WARNING")
        page.wait_for_timeout(500)

    def _product_variants(self, ctx, u):
        page = ctx.page
        # one entry per data option (the page carries a hidden second copy of each for small screens)
        options = page.evaluate(
            """(sel) => [...document.querySelectorAll(sel)].map(i => {
                const l = document.querySelector('label[for="' + i.id + '"]');
                return {id: i.id, visible: !!l && l.getBoundingClientRect().height > 0,
                        text: l ? l.innerText.replace(/\\s+/g, ' ').trim() : ''}; })
                .filter(o => o.visible)""", self.DATA_INPUT_SELECTOR)
        if not options:
            ctx.log(f"{u['name']}: no 'Choose your data' options found on this product page", "WARNING")
            return
        ctx.log(f"{u['name']}: stepping through {len(options)} data options")
        for opt in options:
            ctx.check_cancel()
            data = re.split(r"\s+data\b", opt["text"], 1)[0].strip() or opt["text"]
            try:
                label = page.locator(f'label[for="{opt["id"]}"]').first
                label.scroll_into_view_if_needed()
                label.click()
                page.wait_for_timeout(1500)
                self._monthly_total(ctx, wait_ms=6000)  # let the price update
                # the "extra £ per month with Clubcard" pop-ups cover the option cards
                page.evaluate("document.querySelectorAll('.tooltip-content').forEach(e => e.style.display = 'none')")
                totals = page.evaluate(self._TOTALS_JS)
                page.evaluate("window.scrollTo(0, 0)")
                bottom = page.evaluate(self._AREA_JS)
                width = (page.viewport_size or {"width": 1440})["width"]
                if bottom:
                    # full width from the top of the page to the end of the purchase block (no footer);
                    # the bars that follow the scroll would sit on top of the content, so hide them
                    page.evaluate(self._HIDE_FIXED_JS)
                    page.wait_for_timeout(300)
                    ctx.shot(f"{u['name']} {data}", "products", url=u["url"],
                             clip={"x": 0, "y": 0, "width": width, "height": bottom})
                    page.evaluate(self._SHOW_FIXED_JS)
                else:
                    ctx.shot(f"{u['name']} {data}", "products", full_page=False, url=u["url"])
                ctx.log(f"{u['name']} / {data}: monthly total £{totals['monthly']}, upfront £{totals['upfront']}, "
                        f"contract {totals['contract']} months")
            except Exception as exc:  # one bad option must not stop the others
                if exc.__class__.__name__ in ("RunCancelled", "SiteUnavailable"):
                    raise
                ctx.record_error(f"{u['name']} {data}", "products", exc, url=u["url"])
