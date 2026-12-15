"""SimpliSafe UK (https://simplisafe.co.uk/).

One part per URL, so several browsers can work at the same time. Every page gets: the top banner (what
a visitor sees first), the whole page, and a picture of every tab of every tabbed section.
"""
from ..base import BaseProvider, RunCancelled
from . import pages


class SimpliSafeProvider(BaseProvider):
    key = "simplisafe"
    sections = ["urls"]
    product_options = False      # no accordion / slider / check type columns
    campaign_label = "Text of the Promotion column of that CSV (the same for every product)"
    own_browser = True           # the run may use the person's own Chrome (setting "own_browser_url")
    product_export = True        # the "Export product details to CSV" setting (the rows come with the sheet format)
    context_options = {"user_agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                      "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36")}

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
            part.weight = 10 if u.get("page_type") in ("collection_products", "cart_items") else 1
            parts.append(part)
        return parts

    def _job(self, ctx, u):
        ctx.log(f"--- {u['name']}: {u['url']}")
        before = ctx.shot_count
        ctx.stitch_tall = True      # long pages: captured in slices and joined
        try:
            if u.get("page_type") == "collection_products":
                pages.shop_page(ctx, u["url"])
            elif u.get("page_type") == "build_page":
                pages.build_page(ctx, u["url"])
            elif u.get("page_type") == "cart_items":
                pages.cart_items(ctx, u["url"])
            else:
                pages.standard_page(ctx, u["url"])
            if ctx.shot_count == before:
                raise RuntimeError("no screenshot was taken on this page")
        except RunCancelled:
            raise
        except Exception as exc:  # one bad page must not stop the others
            ctx.record_error(u["name"], "urls", exc, url=u["url"])
