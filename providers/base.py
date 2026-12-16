"""Shared capture helpers used by every provider."""
import io
import os
import re

from playwright.sync_api import Error as PWError
from playwright.sync_api import TimeoutError as PWTimeout

from PIL import Image
from .urlbar import add_url_bar


class RunCancelled(Exception):
    """Raised inside a run when the user pressed Cancel."""


class SiteUnavailable(Exception):
    """The site is down, blocked, or refusing automated browsers."""


def slugify(text, maxlen=60):
    text = re.sub(r"[^A-Za-z0-9]+", "-", str(text)).strip("-").lower()
    return text[:maxlen] or "page"


# Chrome cannot draw a picture taller than this: past it, a full-page screenshot starts repeating from the top
CHROME_MAX_HEIGHT = 16384
SLICE_HEIGHT = 8000

# large frames from another site, as [left, top, width, height] in page coordinates
FRAMES_JS = """() => [...document.querySelectorAll('iframe')].map(f => {
  const r = f.getBoundingClientRect();
  if (!f.src || new URL(f.src, location.href).origin === location.origin) return null;
  if (r.width < 600 || r.height < 300 || getComputedStyle(f).visibility === 'hidden') return null;
  return [Math.round(r.left + scrollX), Math.round(r.top + scrollY), Math.round(r.width), Math.round(r.height)];
}).filter(Boolean)"""


