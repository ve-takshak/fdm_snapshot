"""Sky (https://www.sky.com/).

One part per URL. Every page gets the whole page with all collapsible sections open; some page types do more.
"""
from ..base import BaseProvider, RunCancelled
from . import pages


class SkyProvider(BaseProvider):
    key = "sky"
    sections = ["urls"]
    product_options = False
    product_export = True        # the "Export product details to CSV" setting
    campaign_label = "Text of the Promotion column of that CSV (the same for every product)"

    def run(self, ctx, urls, options):
        for job in self.jobs(urls, options):
            job(ctx)

    def jobs(self, urls, options):
        if "urls" not in (options.get("sections") or self.sections):
            return []
        wanted = [n.strip().lower() for n in options.get("pages") or [] if n.strip()]
        todo = [u for u in urls if not wanted or u["name"].lower() in wanted]
        if options.get("limit"):
            todo = todo[: int(options["limit"])]
        parts = []
        for u in todo:
            part = lambda ctx, u=u: self._job(ctx, u)
            part.weight = 8 if u.get("page_type") == "tabs_buy" else 1
            parts.append(part)
        return parts

    def _job(self, ctx, u):
        ctx.log(f"--- {u['name']}: {u['url']}")
        before = ctx.shot_count
        ctx.stitch_tall = True      # long pages: captured in slices and joined
        try:
            kind = u.get("page_type")
            if kind == "tabs_buy":
                pages.tabs_buy(ctx, u["url"])
            elif kind == "deals_tab":
                pages.deals_tab(ctx, u["url"])
            else:
                pages.standard_page(ctx, u["url"])
            if ctx.shot_count == before:
                raise RuntimeError("no screenshot was taken on this page")
        except RunCancelled:
            raise
        except Exception as exc:  # one bad page must not stop the others
            ctx.record_error(u["name"], "urls", exc, url=u["url"])
