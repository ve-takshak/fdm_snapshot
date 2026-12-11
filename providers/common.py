"""Generic page capture shared by site providers: homepage, menus, banners, URL list."""
import re

from playwright.sync_api import Error as PWError
from playwright.sync_api import TimeoutError as PWTimeout

from .base import BaseProvider, RunCancelled, SiteUnavailable

ALL_SECTIONS = ["homepage", "menu", "banners", "urls"]


def _norm(url):
    return url.split("#")[0].rstrip("/").lower()


class SiteProvider(BaseProvider):
    """Subclasses set the selectors for their site (and later add their own journeys)."""
    menu_item_selector = ""          # top-level navigation items
    menu_link_selector = ":scope > a"
    carousel_selector = ""           # sliding banners
    carousel_item_selector = ""
    carousel_next_selector = ""
    carousel_pause_selector = ""
    carousel_prev_selector = ""
    carousel_active_class = ""       # class on the slide currently showing
    consent_selector = "#onetrust-accept-btn-handler"
    accordion_header_selector = ""   # the clickable headers of accordions (carry aria-expanded)
    accordion_group_selector = ""    # the element that holds one accordion's items
    filter_toggle_selector = ""      # the "Show filter" control on listing pages
    filter_panel_selector = ""       # the filter panel that appears
    listing_card_selector = ""       # a product card on listing pages; empty = no listing check
    max_accordion_shots = 40         # safety cap on per-section shots for one page

    # ---- run -----------------------------------------------------------
    def run(self, ctx, urls, options):
        for job in self.jobs(urls, options):
            job(ctx)

    def jobs(self, urls, options):
        """The homepage (with its banners and menus), then one part per URL."""
        sections = options.get("sections") or ALL_SECTIONS
        base_url = options["base_url"]
        parts = []

        def part(section, label, fn):
            def job(ctx):
                ctx.consent_selector = self.consent_selector
                self._guard(section, label, ctx, lambda: fn(ctx))
            parts.append(job)

        if "homepage" in sections:
            part("homepage", "Homepage", lambda ctx: self._homepage(ctx, base_url, sections))
        if "urls" in sections:
            todo = [u for u in urls if not ("homepage" in sections and _norm(u["url"]) == _norm(base_url))]
            wanted = [n.strip().lower() for n in options.get("pages") or [] if n.strip()]
            if wanted:
                todo = [u for u in todo if u["name"].lower() in wanted]
            limit = options.get("limit")
            if limit:
                todo = todo[: int(limit)]
            steps = options.get("steps")  # e.g. ["basket"]: redo only those steps of a product page
            for u in todo:
                u = dict(u, steps=steps)
                part("urls", u["name"], lambda ctx, u=u: self._url_page(ctx, u))
        return parts

    def _guard(self, section, label, ctx, fn):
        """Run one step; a failure is recorded and the run moves on."""
        try:
            fn()
        except (RunCancelled, SiteUnavailable):
            raise
        except Exception as exc:
            ctx.record_error(label, section, exc)

    # ---- homepage ------------------------------------------------------
    def _homepage(self, ctx, base_url, sections):
        status = ctx.goto(base_url, settle_ms=4000)
        ctx.log(f"Homepage opened (HTTP {status})")
        self._freeze_carousels(ctx)
        single = self._open_accordions(ctx)
        ctx.shot("homepage", "homepage", full_page=True)
        self._accordion_sections(ctx, "homepage", single)
        if "banners" in sections and ctx.setting_on("capture_banners"):
            self._guard("banners", "homepage banners", ctx, lambda: self._banners(ctx, "homepage"))
        if "menu" in sections and ctx.setting_on("capture_menu"):
            self._guard("menu", "menus", ctx, lambda: self._menus(ctx))

    def _menus(self, ctx):
        page = ctx.page
        page.evaluate("window.scrollTo(0, 0)")
        items = page.locator(self.menu_item_selector)
        count = items.count()
        ctx.log(f"Found {count} top-level menu items")
        for i in range(count):
            item = items.nth(i)
            link = item.locator(self.menu_link_selector).first
            try:
                name = " ".join(link.inner_text(timeout=3000).split()) or f"item {i + 1}"
            except Exception:
                continue
            if not link.is_visible():
                continue
            if item.locator("ul").count() == 0:
                ctx.log(f"Menu '{name}' has no dropdown; skipped")
                continue
            self._guard("menu", name, ctx, lambda item=item, link=link, name=name: self._one_menu(ctx, item, link, name))
        page.mouse.move(5, 600)

    def _one_menu(self, ctx, item, link, name):
        page = ctx.page
        link.hover(timeout=5000)
        sub = item.locator("ul").first
        try:
            sub.wait_for(state="visible", timeout=2500)
        except Exception:
            # hover did not open it (e.g. touch-style menu): try a click
            link.click(timeout=3000, no_wait_after=True)
            sub.wait_for(state="visible", timeout=2500)
        page.wait_for_timeout(500)
        ctx.shot(f"menu {name}", "menu", full_page=False)
        page.mouse.move(5, 600)
        page.wait_for_timeout(300)

    # ---- sliding banners ----------------------------------------------
    def _active_index(self, car):
        return car.locator(self.carousel_item_selector).evaluate_all(
            "(els, cls) => els.findIndex(e => e.classList.contains(cls))", self.carousel_active_class)

    def _freeze_carousels(self, ctx):
        """Stop every visible slider from auto-advancing and put it back on slide 1."""
        if not self.carousel_selector:
            return
        carousels = ctx.page.locator(self.carousel_selector)
        for i in range(carousels.count()):
            car = carousels.nth(i)
            try:
                if not car.is_visible():
                    continue
                pause = car.locator(self.carousel_pause_selector).first
                if pause.is_visible():
                    pause.click(timeout=3000)
                slides = car.locator(self.carousel_item_selector).count()
                prev = car.locator(self.carousel_prev_selector).first
                for _ in range(slides):
                    if self._active_index(car) <= 0:
                        break
                    prev.click(timeout=3000)
                    ctx.page.wait_for_timeout(700)
            except PWError:
                pass

    def _banners(self, ctx, prefix):
        if not self.carousel_selector:
            return
        page = ctx.page
        page.evaluate("window.scrollTo(0, 0)")
        carousels = page.locator(self.carousel_selector)
        n = carousels.count()
        shown = 0
        for i in range(n):
            car = carousels.nth(i)
            if not car.is_visible():
                continue
            shown += 1
            # the slide images load lazily; the carousel box stays collapsed until they do
            car.evaluate(
                "el => new Promise(res => { let n = 0; const t = setInterval(() => {"
                " if (el.getBoundingClientRect().height > 100 || ++n > 40) { clearInterval(t); res(); } }, 200); })")
            slides = car.locator(self.carousel_item_selector).count()
            if slides <= 1:
                ctx.log(f"{prefix}: fixed banner")
                car.scroll_into_view_if_needed(timeout=5000)
                ctx.shot(f"{prefix} banner {shown}", "banners", locator=car)
                continue
            ctx.log(f"{prefix}: sliding banner with {slides} slides")
            car.scroll_into_view_if_needed(timeout=5000)
            nxt = car.locator(self.carousel_next_selector).first
            for s in range(slides):
                ctx.shot(f"{prefix} banner {shown} slide {s + 1}", "banners", locator=car)
                if s < slides - 1:
                    nxt.click(timeout=3000)
                    page.wait_for_timeout(900)

    # ---- URL list ------------------------------------------------------
    def _url_page(self, ctx, u):
        if u.get("page_type") == "sim_only":
            self._sim_only_page(ctx, u)  # has its own flow
            return
        if u.get("page_type") == "payg":
            self._payg_page(ctx, u)  # has its own flow
            return
        is_product = u.get("page_type") == "product"
        steps = u.get("steps")
        want = lambda step: not steps or step in steps  # noqa: E731 - steps: page, offers, prices, full, basket
        max_attempts = 5
        for attempt in range(1, max_attempts + 1):
            status = ctx.goto(u["url"])
            if status >= 400:
                raise RuntimeError(f"{u['url']} answered HTTP {status}")
            self._select_tab(ctx, u["url"])
            # A product list that stays empty (grey placeholders) is a failed load, not a slow one:
            # waiting longer does not help, loading the page again does.
            if self._listing_loaded(ctx) is False:
                if attempt < max_attempts:
                    ctx.log(f"{u['name']}: the product list did not load; reloading the page ({attempt}/{max_attempts - 1})", "WARNING")
                    continue
                ctx.log(f"{u['name']}: the product list did not load even after {max_attempts - 1} reloads; capturing the page as it is", "WARNING")
            single = False
            filter_state = None
            if want("page"):
                self._freeze_carousels(ctx)
                single = self._open_accordions(ctx)
                # The filter stays open so the full-page screenshot includes it. If the page has a filter
                # that will not open, its product list usually failed to load: load the page again.
                filter_state = self._open_filters(ctx)
            ready = True
            if is_product:
                self._product_prepare(ctx, u)
                ready = self._product_ready(ctx)
            if filter_state is not False and ready:
                break
            why = "the filter did not open" if filter_state is False else "the prices did not load"
            if attempt < max_attempts:
                ctx.log(f"{u['name']}: {why} (page not fully loaded); reloading the page", "WARNING")
            else:
                ctx.log(f"{u['name']}: {why} even after reloading; capturing the page as it is", "WARNING")
        if want("page"):
            ctx.shot(u["name"], "urls", full_page=True, url=u["url"])
        if is_product:
            if want("offers"):
                self._product_offers(ctx, u)
            if want("prices") or want("full"):
                # each check type has its own price screenshots; one never includes the other's
                if u.get("check_type") == "full":
                    self._product_full_checks(ctx, u)
                else:
                    self._product_variants(ctx, u)
        if want("page"):
            if ctx.setting_on("capture_banners") and u.get("slider_shots", 1):
                self._banners(ctx, u["name"])
            elif not u.get("slider_shots", 1):
                ctx.log(f"{u['name']}: separate slider/banner shots are switched off for this URL")
            if u.get("accordion_shots", 1):
                self._accordion_sections(ctx, u["name"], single)
            elif single:
                ctx.log(f"{u['name']}: separate accordion shots are switched off for this URL")
        if is_product and want("basket"):
            self._product_basket(ctx, u)  # last: it leaves the product page

    def _select_tab(self, ctx, url):
        """A URL ending in #<tab id> means "this tab of the page": click it.

        The site does not do this itself, so without the click every such URL shows the first tab.
        Other kinds of #anchor are left alone.
        """
        anchor = url.partition("#")[2]
        if not anchor:
            return
        page = ctx.page
        tab = page.locator(f'[role="tab"][id="{anchor}"]')
        try:
            tab.wait_for(state="visible", timeout=8000)
        except PWTimeout:
            if anchor.endswith("-tab"):  # meant to be a tab: better an error than a shot of the wrong one
                raise RuntimeError(f"The tab #{anchor} is not on the page; copy its link again and update the URL")
            return
        # the page's script may not be attached yet, so a click can do nothing
        for _ in range(4):
            tab.click(timeout=4000)
            page.wait_for_timeout(700)
            if tab.get_attribute("aria-selected") == "true":
                ctx.log(f"Opened the '{' '.join(tab.inner_text().split())}' tab")
                return
        raise RuntimeError(f"The tab #{anchor} would not open")

    def _listing_loaded(self, ctx):
        """None if this is not a product listing, True once product cards show, False if they never do."""
        if not self.listing_card_selector or not self.filter_toggle_selector:
            return None
        page = ctx.page
        # listing pages carry the filter button; other pages are not checked
        toggle = page.locator(self.filter_toggle_selector)
        if not toggle.count():
            page.wait_for_timeout(1500)
            if not toggle.count():
                return None
        try:
            page.locator(self.listing_card_selector).first.wait_for(state="visible", timeout=8000)
            return True
        except PWTimeout:
            return False

    # ---- special pages (providers override these) ------------------------
    def _sim_only_page(self, ctx, u):
        """The whole flow for a URL with the page type "SIM only"."""
        raise RuntimeError("This provider has no SIM only flow")

    def _payg_page(self, ctx, u):
        """The whole flow for a URL with the page type "Pay as you go SIM"."""
        raise RuntimeError("This provider has no Pay as you go flow")

    def _product_prepare(self, ctx, u):
        """Apply the fixed choices (pay type, colour, storage ...) before the full-page screenshot."""

    def _product_ready(self, ctx):
        """True when the product page has loaded its prices."""
        return True

    def _product_offers(self, ctx, u):
        """Open each offer under the product image and take a screenshot of its side panel."""

    def _product_basket(self, ctx, u):
        """Add the product to the basket and capture the pop-ups and the basket page."""

    def _product_variants(self, ctx, u):
        """Step through the options of a product page, one screenshot each."""

    def _product_full_checks(self, ctx, u):
        """The price screenshots of a product page whose check type is "Full checks"."""

    # ---- accordions ----------------------------------------------------
    _TAG_JS = """([hSel, gSel]) => {
        document.querySelectorAll('[data-snap-acc],[data-snap-grp]').forEach(e => {
            e.removeAttribute('data-snap-acc'); e.removeAttribute('data-snap-grp'); });
        const heads = [...document.querySelectorAll(hSel)].filter(e =>
            e.getBoundingClientRect().height > 0 && !e.closest('nav, header, footer, .aa-Autocomplete'));
        const groups = new Map();
        heads.forEach(h => {
            const c = h.closest(gSel) || h.parentElement;
            if (!groups.has(c)) { c.setAttribute('data-snap-grp', groups.size); groups.set(c, 0); }
            const gi = c.getAttribute('data-snap-grp'), hi = groups.get(c);
            h.setAttribute('data-snap-acc', gi + '-' + hi);
            groups.set(c, hi + 1);
        });
        return [...groups.values()];
    }"""

    @staticmethod
    def _is_open(head):
        return head.get_attribute("aria-expanded") == "true"

    def _toggle(self, ctx, head, want_open):
        """Click an accordion header until it is open (or closed). Returns True if its state is right."""
        for _ in range(2):
            if self._is_open(head) == want_open:
                return True
            head.evaluate("e => e.scrollIntoView({block: 'center'})")
            ctx.page.wait_for_timeout(150)
            head.click(timeout=4000)
            ctx.page.wait_for_timeout(450)
        return self._is_open(head) == want_open

    def _open_accordions(self, ctx):
        """Expand every accordion on the page, including ones nested inside other accordions.

        Groups where several items can stay open are opened completely. Groups where opening one
        item closes the others ("single" groups) are returned so each item can be shot on its own;
        their first item is left open for the full-page screenshot.
        Inner accordions only appear once their outer item is open, so the page is scanned again
        after each round until nothing new needs opening.
        Returns a list of (group index, number of items) for single groups.
        """
        if not self.accordion_header_selector:
            return []
        page = ctx.page
        single = []
        for round_no in range(1, 6):
            try:
                counts = page.evaluate(self._TAG_JS, [self.accordion_header_selector, self.accordion_group_selector])
            except PWError:
                return []
            if round_no == 1 and counts:
                ctx.log(f"Found {len(counts)} accordion group(s) with {sum(counts)} items")
            single = []
            opened_something = False
            for gi, n in enumerate(counts):
                heads = [page.locator(f'[data-snap-acc="{gi}-{hi}"]') for hi in range(n)]
                try:
                    had_closed = any(not self._is_open(h) for h in heads)
                    is_single = False
                    if n >= 2:
                        # test: open item 1, then item 2; does item 1 close by itself?
                        self._toggle(ctx, heads[0], True)
                        self._toggle(ctx, heads[1], True)
                        is_single = not self._is_open(heads[0])
                    if is_single:
                        for h in heads:
                            if self._is_open(h):
                                self._toggle(ctx, h, False)
                        self._toggle(ctx, heads[0], True)
                        single.append((gi, n))
                        if round_no == 1:
                            ctx.log(f"Accordion group {gi + 1}: opening one closes the others ({n} items)")
                    else:
                        for h in heads:
                            self._toggle(ctx, h, True)
                        opened_something = opened_something or had_closed
                except PWError as exc:
                    ctx.log(f"Accordion group {gi + 1} could not be expanded: {str(exc).splitlines()[0]}", "WARNING")
            if not opened_something:
                break
            ctx.log(f"Accordions opened; checking for nested ones (round {round_no})")
        page.wait_for_timeout(500)
        return single

    def _accordion_sections(self, ctx, label, single):
        """For single-open groups: open each item in turn and shoot that accordion only."""
        taken = 0
        for gi, n in single:
            group = ctx.page.locator(f'[data-snap-grp="{gi}"]').first
            for hi in range(n):
                if taken >= self.max_accordion_shots:
                    ctx.log("Accordion shot limit reached for this page", "WARNING")
                    return
                head = ctx.page.locator(f'[data-snap-acc="{gi}-{hi}"]')
                try:
                    title = " ".join(head.inner_text(timeout=3000).split())[:50] or f"item {hi + 1}"
                    self._toggle(ctx, head, True)
                    group.scroll_into_view_if_needed(timeout=5000)
                    ctx.shot(f"{label} accordion {gi + 1}-{hi + 1} {title}", "accordion", locator=group)
                    taken += 1
                except Exception as exc:
                    if isinstance(exc, (RunCancelled, SiteUnavailable)):
                        raise
                    ctx.record_error(f"{label} accordion {gi + 1}-{hi + 1}", "accordion", exc)

    # ---- filters -------------------------------------------------------
    def _open_filters(self, ctx):
        """Open the "Show filter" panel if the page has one.

        Returns True when it is open, False when the page has a filter that would not open,
        None when the page has no filter.
        """
        if not self.filter_toggle_selector:
            return None
        page = ctx.page
        try:
            toggle = page.locator(self.filter_toggle_selector).first
            if toggle.count() == 0 or not toggle.is_visible():
                return None
            panel = page.locator(self.filter_panel_selector).first
            if not panel.is_visible():
                # The page's script may not be attached yet, so a click can do nothing. Click only
                # while the button still says "Show ..." (a second click on "Close ..." would shut it).
                for attempt in range(1, 5):
                    try:
                        panel.wait_for(state="visible", timeout=1500 if attempt > 1 else 500)
                        break
                    except PWTimeout:
                        pass
                    if "show" in (toggle.inner_text() or "").lower():
                        toggle.evaluate("e => e.scrollIntoView({block: 'center'})")
                        page.wait_for_timeout(300)
                        toggle.click(timeout=4000)
                    page.wait_for_timeout(1500)
                panel.wait_for(state="visible", timeout=4000)
                page.wait_for_timeout(800)
                ctx.log("Opened the filter panel")
            self._expand_filter_options(ctx, panel)
            return True
        except (PWError, PWTimeout) as exc:
            try:
                state = (f"button text={' '.join((page.locator(self.filter_toggle_selector).first.inner_text() or '').split())!r}, "
                         f"panels={page.locator(self.filter_panel_selector).count()}")
            except Exception:
                state = "state unknown"
            ctx.log(f"Filter panel could not be opened ({state}): {str(exc).splitlines()[0]}", "WARNING")
            return False

    def _expand_filter_options(self, ctx, panel):
        """Click every "Show more" inside the filter panel so all options are listed."""
        clicked = 0
        for _ in range(12):
            more = panel.get_by_text(re.compile(r"^\s*show more\s*$", re.I)).locator("visible=true").first
            if more.count() == 0:
                break
            try:
                more.evaluate("e => e.scrollIntoView({block: 'center'})")
                more.click(timeout=3000)
                ctx.page.wait_for_timeout(400)
                clicked += 1
            except (PWError, PWTimeout):
                break
        if clicked:
            ctx.log(f"Expanded {clicked} 'Show more' list(s) in the filter panel")