class CaptureContext:
    """One browser page plus numbering, saving, error handling and cancel checks."""

    def __init__(self, page, out_dir, log, record_shot, is_cancelled, settings, counter=None, gate=None):
        self.page = page
        self.out_dir = out_dir
        self.log = log
        self.record_shot = record_shot
        self.is_cancelled = is_cancelled
        self.settings = settings
        self.seq = 0
        self.counter = counter      # screenshot numbers, shared by all the browsers of a run
        self.gate = gate            # an Event that is set while the run is going; cleared while it is paused
        self.job = 0                # position of the page being captured in the run's list
        self.only_once = None       # set while taking a screenshot that a run needs only one of
        self.stitch_tall = False    # providers with very long pages: capture them in slices and join them
        self.reveal_js = None       # script run just before a full-page picture, after the page was scrolled
        self.paste_frames = False   # fill frames from other sites, which a full-page picture leaves blank
        self.frame_hide_css = ""    # what floats over the page (sticky header) while those frames are captured
        self.report = None          # set by the runner: (part, done, total, text) for the progress bar
        self.subfolder = ""         # screenshots go into this folder of the run (Tapo: one per collection)
        self.site_check = True      # after repeated errors, ask the site whether it is up (off for sites that refuse that)
        self.label_prefix = ""      # put in front of every screenshot's name, e.g. the page it was taken on
        self.shot_count = 0
        self.error_count = 0
        self._consecutive_errors = 0
        self.consent_selector = "#onetrust-accept-btn-handler"
        os.makedirs(out_dir, exist_ok=True)

    # ---- control -------------------------------------------------------
    def check_cancel(self):
        """Called between steps: stops on cancel, and waits here while the run is paused."""
        if self.is_cancelled():
            raise RunCancelled()
        if self.gate is not None and not self.gate.is_set():
            while not self.gate.wait(0.5):
                if self.is_cancelled():
                    raise RunCancelled()

    def progress(self, done, total, text=""):
        """How far the page being captured has got, for pages with many steps."""
        if self.report:
            self.report(self.job, done, total, text)

    def setting_on(self, key, default=True):
        v = self.settings.get(key)
        return default if v is None else str(v) not in ("0", "", "false", "False")

    # ---- navigation ----------------------------------------------------
    def goto(self, url, settle_ms=1500):
        """Open a URL, retrying once on a 5xx response or timeout."""
        last = None
        for attempt in (1, 2):
            self.check_cancel()
            try:
                resp = self.page.goto(url, wait_until="domcontentloaded", timeout=60000)
                status = resp.status if resp else 0
                if status >= 500 and attempt == 1:
                    self.log(f"HTTP {status} for {url}; retrying once", "WARNING")
                    self.page.wait_for_timeout(2000)
                    continue
                self.page.wait_for_timeout(settle_ms)
                self.dismiss_cookies()
                return status
            except (PWTimeout, PWError) as exc:
                last = exc
                if attempt == 1:
                    self.log(f"Navigation problem for {url}: {str(exc).splitlines()[0]}; retrying once", "WARNING")
                    self.page.wait_for_timeout(2000)
        raise last or RuntimeError(f"Could not open {url}")

    def dismiss_cookies(self, wait_ms=400):
        try:
            loc = self.page.locator(self.consent_selector).first
            loc.wait_for(state="visible", timeout=wait_ms)
            loc.click(timeout=2000)
            self.page.wait_for_timeout(500)
            self.log("Dismissed cookie banner")
        except Exception:
            pass

    def prepare_full_page(self):
        """Scroll top-to-bottom so lazy images load, then return to the top."""
        page = self.page
        try:
            height = page.evaluate("document.documentElement.scrollHeight")
            y = 0
            while y < height:
                self.check_cancel()
                page.evaluate(f"window.scrollTo(0, {y})")
                page.wait_for_timeout(350)
                y += 450
                height = page.evaluate("document.documentElement.scrollHeight")
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except PWTimeout:
                pass
            # images that are still downloading would show up blank in the screenshot
            page.wait_for_function(
                "() => [...document.images].every(i => !i.src || i.complete)", timeout=8000)
        except (PWError, PWTimeout):
            pass
        try:
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(600)
        except PWError:
            pass

    # ---- saving --------------------------------------------------------
    def take_seq(self):
        """The number of the next screenshot."""
        self.seq = next(self.counter) if self.counter else self.seq + 1
        return self.seq

    def _full_label(self, label):
        prefix = self.label_prefix
        if not prefix or str(label).lower().startswith(prefix.lower()):
            return label
        return f"{prefix} - {label}"

    def _next_name(self, section, label, error=False):
        self.take_seq()
        tag = "ERROR" if error else section
        name = f"{self.seq:03d}_{tag}_{slugify(label, 110 if self.label_prefix else 60)}.png"
        if self.subfolder:
            os.makedirs(os.path.join(self.out_dir, self.subfolder), exist_ok=True)
            name = f"{self.subfolder}/{name}"
        return name

    def shot(self, label, section, full_page=True, locator=None, url=None, clip=None):
        """Save a screenshot and record it. Returns the filename."""
        self.check_cancel()
        label = self._full_label(label)
        name = self._next_name(section, label)
        path = os.path.join(self.out_dir, name)
        if locator is not None:
            self.page.wait_for_timeout(300)
            locator.screenshot(path=path, timeout=15000)
        elif clip is not None:
            # a full-width slice of the page (x, y, width, height in page coordinates)
            self.page.screenshot(path=path, full_page=full_page, clip=clip, timeout=30000)
        else:
            if full_page:
                self.prepare_full_page()
                if self.reveal_js:
                    self.page.evaluate(self.reveal_js)
                    self.page.wait_for_timeout(500)
            if full_page and self.stitch_tall and self._page_size()[1] > CHROME_MAX_HEIGHT:
                self._stitched_screenshot(path)
            else:
                self.page.screenshot(path=path, full_page=full_page, timeout=30000)
            if full_page and self.paste_frames:
                self._paste_frames(path)
        add_url_bar(path, self.page.url, self.log)
        self.shot_count += 1
        self._consecutive_errors = 0
        self.record_shot(self.seq, name, label, section, url or self.page.url, False)
        self.log(f"Captured {name} ({section})")
        return name

    def _page_size(self):
        return self.page.evaluate("[document.documentElement.clientWidth, document.documentElement.scrollHeight]")

    def _stitched_screenshot(self, path):
        """The whole page as slices short enough for Chrome, pasted one under the other."""
        width, height = self._page_size()
        whole = Image.new("RGB", (width, height), "white")
        top = 0
        while top < height:
            self.check_cancel()
            size = min(SLICE_HEIGHT, height - top)
            while True:
                clip = {"x": 0, "y": top, "width": width, "height": size}
                try:
                    data = self.page.screenshot(full_page=True, clip=clip, timeout=60000)
                    break
                except PWError as exc:
                    # "Clipped area is either empty or outside the resulting image": the page ends sooner
                    if "clipped area" not in str(exc).lower() or size <= 100:
                        if "clipped area" in str(exc).lower():
                            data = None        # nothing more of the page to take
                            break
                        raise
                    size //= 2
            if data is None:
                height = top
                break
            with Image.open(io.BytesIO(data)) as part:
                whole.paste(part, (0, top))
            top += size
        # while the pictures were taken the page may have got shorter (its layout changes under the camera):
        # what lies beyond its real end is only blank padding
        try:
            height = min(height, self._page_size()[1])
        except PWError:
            pass
        whole.crop((0, 0, width, max(height, 1))).save(path)

    def _paste_frames(self, path):
        """Chrome draws a frame from another site only where it is on screen, so a full-page picture has a
        blank space there. Scroll through each such frame and paste what is seen into the picture."""
        page = self.page
        frames = page.evaluate(FRAMES_JS)
        if not frames:
            return
        style = page.add_style_tag(content=self.frame_hide_css) if self.frame_hide_css else None
        try:
            with Image.open(path) as picture:
                whole = picture.convert("RGB")
            for left, top, width, height in frames:
                y, bottom = top, top + height
                while y < bottom:
                    self.check_cancel()
                    scrolled = page.evaluate(f"window.scrollTo(0, {y}), Math.round(window.scrollY)")
                    page.wait_for_timeout(500)
                    with Image.open(io.BytesIO(page.screenshot(timeout=30000))) as seen:
                        end = min(bottom, scrolled + seen.height)
                        if end <= y:
                            break
                        whole.paste(seen.crop((left, y - scrolled, left + width, end - scrolled)), (left, y))
                    y = end
            whole.save(path)
        finally:
            if style:
                style.evaluate("e => e.remove()")
            page.evaluate("window.scrollTo(0, 0)")

    def record_error(self, label, section, exc, url=None, image=True):
        """Log a failure, keep a screenshot of what the browser showed, count it.

        With image=False the failure is recorded (so it can be retried) with an empty filename.
        Cancelling the run is not a failure: it is passed on, so the run stops without errors.
        """
        if isinstance(exc, RunCancelled):
            raise exc
        label = self._full_label(label)
        self.error_count += 1
        self._consecutive_errors += 1
        msg = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
        self.log(f"{section} / {label} failed: {msg}", "ERROR")
        try:
            name = ""
            if image:
                name = self._next_name(section, label, error=True)
                path = os.path.join(self.out_dir, name)
                self.page.screenshot(path=path, timeout=10000)
                add_url_bar(path, self.page.url, self.log)
            else:
                self.take_seq()
            self.record_shot(self.seq, name, label, section, url or self.page.url, True)
        except Exception:
            pass
        if self._consecutive_errors >= 5 and self.site_check:
            self.check_site_available()
            self._consecutive_errors = 0

    def check_site_available(self, url=None):
        """Raise SiteUnavailable if the site answers with an error or not at all."""
        target = url or self.page.url
        try:
            resp = self.page.request.get(target, timeout=20000)
            if resp.status >= 500 or resp.status in (401, 403, 429, 451):
                raise SiteUnavailable(f"{target} answered HTTP {resp.status}")
        except SiteUnavailable:
            raise
        except Exception as exc:
            raise SiteUnavailable(f"{target} not reachable: {str(exc).splitlines()[0]}")


class BaseProvider:
    """Every provider has a key and a run() that captures into a CaptureContext."""
    key = ""
    context_options = {}     # extra settings for the browser, e.g. a user agent
    sections = None          # the "Start a capture" choices; None = all of them
    product_options = True   # the Accordion, Slider, Check type, Colour and Storage columns
    sheet_lookup = False     # the run's products sheet can be compared with an older one (see providers/tapo)
    site_check = True        # ask the site whether it is up, without a browser page (False for sites that refuse that)

    consent_selector = "#onetrust-accept-btn-handler"

    def jobs(self, urls, options):
        """The run as an ordered list of parts, each a function of a CaptureContext.

        Parts must not depend on each other: with several browsers they run at the same time.
        A provider that does not split its run gets one part, so it uses one browser.
        """
        return [lambda ctx: self.run(ctx, urls, options)]

    def run(self, ctx, urls, options):
        """The whole run in one browser, part after part."""
        raise NotImplementedError
