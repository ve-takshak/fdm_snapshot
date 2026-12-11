"""Tesco Mobile (https://www.tescomobile.com/): page captures, product pages, SIM only and PAYG flows."""
import re

from ..common import SiteProvider
from .payg import PaygFlow
from .simonly import SimOnlyFlow


class TescoProvider(PaygFlow, SimOnlyFlow, SiteProvider):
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
    # Choices applied on every URL with the page type "Product page". The key is matched against the
    # option group's heading ("Choose how you'd like to pay", "Colour", "Storage"); a group that is not
    # on a page is skipped. A URL's own Colour / Storage replaces the default here, and it is an error if
    # the page does not offer it. For the defaults, colour falls back to the darkest swatch, the others
    # keep the page default.
    PRODUCT_DEFAULTS = {"pay": "Pay monthly", "colour": "Black", "storage": "256GB"}
    PRODUCT_GROUP_SELECTOR = ".swatch-attribute"
    PRODUCT_OPTION_SELECTOR = "a.swatch-option, a.swatch-option-item"
    DATA_INPUT_SELECTOR = "input.radio.bundle.option"

    def _product_prepare(self, ctx, u, overview=True):
        page = ctx.page
        asked = {k: (u.get(k) or "").strip() for k in ("colour", "storage")}
        asked = {k: v for k, v in asked.items() if v}
        if asked.get("storage", "").isdigit():
            asked["storage"] += "GB"
        wanted = {**self.PRODUCT_DEFAULTS, **asked}
        found = set()
        groups = page.locator(self.PRODUCT_GROUP_SELECTOR)
        for gi in range(groups.count()):
            g = groups.nth(gi)
            head = g.locator(".swatch-attribute-label").first
            title = (head.inner_text() if head.count() else "").strip()
            key = next((k for k in wanted if k in title.lower()
                        or (k == "colour" and "color" in title.lower())), None)
            if key is None:
                ctx.log(f"{u['name']}: option group '{title}' has no fixed choice; keeping the page default")
                continue
            found.add(key)
            opts = g.locator(self.PRODUCT_OPTION_SELECTOR)
            names = [(opts.nth(i).inner_text() or "").strip() for i in range(opts.count())]
            want = wanted[key].lower().replace(" ", "")
            idx = next((i for i, n in enumerate(names) if n.lower().replace(" ", "") == want), None)
            if idx is None and key in asked:
                self._variant_missing(ctx, u, key, f"{title} '{asked[key]}' is not offered (choices: {', '.join(names)})")
                continue
            if idx is None and key == "colour" and opts.count():
                idx = self._darkest(g)
                if idx is not None:
                    ctx.log(f"{u['name']}: '{wanted[key]}' not found in {title}; using darkest swatch '{names[idx]}'", "WARNING")
            if idx is None:
                ctx.log(f"{u['name']}: '{wanted[key]}' not found in {title} {names}; keeping the page default", "WARNING")
                continue
            opt = opts.nth(idx)
            cls = opt.get_attribute("class") or ""
            if "selected" in cls.split():
                ctx.log(f"{u['name']}: {title} already '{names[idx]}'")
                continue
            if "disabled" in cls.split():
                if key in asked:
                    self._variant_missing(ctx, u, key, f"{title} '{names[idx]}' is not available")
                else:
                    ctx.log(f"{u['name']}: '{names[idx]}' in {title} is not available; keeping the page default", "WARNING")
                continue
            opt.scroll_into_view_if_needed()
            opt.click()
            page.wait_for_timeout(2000)
            ctx.log(f"{u['name']}: {title} -> {names[idx]}")

        # no groups at all means the page did not load properly; that is handled by reloading it
        for key in asked.keys() - found if found else ():
            self._variant_missing(ctx, u, key, f"the page has no {key} choice, so '{asked[key]}' could not be selected")

        if overview:
            self._show_full_overview(ctx, u)

    def _variant_missing(self, ctx, u, key, message):
        """The colour / storage asked for cannot be selected: show it as an error of the run, once.

        The capture carries on with what the page shows.
        """
        reported = ctx.__dict__.setdefault("variants_missing", set())
        if (u["name"], u["url"], key) in reported:
            return
        reported.add((u["name"], u["url"], key))
        ctx.record_error(f"{u['name']} {key}", "products", RuntimeError(message), url=u["url"])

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

    # End of the purchase block: the bottom of the product's main column (the details and footer below it
    # are already in the first full-page screenshot).
    _AREA_JS = """() => {
        const el = document.querySelector('.product-info-main');
        if (!el) return 0;
        return Math.ceil(el.getBoundingClientRect().bottom + window.scrollY) + 20;
    }"""

    # The product image column is sticky too once the page has been scrolled, but it must stay in the picture.
    _HIDE_FIXED_JS = """() => { document.querySelectorAll('body *').forEach(e => {
        if (e.closest('.product-media-wrapper')) return;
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

    def _open_change_panels(self, ctx, u):
        """Open the 'Change' panels (Upfront cost, Contract length) so their options show in the screenshot."""
        page = ctx.page
        fields = page.locator(".field.option:has(.option-collapsible .collapsible-action)")
        for i in range(fields.count()):
            f = fields.nth(i)
            if "active" in (f.get_attribute("class") or "").split():
                continue
            try:
                f.locator(".collapsible-action").first.scroll_into_view_if_needed()
                f.locator(".collapsible-action").first.click(timeout=4000)
                page.wait_for_timeout(700)
            except Exception as exc:
                ctx.log(f"{u['name']}: could not open a 'Change' panel: {str(exc).splitlines()[0]}", "WARNING")

    UPFRONT_INPUT_SELECTOR = 'input[name="dynamic_bundle_option[tm_puf]"]'

    def _data_options(self, ctx):
        """The visible 'Choose your data' options (the page carries a hidden second copy for small screens)."""
        return ctx.page.evaluate(
            """(sel) => [...document.querySelectorAll(sel)].map(i => {
                const l = document.querySelector('label[for="' + i.id + '"]');
                return {id: i.id, visible: !!l && l.getBoundingClientRect().height > 0,
                        text: l ? l.innerText.replace(/\\s+/g, ' ').trim() : ''}; })
                .filter(o => o.visible)""", self.DATA_INPUT_SELECTOR)

    def _select_data(self, ctx, opt):
        page = ctx.page
        label = page.locator(f'label[for="{opt["id"]}"]').first
        label.scroll_into_view_if_needed()
        label.click()
        page.wait_for_timeout(1500)
        self._monthly_total(ctx, wait_ms=6000)  # let the price update

    def _purchase_shot(self, ctx, u, label, section):
        """Full-width screenshot from the top of the page to the end of the purchase block, 'Change' panels open."""
        page = ctx.page
        # the "extra £ per month with Clubcard" pop-ups cover the option cards
        page.evaluate("document.querySelectorAll('.tooltip-content').forEach(e => e.style.display = 'none')")
        totals = page.evaluate(self._TOTALS_JS)
        self._open_change_panels(ctx, u)
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(800)  # the image column takes a moment to go back to its place
        bottom = page.evaluate(self._AREA_JS)
        width = (page.viewport_size or {"width": 1440})["width"]
        if bottom:
            # the bars that follow the scroll would sit on top of the content, so hide them
            page.evaluate(self._HIDE_FIXED_JS)
            page.wait_for_timeout(300)
            ctx.shot(label, section, url=u["url"], clip={"x": 0, "y": 0, "width": width, "height": bottom})
            page.evaluate(self._SHOW_FIXED_JS)
        else:
            ctx.shot(label, section, full_page=False, url=u["url"])
        return totals

    def _product_variants(self, ctx, u):
        options = self._data_options(ctx)
        if not options:
            ctx.log(f"{u['name']}: no 'Choose your data' options found on this product page", "WARNING")
            return
        ctx.log(f"{u['name']}: stepping through {len(options)} data options")
        for opt in options:
            ctx.check_cancel()
            data = re.split(r"\s+data\b", opt["text"], 1)[0].strip() or opt["text"]
            try:
                self._select_data(ctx, opt)
                totals = self._purchase_shot(ctx, u, f"{u['name']} {data}", "products")
                ctx.log(f"{u['name']} / {data}: monthly total £{totals['monthly']}, upfront £{totals['upfront']}, "
                        f"contract {totals['contract']} months")
            except Exception as exc:  # one bad option must not stop the others
                if exc.__class__.__name__ in ("RunCancelled", "SiteUnavailable"):
                    raise
                ctx.record_error(f"{u['name']} {data}", "products", exc, url=u["url"])
        self._upfront_for_offers(ctx, u)

    def _upfront_for_offers(self, ctx, u):
        """Step through the Upfront cost options for every data option with a Clubcard Price (else for Unlimited)."""
        page = ctx.page
        options = self._data_options(ctx)
        offers = [o for o in options if "clubcard price" in o["text"].lower()]
        if not offers:
            # no offer price on this page: use the Unlimited data option instead
            unlimited = [o for o in options if o["text"].lower().startswith("unlimited")]
            offers = unlimited[:1] or options[-1:]
            if not offers:
                ctx.log(f"{u['name']}: no data options; upfront cost options not stepped through", "WARNING")
                return
            ctx.log(f"{u['name']}: no data option with a Clubcard Price; using '{offers[0]['text'][:20]}' for the upfront cost options")
        for opt in offers:
            data = re.split(r"\s+data\b", opt["text"], 1)[0].strip() or opt["text"]
            try:
                self._select_data(ctx, opt)
                self._open_change_panels(ctx, u)
                inputs = page.locator(self.UPFRONT_INPUT_SELECTOR)
                ids = [inputs.nth(i).get_attribute("id") for i in range(inputs.count())]
                ctx.log(f"{u['name']} / {data}: stepping through {len(ids)} upfront cost options")
                for uid in ids:
                    ctx.check_cancel()
                    lab = page.locator(f'label[for="{uid}"]').first
                    if not lab.is_visible():
                        continue
                    name = " ".join(lab.inner_text().split()).split(" Clubcard")[0] or uid
                    try:
                        lab.scroll_into_view_if_needed()
                        lab.click()
                        page.wait_for_timeout(1500)
                        self._monthly_total(ctx, wait_ms=6000)
                        self._purchase_shot(ctx, u, f"{u['name']} {data} upfront {name}", "upfront")
                    except Exception as exc:
                        if exc.__class__.__name__ in ("RunCancelled", "SiteUnavailable"):
                            raise
                        ctx.record_error(f"{u['name']} {data} upfront {name}", "upfront", exc, url=u["url"])
                # back to the first (lowest) upfront option so the next data option starts clean
                if ids:
                    page.locator(f'label[for="{ids[0]}"]').first.click()
                    page.wait_for_timeout(1000)
            except Exception as exc:
                if exc.__class__.__name__ in ("RunCancelled", "SiteUnavailable"):
                    raise
                ctx.record_error(f"{u['name']} {data} upfront", "upfront", exc, url=u["url"])

    # ---- full checks ------------------------------------------------------
    CONTRACT_INPUT_SELECTOR = 'input[name="dynamic_bundle_option[tm_tenure]"]'

    def _visible_choices(self, ctx, selector):
        """(input id, label text) of the options of one 'Change' panel that are on screen."""
        self._open_change_panels(ctx, ctx.current_product)
        inputs = ctx.page.locator(selector)
        choices = []
        for i in range(inputs.count()):
            uid = inputs.nth(i).get_attribute("id")
            lab = ctx.page.locator(f'label[for="{uid}"]').first
            if lab.count() and lab.is_visible():
                choices.append((uid, " ".join(lab.inner_text().split())))
        return choices

    def _choose(self, ctx, uid):
        self._open_change_panels(ctx, ctx.current_product)
        lab = ctx.page.locator(f'label[for="{uid}"]').first
        lab.scroll_into_view_if_needed()
        lab.click()
        ctx.page.wait_for_timeout(1500)
        self._monthly_total(ctx, wait_ms=6000)

    def _product_full_checks(self, ctx, u):
        """Price screenshots for every contract length on the page; "Full price" upfront is never taken.

        The other lengths are all done first, then 24, 36, 48 ... together.
        24 months: every data option at the first upfront cost (£0), then every upfront cost for the
        data options with a Clubcard Price (if none has one, for Unlimited).
        36, 48 ... months: only the second part of 24 months.
        Other lengths (12, 18, 30, 42 ...): every upfront cost for the first data option.
        """
        ctx.current_product = u
        if not self._data_options(ctx):
            ctx.log(f"{u['name']}: no 'Choose your data' options; full checks skipped", "WARNING")
            return
        try:
            lengths = []
            for uid, text in self._visible_choices(ctx, self.CONTRACT_INPUT_SELECTOR):
                m = re.search(r"-(\d+)-tm_tenure$", uid) or re.search(r"(\d+)\s*month", text, re.I)
                if m:
                    lengths.append((int(m.group(1)), uid))
                else:
                    ctx.log(f"{u['name']}: contract length '{text}' not understood; skipped", "WARNING")
            if not lengths:
                raise RuntimeError("no contract length was found on the page")
        except Exception as exc:
            if exc.__class__.__name__ in ("RunCancelled", "SiteUnavailable"):
                raise
            ctx.record_error(f"{u['name']} contract lengths", "contract", exc, url=u["url"])
            return
        # 12, 18, 30, 42 ... first, then 24, 36, 48 ...
        lengths.sort(key=lambda x: (x[0] >= 24 and x[0] % 12 == 0, x[0]))
        ctx.log(f"{u['name']}: full checks for contract lengths {', '.join(str(m) for m, _ in lengths)} months")
        for months, length_id in lengths:
            ctx.check_cancel()
            try:
                self._choose(ctx, length_id)
                # read after choosing the length: which options have a Clubcard Price can differ
                options = self._data_options(ctx)
                if months >= 24 and months % 12 == 0:
                    if months == 24:
                        for opt in options:
                            self._contract_shots(ctx, u, months, length_id, opt, first_upfront_only=True)
                    plans = self._offer_or_unlimited(options)
                else:
                    plans = options[:1]
                for opt in plans:
                    self._contract_shots(ctx, u, months, length_id, opt)
            except Exception as exc:  # one bad contract length must not stop the others
                if exc.__class__.__name__ in ("RunCancelled", "SiteUnavailable"):
                    raise
                ctx.record_error(f"{u['name']} {months} months", "contract", exc, url=u["url"])

    @staticmethod
    def _offer_or_unlimited(options):
        """The data options with a Clubcard Price; without any, Unlimited (else the last option)."""
        offers = [o for o in options if "clubcard price" in o["text"].lower()]
        unlimited = [o for o in options if o["text"].lower().startswith("unlimited")]
        return offers or unlimited[:1] or options[-1:]

    def _contract_shots(self, ctx, u, months, length_id, opt, first_upfront_only=False):
        """One data option at one contract length: a screenshot per upfront cost, "Full price" left out."""
        data = re.split(r"\s+data\b", opt["text"], 1)[0].strip() or opt["text"]
        step = f"{u['name']} {data} {months} months"
        try:
            self._select_data(ctx, opt)
            self._choose(ctx, length_id)
            upfronts = [(uid, text.split(" Clubcard")[0] or uid) for uid, text
                        in self._visible_choices(ctx, self.UPFRONT_INPUT_SELECTOR)
                        if "full price" not in text.lower()]
            if not upfronts:
                raise RuntimeError("no upfront cost options were found")
        except Exception as exc:  # one bad data option must not stop the others
            if exc.__class__.__name__ in ("RunCancelled", "SiteUnavailable"):
                raise
            ctx.record_error(step, "contract", exc, url=u["url"])
            return
        for uid, name in upfronts[:1] if first_upfront_only else upfronts:
            ctx.check_cancel()
            label = f"{step} upfront {name}"
            try:
                self._choose(ctx, uid)
                totals = self._purchase_shot(ctx, u, label, "contract")
                ctx.log(f"{label}: monthly total £{totals['monthly']}, "
                        f"upfront £{totals['upfront']}, contract {totals['contract']} months")
            except Exception as exc:
                if exc.__class__.__name__ in ("RunCancelled", "SiteUnavailable"):
                    raise
                ctx.record_error(label, "contract", exc, url=u["url"])

    # ---- add to basket journey -------------------------------------------
    MODAL_SELECTOR = "aside.modal-popup._show"

    def _joining_shot(self, ctx, u, label):
        """"Are you joining or already with us?" looks the same every time: one screenshot per run."""
        if getattr(ctx, "joining_shot_taken", False):
            return
        ctx.only_once = "joining popup"  # with several browsers, only the first in list order is kept
        try:
            self._modal_shot(ctx, u, label)
        finally:
            ctx.only_once = None
        ctx.joining_shot_taken = True

    def _modal_shot(self, ctx, u, label, section="basket"):
        """Screenshot of the pop-up on the page; the window is made as tall as the pop-up's text if needed."""
        if hasattr(self, "_basket_taken") and not self._once(label):
            ctx.log(f"{label}: already captured on an earlier try; not repeated")
            return
        page = ctx.page
        base = page.viewport_size or {"width": 1440, "height": 900}
        page.wait_for_timeout(600)
        try:
            need = page.evaluate(
                "s => { const m = document.querySelector(s); if (!m) return 0;"
                " return Math.max(...[m, ...m.querySelectorAll('*')].map(e => e.scrollHeight)); }", self.MODAL_SELECTOR)
            if need and need > base["height"]:
                page.set_viewport_size({"width": base["width"], "height": min(int(need) + 60, 3500)})
                page.wait_for_timeout(600)
            ctx.shot(label, section, full_page=False, url=page.url)
        finally:
            page.set_viewport_size(base)

    def _wait_visible(self, locator, timeout_ms):
        """The first VISIBLE match once there is one (the page keeps hidden copies of many buttons), else None."""
        shown = locator.locator("visible=true").first
        try:
            shown.wait_for(state="visible", timeout=timeout_ms)
            return shown
        except Exception:
            return None

    BASKET_ATTEMPTS = 3

    def _product_basket(self, ctx, u):
        """The add-to-basket journey, tried up to BASKET_ATTEMPTS times; a retry starts again from the product page."""
        name = u["name"]
        self._basket_taken = set()  # screenshots already taken, so a retry does not repeat them
        for attempt in range(1, self.BASKET_ATTEMPTS + 1):
            last = attempt == self.BASKET_ATTEMPTS
            try:
                if attempt > 1:
                    self._restart_for_basket(ctx, u)
                self._basket_journey(ctx, u, strict=not last)
                break
            except Exception as exc:
                if exc.__class__.__name__ in ("RunCancelled", "SiteUnavailable"):
                    raise
                msg = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
                if last:
                    ctx.record_error(f"{name} basket", "basket", exc, url=u["url"])
                else:
                    ctx.log(f"{name}: the basket journey failed ({msg}); trying again from the product page "
                            f"({attempt}/{self.BASKET_ATTEMPTS - 1})", "WARNING")
        self._clear_basket(ctx, u)

    def _restart_for_basket(self, ctx, u):
        """Empty basket, product page reloaded with the fixed choices applied (no new screenshots)."""
        self._clear_basket(ctx, u)
        for _ in range(4):
            status = ctx.goto(u["url"])
            if status >= 400:
                continue
            self._product_prepare(ctx, u, overview=False)
            if self._product_ready(ctx):
                return
            ctx.log(f"{u['name']}: the prices did not load; reloading the product page", "WARNING")

    def _once(self, label):
        """True the first time a screenshot label is used in this journey."""
        if label in self._basket_taken:
            return False
        self._basket_taken.add(label)
        return True

    def _basket_journey(self, ctx, u, strict):
        """Choose the Clubcard-priced data (else Unlimited), £0 upfront, 36 months; add to basket and walk the pop-ups."""
        page = ctx.page
        name = u["name"]
        options = self._data_options(ctx)
        if not options:
            ctx.log(f"{name}: no data options; basket step skipped", "WARNING")
            return
        club = [o for o in options if "clubcard price" in o["text"].lower()]
        unl = [o for o in options if o["text"].lower().startswith("unlimited")]
        opt = (club or unl or options[-1:])[0]
        ctx.log(f"{name}: basket journey with '{opt['text'][:22]}' ({'Clubcard Price' if club else 'no Clubcard Price, Unlimited'}), "
                f"£0 upfront, 36 months")
        self._select_data(ctx, opt)
        self._open_change_panels(ctx, u)
        for sel in ('label[for="tm_puf_0"]', 'label[for="bundle-option-36-tm_tenure"]'):
            lab = page.locator(sel).first
            if lab.count() and lab.is_visible():
                lab.scroll_into_view_if_needed()
                lab.click()
                page.wait_for_timeout(1200)
        self._monthly_total(ctx, wait_ms=6000)
        # the choice that is about to go into the basket
        label0 = f"{name} basket 0 selected before adding"
        if self._once(label0):
            self._purchase_shot(ctx, u, label0, "basket")
        btn = page.locator("#product-addtocart-button")
        btn.scroll_into_view_if_needed()
        btn.click()
        self._basket_popups(ctx, u, strict)

    def _clear_basket(self, ctx, u):
        """Empty the basket (no screenshots) so the next product starts from an empty one."""
        page = ctx.page
        name = u["name"]
        try:
            if "/checkout/cart" not in page.url:
                page.goto("https://www.tescomobile.com/checkout/cart/", wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(4000)
            for _ in range(5):  # one item per product, but be sure
                remove = page.locator("a.remove-modal-btn").locator("visible=true").first
                if not self._wait_visible(page.locator("a.remove-modal-btn"), 8000):
                    break
                # the family perk pop-up cannot be closed and covers the remove buttons
                page.evaluate("""() => { if (document.querySelector('aside.percs-modal._show')) {
                    document.querySelectorAll('aside.percs-modal, .modals-overlay').forEach(e => e.remove());
                    document.body.classList.remove('_has-modal'); } }""")
                remove.click(timeout=8000)
                page.wait_for_timeout(1500)
                confirm = self._wait_visible(
                    page.locator(self.MODAL_SELECTOR).locator("button, input[type=button], input[type=submit], a.action")
                    .filter(has_text=re.compile(r"remove|yes|delete|confirm", re.I)), 6000)
                if confirm:
                    confirm.click()
                page.wait_for_timeout(2500)
            left = page.locator("a.remove-modal-btn").locator("visible=true").count()
            ctx.log(f"{name}: basket emptied" if not left else f"{name}: {left} item(s) still in the basket", 
                    "INFO" if not left else "WARNING")
        except Exception as exc:
            ctx.log(f"{name}: could not empty the basket through the page: {str(exc).splitlines()[0]}", "WARNING")
        finally:
            # whatever happened above, forget the session so the next product gets a new basket
            try:
                page.context.clear_cookies()
                page.goto("about:blank")
                page.evaluate("() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }")
            except Exception:
                pass

    def _basket_popups(self, ctx, u, strict=False):
        page = ctx.page
        name = u["name"]
        modal = page.locator(self.MODAL_SELECTOR)

        # 1. "Are you joining or already with us?" (does not always appear)
        new_cust = self._wait_visible(modal.get_by_role("button", name="New customer"), 12000)
        if new_cust:
            self._joining_shot(ctx, u, f"{name} basket 1 joining or existing customer")
            new_cust.click()
            page.wait_for_timeout(1500)

        # 2. Clubcard membership pop-up
        yes = self._wait_visible(modal.get_by_role("button", name=re.compile(r"^Yes, pay")), 15000)
        if yes:
            self._modal_shot(ctx, u, f"{name} basket 2 clubcard membership")
            yes.click()
        else:
            ctx.log(f"{name}: no Clubcard membership pop-up appeared")
            # without it the page should go straight to the basket; if it does not, Add to basket did not work
            if "/checkout/cart" not in page.url:
                try:
                    page.wait_for_url("**/checkout/cart/**", timeout=8000)
                except Exception:
                    raise RuntimeError("Add to basket did not lead to the Clubcard pop-up or the basket page")

        # 3. the basket page opens with the insurance pop-up (it loads slowly)
        page.wait_for_url("**/checkout/cart/**", timeout=40000)
        dont_need = self._wait_visible(modal.locator('input[value="I don\'t need insurance"]'), 45000)
        if dont_need:
            page.wait_for_timeout(1000)
            # only the expanded version is needed: it shows everything the collapsed one does
            more = self._wait_visible(modal.get_by_text("Show more", exact=True), 2000)
            if more:
                more.click()
                page.wait_for_timeout(1000)
                self._modal_shot(ctx, u, f"{name} basket 3 insurance show more")
            else:
                self._modal_shot(ctx, u, f"{name} basket 3 insurance")
            dont_need.click()
            # 4. "Just so you know" pop-up
            cont = self._wait_visible(modal.get_by_text("Continue", exact=True), 15000)
            if cont:
                self._modal_shot(ctx, u, f"{name} basket 4 no insurance warning")
                cont.click()
                page.wait_for_timeout(2000)
            elif strict:
                raise RuntimeError("no 'Continue' pop-up after declining insurance")
            else:
                ctx.log(f"{name}: no 'Continue' pop-up after declining insurance", "WARNING")
        elif strict:
            raise RuntimeError("the insurance pop-up did not appear")
        else:
            ctx.log(f"{name}: the insurance pop-up did not appear", "WARNING")

        # 5. the basket page: open every collapsible box, then the full page
        try:
            page.locator(self.MODAL_SELECTOR).first.wait_for(state="hidden", timeout=5000)
        except Exception:
            pass
        self._open_basket_sections(ctx, u)
        if self._once(f"{name} basket"):
            ctx.shot(f"{name} basket", "basket", full_page=True, url=page.url)

    def _open_basket_sections(self, ctx, u):
        page = ctx.page
        page.wait_for_timeout(2000)
        opened = 0
        for _ in range(3):  # opening one box can reveal another
            toggles = page.locator('.block.collapse [aria-expanded="false"], .block.collapse:not(.active) > .title')
            n = toggles.count()
            clicked = False
            for i in range(n):
                t = toggles.nth(i)
                try:
                    if t.is_visible():
                        t.scroll_into_view_if_needed()
                        t.click(timeout=3000)
                        page.wait_for_timeout(600)
                        opened += 1
                        clicked = True
                except Exception:
                    pass
            if not clicked:
                break
        for txt in ("Show details",):  # the product details are open by default; open them if not
            link = page.get_by_text(txt, exact=True).locator("visible=true")
            for _ in range(link.count()):  # one per item; a clicked link no longer says "Show details"
                try:
                    link.first.click(timeout=3000)
                    page.wait_for_timeout(500)
                    opened += 1
                except Exception:
                    break
        ctx.log(f"{u['name']}: opened {opened} collapsible sections on the basket page")
