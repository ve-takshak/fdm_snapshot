"""Offline checks: seeding, URL editing and routes. Run: .venv\\Scripts\\python -m unittest discover tests"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db  # noqa: E402

REPO_CONFIG = db.CONFIG_DIR


def config_of(key):
    with open(os.path.join(REPO_CONFIG, "providers", f"{key}.json"), encoding="utf-8") as f:
        return json.load(f)


def urls_of(key):
    """(page name, URL, page type) of every URL in the provider's config file."""
    return [(u["name"], u["url"], u["page_type"]) for g in config_of(key)["groups"] for u in g["urls"]]


class BasicsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        db.DATA_DIR = cls.tmp
        db.DB_PATH = os.path.join(cls.tmp, "test.db")
        db.SCREENSHOT_DIR = os.path.join(cls.tmp, "shots")
        db.CONFIG_DIR = os.path.join(cls.tmp, "config")  # a copy: tests save URLs and settings
        shutil.copytree(REPO_CONFIG, db.CONFIG_DIR)
        db.init_db()
        import app as app_module
        cls.client = app_module.app.test_client()

    def test_tesco_is_seeded_with_urls(self):
        with db.get_db() as conn:
            p = conn.execute("SELECT * FROM providers WHERE key='tesco'").fetchone()
            urls = db.get_urls(conn, p["id"], profile="gpc")
        self.assertEqual(p["base_url"], "https://www.tescomobile.com/")
        self.assertTrue(urls)
        self.assertEqual(len(urls), len(urls_of("tesco")))
        self.assertTrue(all(u["url"].startswith("https://") for u in urls))

    def test_urls_and_settings_live_in_config_files(self):
        path = os.path.join(db.CONFIG_DIR, "providers", "sky.json")
        with open(path, encoding="utf-8") as f:
            original = json.load(f)

        def write(data):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)

        def read():
            with open(path, encoding="utf-8") as f:
                return json.load(f)

        data = {"name": "ZZ", "base_url": "https://zz.test/", "settings": {"headless": "0"},
                "groups": [{"name": "General", "enabled": True,
                            "urls": [{"name": "Home", "url": "https://zz.test/", "page_type": "standard"}]}]}
        form = {"action": "save_settings", "name": "ZZ", "base_url": "https://zz.test/", "retention_days": "7"}
        write(data)
        try:
            # a changed file is loaded when the app starts
            db.init_db()
            with db.get_db() as conn:
                pid = conn.execute("SELECT id FROM providers WHERE key='sky'").fetchone()["id"]
                self.assertEqual(db.get_settings(conn, pid)["headless"], "0")
                self.assertEqual([u["url"] for u in db.get_urls(conn, pid)], ["https://zz.test/"])
                gid = conn.execute("SELECT id FROM url_groups WHERE provider_id=?", (pid,)).fetchone()["id"]
                uid = db.get_urls(conn, pid)[0]["id"]
            # saving the URL list in the app writes the file
            row = {"id": uid, "name": "Home renamed", "url": "https://zz.test/", "enabled": True,
                   "accordion": True, "slider": True, "page_type": "standard"}
            reply = self.client.post("/provider/sky/urls/save",
                                     json={"groups": [{"id": gid, "name": "General", "enabled": True, "rows": [row]}]})
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(read()["groups"][0]["urls"][0]["name"], "Home renamed")
            # so does saving the settings
            self.client.post("/provider/sky", data=form)
            self.assertEqual(read()["settings"]["retention_days"], "7")
            # the file changes under the open app (a git pull): a save must not write over it
            pulled = read()
            pulled["groups"][0]["urls"].append({"name": "Pulled", "url": "https://zz.test/p", "page_type": "standard"})
            write(pulled)
            self.client.post("/provider/sky", data=dict(form, retention_days="9"))
            self.assertEqual(read(), pulled)
            with db.get_db() as conn:
                self.assertEqual([u["name"] for u in db.get_urls(conn, pid)], ["Home renamed", "Pulled"])
            # after that, saving works again
            self.client.post("/provider/sky", data=dict(form, retention_days="9"))
            self.assertEqual(read()["settings"]["retention_days"], "9")
            # a file with a merge conflict in it is neither loaded nor written over
            broken = "<<<<<<< HEAD\n{}\n=======\n"
            with open(path, "w", encoding="utf-8") as f:
                f.write(broken)
            self.client.post("/provider/sky", data=dict(form, retention_days="3"))
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), broken)
            with db.get_db() as conn:
                self.assertEqual(db.get_settings(conn, pid)["retention_days"], "9")
                self.assertEqual(len(db.get_urls(conn, pid)), 2)
        finally:
            write(original)
            db.init_db()

    def test_check_for_updates(self):
        import subprocess
        import updater
        root = tempfile.mkdtemp(dir=self.tmp)
        remote, author, user = (os.path.join(root, n) for n in ("remote.git", "author", "user"))

        def git(folder, *args):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.test", "-c", "commit.gpgsign=false",
                            *args], cwd=folder, check=True, capture_output=True)

        def publish(text):
            with open(os.path.join(author, "a.txt"), "w") as f:
                f.write(text)
            git(author, "add", "a.txt")
            git(author, "commit", "-m", text)
            git(author, "push", "origin", "main")

        def read():
            with open(os.path.join(user, "a.txt")) as f:
                return f.read()

        git(root, "init", "--bare", "-b", "main", remote)
        git(root, "clone", remote, author)
        git(author, "checkout", "-B", "main")
        publish("one")
        git(root, "clone", remote, user)
        self.assertEqual(updater.update(user), "Already up to date.")
        publish("two")
        self.assertIn("Updated (1 new commit)", updater.update(user))
        self.assertEqual(read(), "two")
        # an uncommitted edit to a file the update changes is left alone
        with open(os.path.join(user, "a.txt"), "w") as f:
            f.write("mine")
        publish("three")
        with self.assertRaisesRegex(updater.UpdateError, "a.txt"):
            updater.update(user)
        self.assertEqual(read(), "mine")
        git(user, "checkout", "-b", "other")
        with self.assertRaisesRegex(updater.UpdateError, "branch"):
            updater.update(user)

    def test_no_address_or_postcode_tables(self):
        with db.get_db() as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertFalse({"addresses", "postcodes"} & tables)

    def test_run_can_be_named_and_renamed(self):
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()["id"]
            run_id = conn.execute("INSERT INTO runs (provider_id, started_at, status, folder) VALUES (?,?,?,?)",
                                  (pid, db.utcnow(), "done", "x/tesco")).lastrowid
        try:
            self.client.post(f"/runs/{run_id}/rename", data={"run_name": "  iPhone 17   check "})
            for path in (f"/runs/{run_id}", "/runs", "/", "/provider/tesco"):
                self.assertIn("iPhone 17 check", self.client.get(path).get_data(as_text=True), path)
        finally:
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))

    def test_browsers_per_run_setting(self):
        with db.get_db() as conn:
            self.assertEqual(db.get_browser_count(conn), 2)  # default
        page = self.client.get("/settings").get_data(as_text=True)
        self.assertIn("Browsers per run", page)
        self.assertIn('href="/settings"', self.client.get("/").get_data(as_text=True))
        try:
            for sent, saved in (("4", 4), ("1", 1), ("5", 5), ("0", 1), ("99", 5), ("abc", 2)):
                self.client.post("/settings", data={"browsers": sent})
                with db.get_db() as conn:
                    self.assertEqual(db.get_browser_count(conn), saved, sent)
        finally:
            with db.get_db() as conn:
                conn.execute("DELETE FROM app_settings")

    def test_start_form_can_override_browsers_for_one_run(self):
        import runner
        seen = []
        real = runner.start_run
        runner.start_run = lambda pid, options=None, name="": seen.append(options) or 1
        try:
            page = self.client.get("/provider/vodafone").get_data(as_text=True)
            self.assertIn('name="browsers"', page)
            self.assertIn("Default (2)", page)
            for key in ("tesco", "ee", "vodafone"):
                for sent, expect in (("", None), ("4", 4), ("99", 5), ("0", 1)):
                    seen.clear()
                    self.client.post("/start", data={"provider": key, "sec_urls": "1", "sec_products": "1",
                                                     "sec_homepage": "1", "browsers": sent})
                    self.assertTrue(seen, (key, sent))
                    self.assertEqual(seen[0].get("browsers"), expect, (key, sent))
            with db.get_db() as conn:
                self.assertEqual(db.get_browser_count(conn), 2)  # Settings value untouched
        finally:
            runner.start_run = real

    def test_numbers_stay_in_list_order_while_browsers_work(self):
        import runner
        conn = db.connect()
        try:
            conn.execute("INSERT INTO runs (provider_id, started_at, status, folder, options, run_date, pid) "
                         "VALUES (1,'x','running','t/x','{}','2026-01-01',0)")
            run_id = conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
            taken = []
            # page 1 is slow: browser B finishes pages 2 and 3 first
            for job in (1, 2, 1, 0, 0, 2):
                cur = conn.execute("INSERT INTO screenshots (run_id, seq, filename, created_at) VALUES (?,?,?,'x')",
                                   (run_id, len(taken) + 1, f"{len(taken)+1:03d}_a.png"))
                taken.append((job, cur.lastrowid, None))
                runner._number_live(conn, taken, 0)
            rows = conn.execute("SELECT id, seq FROM screenshots WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
            order = [next(t[0] for t in taken if t[1] == r["id"]) for r in rows]
            self.assertEqual(order, [0, 0, 1, 1, 2, 2])
            self.assertEqual([r["seq"] for r in rows], [1, 2, 3, 4, 5, 6])
        finally:
            conn.execute("DELETE FROM runs WHERE id=?", (run_id,))
            conn.commit()
            conn.close()

    def test_tapo_is_a_separate_provider(self):
        from providers import get_provider
        page = self.client.get("/provider/tapo").get_data(as_text=True)
        self.assertIn("https://uk.store.tapo.com/pages/offers", page)
        self.assertEqual(list(db.page_types("tapo")), ["standard", "collection", "collection_products"])
        urls = [{"name": "Homepage", "url": "https://uk.store.tapo.com/", "page_type": "standard"},
                {"name": "Offers", "url": "https://uk.store.tapo.com/pages/offers", "page_type": "standard"}]
        self.assertEqual(len(get_provider("tapo").jobs(urls, {})), 2)
        self.assertEqual(len(get_provider("tapo").jobs(urls, {"pages": ["offers"]})), 1)

    def test_simplisafe_is_a_separate_provider(self):
        from providers import get_provider
        page = self.client.get("/provider/simplisafe").get_data(as_text=True)
        self.assertIn("https://simplisafe.co.uk/", page)
        self.assertEqual(list(db.page_types("simplisafe")), ["standard", "collection_products", "cart_items", "build_page"])
        urls = [{"name": "Homepage", "url": "https://simplisafe.co.uk/", "page_type": "standard"},
                {"name": "Other", "url": "https://simplisafe.co.uk/other", "page_type": "standard"}]
        urls[1]["page_type"] = "collection_products"
        self.assertEqual(len(get_provider("simplisafe").jobs(urls, {})), 2)
        self.assertEqual(len(get_provider("simplisafe").jobs(urls, {"pages": ["other"]})), 1)

    def test_arlo_is_a_separate_provider(self):
        from providers import get_provider
        page = self.client.get("/provider/arlo").get_data(as_text=True)
        listed = {url.replace("https://www.arlo.com/en_gb/", ""): kind for _, url, kind in urls_of("arlo")}
        self.assertEqual(listed, {"home": "standard", "serviceplans": "plans", "bestsellers": "standard",
                                  "offers": "standard", "outlet-store": "standard", "refer-a-friend": "standard",
                                  "doorbells": "listing", "cameras": "listing", "bundles": "listing"})
        for path in listed:
            self.assertIn(f"https://www.arlo.com/en_gb/{path}", page)
        self.assertEqual(list(db.page_types("arlo")), ["standard", "plans", "listing"])
        from providers.arlo.pages import product_links
        base = "https://www.arlo.com/en_gb/cameras/"
        self.assertEqual(
            product_links([base + "ultra?c=white&t=two.camera.kit", base + "ultra?c=white&t=two.camera.kit",
                           base + "ultra?c=white&t=four.camera.kit", base + "ultra", base + "pro",
                           "https://www.arlo.com/en_gb/bundles", "https://www.verisure.co.uk/"]),
            [base + "ultra?c=white&t=two.camera.kit", base + "ultra?c=white&t=four.camera.kit", base + "pro"])
        urls = [{"name": "Homepage", "url": "https://www.arlo.com/en_gb/home", "page_type": "standard"}]
        self.assertEqual(len(get_provider("arlo").jobs(urls, {})), 1)

    def test_apple_is_a_separate_provider(self):
        from providers import get_provider
        page = self.client.get("/provider/apple").get_data(as_text=True)
        self.assertIn("https://www.apple.com/uk/", page)
        self.assertIn("https://www.apple.com/uk/home-app/", page)
        self.assertIn("https://www.apple.com/uk/shop/home/accessories", page)
        self.assertEqual(list(db.page_types("apple")), ["standard", "sliders", "listing"])
        listings = [{"name": n, "url": "https://www.apple.com/uk/shop/home/accessories/" + n, "page_type": "listing"}
                    for n in ("home-security", "apple-home-collection")]
        self.assertEqual(len(get_provider("apple").jobs(listings, {})), 1)   # one part, so products are not repeated
        from providers.apple.pages import new_products
        link = "https://www.apple.com/uk/shop/product/%s/a/x?fnode=1"
        self.assertEqual([p for p, _ in new_products([link % "hsn72b", link % "hsn92b", link % "hsn72b"], set())],
                         ["hsn72b", "hsn92b"])
        self.assertEqual(new_products([link % "hsn72b"], {"hsn72b"}), [])
        from providers.apple import export
        row = export.build_row({"name": "LG Cam", "brand": "LG", "sku": "HSN72B/A", "price": 179.95,
                                "crumbs": ["Home", "Home Accessories", "Home Security", "LG Cam"],
                                "info": "Overview\nA camera.\nHighlights\n2.5K video.\nWhat’s in the Box\nPlate\nManual\nTech Specs\nx"},
                               "Home security")
        self.assertEqual((row["Manufacturer"], row["Product Category"], row["Standard Price"]),
                         ("LG", "Home Security", "£179.95"))
        self.assertEqual(row["Description"],
                         "Product Description: A camera. || 2.5K video. || What's included: Plate, Manual")
        urls = [{"name": "Homepage", "url": "https://www.apple.com/uk/", "page_type": "standard"}]
        self.assertEqual(len(get_provider("apple").jobs(urls, {})), 1)
        self.assertEqual(get_provider("apple").jobs(urls, {"pages": ["other"]}), [])

    def test_arlo_sheet_row(self):
        from providers.arlo import export
        data = {"name": "Arlo 2K Wireless Video Doorbell with Chime", "kit": "", "sku": "AVDK4001-100UKS",
                "status": "In Stock", "price": "£169.99 £82.99", "badge": "-50%",
                "disclaimer": "The offer is valid while stocks last.", "signup": "Sign up and Save 10%",
                "terms": "Only available to new customers. Manage your plan at my.arlo.com",
                "plans": [{"title": "Secure Lite Monthly", "price": "£4.99/month", "note": "1 month free"}],
                "description": "Keep your front door secure.", "highlights": [], "included": ["1x Chime", "1x Screw Kit"]}
        row = export.build_row(data, "https://www.arlo.com/en_gb/doorbells/x")
        self.assertEqual(row["Model Name (SKU)"], "AVDK4001-100UKS")
        self.assertEqual(row["Product Category"], "Video Doorbell")
        self.assertEqual((row["Promotional Price"], row["Standard Price"]), ("£82.99", "£169.99"))
        self.assertEqual(row["Promotion"], "Save 50% || The offer is valid while stocks last. || Sign up and Save 10% || "
                         "Secure Plans options: Secure Lite Monthly £4.99/month, 1 month free. "
                         "Only available to new customers. Manage your plan at my.arlo.com")
        self.assertEqual(row["Description"], "Product Description: Keep your front door secure. || "
                         "What's included: 1x Chime, 1x Screw Kit")
        kit = export.build_row(dict(data, name="Arlo Ultra 3", kit="4 Camera Kit", status="Out of Stock"),
                               "https://www.arlo.com/en_gb/cameras/x")
        self.assertEqual(kit["Product Name"], "Arlo Ultra 3 - 4 Camera Kit")
        self.assertEqual(kit["Promotional Price"], "Out of stock")

    def test_arlo_sheet_follows_screenshot_order(self):
        import csv
        import tempfile
        from providers.arlo import export
        out = tempfile.mkdtemp()

        def add(name, job):
            row = export.build_row({"name": name, "sku": name.upper(), "price": "£10.00"}, "https://x/en_gb/cameras/p")
            export.write_row(out, row, job=job, earliest=True)

        # two browsers: Cameras (page 2 of the list) gets to the starter kit before Doorbells (page 1) does
        add("Ultra", 2)
        add("Starter kit", 2)
        add("Doorbell 2K", 1)
        add("Starter kit", 1)
        add("Doorbell FHD", 1)
        add("Pro 6", 2)
        with open(os.path.join(out, "products.csv"), encoding="utf-8-sig", newline="") as f:
            names = [r["Product Name"] for r in csv.DictReader(f)]
        self.assertEqual(names, ["Doorbell 2K", "Starter kit", "Doorbell FHD", "Ultra", "Pro 6"])

    def test_run_left_paused_by_an_app_restart_can_be_cancelled(self):
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='arlo'").fetchone()[0]
            run_id = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, options, run_date, pid, paused) "
                "VALUES (?,?,'running','','{}','2026-12-16',?,1)", (pid, db.utcnow(), 0)).lastrowid
        try:
            page = self.client.post(f"/runs/{run_id}/resume", follow_redirects=True).get_data(as_text=True)
            self.assertIn("it cannot be resumed", page)
            page = self.client.post(f"/runs/{run_id}/cancel", follow_redirects=True).get_data(as_text=True)
            self.assertIn("Run cancelled", page)
            with db.get_db() as conn:
                row = conn.execute("SELECT status, paused FROM runs WHERE id=?", (run_id,)).fetchone()
            self.assertEqual((row["status"], row["paused"]), ("cancelled", 0))
        finally:
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))

    def test_simplisafe_sheet_row(self):
        from providers.simplisafe import export
        data = {"name": "Entry Sensor", "card": "Entry Sensor\nProtects doors\n£14.99\nSee details\nAdd to cart",
                "popup": "Entry Sensor\n£14.99\nMagnetic Strip\n1 CR-2032 Lithium 3V battery (included)\nAdd to cart\nClose"}
        row = export.build_row(data, "Entry Sensor", "Promo text ")
        self.assertEqual((row["Product Category"], row["Promotional Price"], row["Standard Price"], row["Promotion"]),
                         ("Contact Sensor", "£14.99", "£14.99", "Promo text"))
        self.assertEqual(row["Description"], "Magnetic Strip, 1 CR-2032 Lithium 3V battery (included)")
        self.assertEqual(row["Provider"], "SimpliSafe")
        self.assertEqual(export.prices("Was £179.99 now £159.99"), ("£159.99", "£179.99"))
        self.assertEqual(export.prices("no price here"), ("-", "-"))
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(export.write_row(d, row))
            self.assertFalse(export.write_row(d, dict(row)))     # a product already in the sheet is not added again
        page = self.client.get("/provider/simplisafe").get_data(as_text=True)
        self.assertIn("same for every product", page)

    def test_tapo_sheet_follows_screenshot_order_and_collection_folder(self):
        import csv, os, tempfile, thumbs
        from providers.tapo import export, sheets
        from providers.base import CaptureContext
        def row(sku):
            r = export.build_row({}, {"title": "Name " + sku}); r["Model Name (SKU)"] = sku; return r
        with tempfile.TemporaryDirectory() as d:
            export.write_row(d, row("B"), job=1)        # a later page finished first
            export.write_row(d, row("A1"), job=0)
            export.write_row(d, row("A2"), job=0)
            sheets.add_found(d, row("LOOK"))            # looked up on tp-link.com: goes below
            export.write_row(d, row("A3"), job=0)
            with open(os.path.join(d, "products.csv"), newline="", encoding="utf-8-sig") as f:
                self.assertEqual([r["Model Name (SKU)"] for r in csv.DictReader(f)], ["A1", "A2", "A3", "B", "LOOK"])
            ctx = CaptureContext(None, d, lambda *a: None, lambda *a: None, lambda: False, {})
            ctx.subfolder = "outdoor-security-camera"
            name = ctx._next_name("products", "product X")
            self.assertEqual(name, "001_products_product-x.png".join(["outdoor-security-camera/", ""]))
            self.assertTrue(os.path.isdir(os.path.join(d, "outdoor-security-camera")))
            self.assertEqual(thumbs.thumb_path_for(d, name),
                             os.path.join(d, "outdoor-security-camera", ".thumbs", "001_products_product-x.webp"))

    def test_compare_with_the_sheet_of_another_run(self):
        import os, shutil, app as app_module, db
        from providers.tapo import sheets
        from providers.tapo.export import FILE_NAME
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tapo'").fetchone()[0]
            ids = []
            for n in (1, 2):
                ids.append(conn.execute("INSERT INTO runs (provider_id, status, run_date, folder, started_at) VALUES (?,?,?,?,?)",
                                        (pid, "done", "2026-01-0%d" % n, "test-compare/run%d" % n, db.utcnow())).lastrowid)
                os.makedirs(os.path.join(db.SCREENSHOT_DIR, "test-compare", "run%d" % n), exist_ok=True)
                with open(os.path.join(db.SCREENSHOT_DIR, "test-compare", "run%d" % n, FILE_NAME), "wb") as f:
                    f.write(self.OLD_SHEET)
        folder = os.path.join(db.SCREENSHOT_DIR, "test-compare", "run2")
        try:
            page = self.client.get(f"/runs/{ids[1]}").get_data(as_text=True)
            self.assertIn(f'<option value="{ids[0]}" selected>', page)
            self.client.post(f"/runs/{ids[1]}/sheet/compare", data={"from_run": ids[0]})
            with open(os.path.join(folder, sheets.OLD_NAME_FILE), encoding="utf-8") as f:
                self.assertEqual(f.read(), f"the sheet of run #{ids[0]} (2026-01-01)")
            self.assertTrue(os.path.isfile(os.path.join(folder, sheets.OLD_FILE)))
        finally:
            shutil.rmtree(os.path.join(db.SCREENSHOT_DIR, "test-compare"), ignore_errors=True)
            with db.get_db() as conn:
                conn.executemany("DELETE FROM runs WHERE id=?", [(i,) for i in ids])

    def test_run_zip_has_the_screenshots_of_collection_folders(self):
        import io, os, shutil, zipfile, db
        folder = os.path.join(db.SCREENSHOT_DIR, "test-zip", "run1")
        names = ["001_urls_page-1.png", "outdoor-security-camera/002_products_product-x.png"]
        os.makedirs(os.path.join(folder, "outdoor-security-camera"), exist_ok=True)
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tapo'").fetchone()[0]
            rid = conn.execute("INSERT INTO runs (provider_id, status, run_date, folder, started_at) VALUES (?,?,?,?,?)",
                               (pid, "done", "2026-01-01", "test-zip/run1", db.utcnow())).lastrowid
            for n, name in enumerate(names, 1):
                with open(os.path.join(folder, name), "wb") as f:
                    f.write(b"x")
                conn.execute("INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                             "VALUES (?,?,?,?,?,?,0,?)", (rid, n, name, name, "urls", "", db.utcnow()))
        try:
            resp = self.client.get(f"/runs/{rid}/download")
            self.assertEqual(zipfile.ZipFile(io.BytesIO(resp.data)).namelist(), names)
            resp.close()
        finally:
            shutil.rmtree(os.path.join(db.SCREENSHOT_DIR, "test-zip"), ignore_errors=True)
            with db.get_db() as conn:
                conn.execute("DELETE FROM screenshots WHERE run_id=?", (rid,))
                conn.execute("DELETE FROM runs WHERE id=?", (rid,))

    def test_very_long_page_is_captured_in_slices(self):
        import tempfile
        from PIL import Image
        from providers.base import CaptureContext

        class Page:
            url = "https://x/p"
            clips = []

            def evaluate(self, js):
                return [100, 20000]

            def screenshot(self, full_page=True, clip=None, timeout=0, path=None):
                self.clips.append((clip["y"], clip["height"]))
                out = io.BytesIO()
                Image.new("RGB", (100, clip["height"]), (len(self.clips) * 80, 0, 0)).save(out, "PNG")
                return out.getvalue()

        ctx = CaptureContext(Page(), tempfile.mkdtemp(), lambda *a: None, lambda *a: None, lambda: False, {})
        path = os.path.join(ctx.out_dir, "long.png")
        ctx._stitched_screenshot(path)
        self.assertEqual(Page.clips, [(0, 8000), (8000, 8000), (16000, 4000)])
        with Image.open(path) as im:
            self.assertEqual(im.size, (100, 20000))
            self.assertEqual([im.getpixel((0, y))[0] for y in (0, 8000, 19999)], [80, 160, 240])

    def test_frames_from_other_sites_are_pasted_into_the_picture(self):
        import tempfile
        from PIL import Image
        from providers.base import CaptureContext

        class Page:
            y = 0

            def evaluate(self, js):
                if "iframe" in js:
                    return [[0, 500, 100, 1500]]        # one frame, 1500 tall, 500 down a 2400 page
                if "scrollTo(0, 0)" != js:
                    self.y = min(int(js.split(",")[1].split(")")[0]), 2400 - 900)   # cannot scroll past the end

                return self.y

            def wait_for_timeout(self, ms):
                pass

            def screenshot(self, timeout=0):
                seen = Image.new("RGB", (100, 900))
                seen.putdata([(0, (self.y + row) % 251, 0) for row in range(900) for _ in range(100)])
                out = io.BytesIO()
                seen.save(out, "PNG")
                return out.getvalue()

        ctx = CaptureContext(Page(), tempfile.mkdtemp(), lambda *a: None, lambda *a: None, lambda: False, {})
        path = os.path.join(ctx.out_dir, "page.png")
        Image.new("RGB", (100, 2400), "white").save(path)
        ctx._paste_frames(path)
        with Image.open(path) as im:
            for row in (500, 1399, 1400, 1999):        # every row of the frame shows that part of the page
                self.assertEqual(im.getpixel((50, row)), (0, row % 251, 0))
            self.assertEqual(im.getpixel((50, 499)), (255, 255, 255))
            self.assertEqual(im.getpixel((50, 2000)), (255, 255, 255))

    def test_long_page_slicing_survives_a_page_that_is_shorter_than_measured(self):
        import tempfile
        from PIL import Image
        from playwright.sync_api import Error as PWError
        from providers.base import CaptureContext

        class Page:
            url = "https://x/p"

            measured = [[100, 20000]]                        # measured 20000 at first; later only 17000

            def evaluate(self, js):
                return self.measured.pop(0) if len(self.measured) > 1 else self.measured[0]

            def __init__(self):
                self.measured = [[100, 20000], [100, 17000]]

            def screenshot(self, full_page=True, clip=None, timeout=0):
                if clip["y"] + clip["height"] > 17300:
                    raise PWError("Clipped area is either empty or outside the resulting image")
                out = io.BytesIO()
                Image.new("RGB", (100, clip["height"]), (10, 20, 30)).save(out, "PNG")
                return out.getvalue()

        ctx = CaptureContext(Page(), tempfile.mkdtemp(), lambda *a: None, lambda *a: None, lambda: False, {})
        path = os.path.join(ctx.out_dir, "p.png")
        ctx._stitched_screenshot(path)
        with Image.open(path) as im:
            self.assertEqual(im.size[0], 100)
            self.assertEqual(im.size[1], 17000)                                   # cut to the page's real end
            self.assertEqual(im.getpixel((50, im.size[1] - 1)), (10, 20, 30))      # no blank strip at the end

    def test_cancelling_is_not_recorded_as_an_error(self):
        import tempfile
        from providers.base import CaptureContext, RunCancelled
        saved = []
        ctx = CaptureContext(None, tempfile.mkdtemp(), lambda *a: None, lambda *a: saved.append(a), lambda: True, {})
        with self.assertRaises(RunCancelled):
            ctx.record_error("page", "urls", RunCancelled(), url="https://x")
        self.assertEqual((saved, ctx.error_count), ([], 0))

    def test_a_paused_run_waits_and_carries_on(self):
        import tempfile, threading, time
        import progress, runner
        from providers.base import CaptureContext, RunCancelled
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tapo'").fetchone()["id"]
            rid = conn.execute("INSERT INTO runs (provider_id, started_at, status, folder, run_date) "
                               "VALUES (?,?,?,?,?)", (pid, db.utcnow(), "running", "d/x", "d")).lastrowid
        runner._new_controls(rid)
        cancelled = runner._cancel_flags[rid]
        ctx = CaptureContext(None, tempfile.mkdtemp(), lambda *a: None, lambda *a: None, cancelled.is_set, {},
                             gate=runner._gates[rid])
        self.assertTrue(runner.set_paused(rid, True))
        self.assertIn("Paused", self.client.get(f"/runs/{rid}").get_data(as_text=True))
        self.assertTrue(self.client.get(f"/runs/{rid}/status.json").get_json()["paused"])
        passed = []
        step = threading.Thread(target=lambda: (ctx.check_cancel(), passed.append(1)))
        step.start()
        time.sleep(1.2)
        self.assertEqual(passed, [])                       # held at the pause
        runner.set_paused(rid, False)
        step.join(3)
        self.assertEqual(passed, [1])                      # carried on
        self.assertFalse(self.client.get(f"/runs/{rid}/status.json").get_json()["paused"])
        runner.set_paused(rid, True)                       # cancelling a paused run stops it, too
        errors = []

        def paused_step():
            try:
                ctx.check_cancel()
            except RunCancelled:
                errors.append("stopped")
        step = threading.Thread(target=paused_step)
        step.start()
        runner.cancel_run(rid)
        step.join(3)
        self.assertEqual(errors, ["stopped"])
        # the time spent paused is not counted in the time left
        state = progress.Progress([lambda c: 0] * 2, clock=lambda: 0)
        state.done.add(0)
        state.clock = lambda: 600
        state.pause()
        state.clock = lambda: 5600
        self.assertTrue(progress.view(state.to_json(), clock=lambda: 5600)["paused"])
        state.resume()
        shown = progress.view(state.to_json(), clock=lambda: 5700)
        self.assertEqual(shown["time"], "running 12 min \u00b7 about 12 min left")   # 600 s before + 100 s after = 700 s
        with db.get_db() as conn:
            conn.execute("DELETE FROM runs WHERE id=?", (rid,))
        for table in (runner._cancel_flags, runner._gates):
            table.pop(rid, None)

    def test_retrying_a_product_page_that_is_not_in_the_url_list(self):
        from providers.tapo import TapoProvider
        url = "https://uk.store.tapo.com/products/tapo-c660-bundle"
        parts = TapoProvider().jobs([], {"sections": ["urls"], "only_urls": [url]})
        self.assertEqual(len(parts), 1)
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tapo'").fetchone()["id"]
            rid = conn.execute("INSERT INTO runs (provider_id, started_at, status, folder, run_date) "
                               "VALUES (?,?,?,?,?)", (pid, db.utcnow(), "partial", "d/y", "d")).lastrowid
            sid = conn.execute("INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                               "VALUES (?,?,?,?,?,?,?,?)", (rid, 1, "", "product tapo-c660-bundle", "urls", url, 1,
                                                            db.utcnow())).lastrowid
        import runner
        seen = {}
        real = runner.resume_run
        runner.resume_run = lambda run_id, options, drop_shot_id=None: seen.update(options=options)
        try:
            self.client.post(f"/runs/{rid}/retry", data={"shot_id": sid})
        finally:
            runner.resume_run = real
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (rid,))
        self.assertEqual(seen["options"], {"sections": ["urls"], "only_urls": [url]})

    OLD_SHEET = (
        "Date,Provider,Manufacturer,Product Name,Model Name (SKU),Product Category,Promotional Price,Standard Price,Promotion,Description\n"
        "08/12/2026,TP-Link,Tapo,Tapo C200 V3.20 Pan/Tilt,Tapo C200 V3.20,Indoor Camera,Out of stock,Out of stock,Shop with retailers,Flexible storage\n"
        "08/12/2026,TP-Link,Tapo,Tapo C310 Outdoor,Tapo C310 ,Outdoor Camera,Not Ranged,Not Ranged,-,Night vision\n"
        "08/12/2026,TP-Link,Tapo,Tapo C210 Priced,Tapo C210 V2.2,Indoor Camera,\xa318.99,\xa327.99,Save 32%,Pan tilt\n"
        "08/12/2026,TP-Link,Tapo,Tapo C210 Not ranged,Tapo C210 V2.2,Indoor Camera,Not Ranged,Not Ranged,-,Pan tilt\n"
        "08/12/2026,TP-Link,Tapo,Tapo C500 V1,Tapo C500 V1,Outdoor Camera,Out of stock,Out of stock,Shop with retailers,Pan tilt\n"
        "08/12/2026,TP-Link,Tapo,Tapo C100,Tapo C100,Indoor Camera,\xa313.99,\xa317.99,-,Mini\n"
    ).encode("cp1252")

    def test_an_older_sheet_is_read_and_compared(self):
        from providers.tapo import export, sheets
        old = sheets.read_rows(self.OLD_SHEET, "yesterday.csv")       # not UTF-8: the pound sign is one byte
        self.assertEqual(len(old), 6)
        self.assertEqual(old[2]["Promotional Price"], "\u00a318.99")
        self.assertEqual(old[1]["Model Name (SKU)"], "Tapo C310")      # trailing space gone
        # headings in another order and spelling are matched by name
        odd = "sku;Product Name;STANDARD PRICE;promotional price\nTapo X;X;Out of stock;Out of stock\n"
        row = sheets.read_rows(odd.encode("utf-8"), "odd.csv")[0]
        self.assertEqual((row["Model Name (SKU)"], row["Standard Price"]), ("Tapo X", "Out of stock"))
        with self.assertRaises(sheets.SheetError):
            sheets.read_rows(b"Name,Price\nA,1\n", "bad.csv")
        with self.assertRaises(sheets.SheetError):
            sheets.read_rows(b"x", "bad.txt")
        # today's sheet has C500 V1 (its price does not matter) and a priced C200 V3.20 spelled differently
        today = [export.build_row({}, {"title": "Tapo C500"}), export.build_row({}, {"title": "x"})]
        today[0]["Model Name (SKU)"], today[1]["Model Name (SKU)"] = "tapo  c500 v1", "Tapo C999"
        result = sheets.compare(today, old)
        self.assertEqual([r["Model Name (SKU)"] for r in result["unavailable"]],
                         ["Tapo C200 V3.20", "Tapo C310", "Tapo C500 V1"])  # C210 has a priced row: available
        self.assertEqual([r["Model Name (SKU)"] for r in result["covered"]], ["Tapo C500 V1"])
        self.assertEqual([r["Model Name (SKU)"] for r in result["to_check"]], ["Tapo C200 V3.20", "Tapo C310"])
        # xlsx
        import openpyxl
        wb = openpyxl.Workbook()
        wb.active.append(["Model Name (SKU)", "Promotional Price", "Standard Price"])
        wb.active.append(["Tapo Y", "Not Ranged", "Not Ranged"])
        buf = io.BytesIO()
        wb.save(buf)
        self.assertEqual(sheets.read_rows(buf.getvalue(), "o.xlsx")[0]["Model Name (SKU)"], "Tapo Y")

    def test_tplink_lookup_helpers(self):
        from providers.tapo import tplink
        self.assertEqual(tplink.base_model("Tapo C100 V4.2"), "Tapo C100")
        self.assertEqual(tplink.base_model("TD23 + Chime"), "TD23")
        self.assertEqual(tplink.queries("Tapo C410 KIT"), ["Tapo C410 KIT", "Tapo C410"])
        self.assertEqual(tplink.candidate_slugs("TC41"), ["tc41", "tapo-tc41"])
        self.assertEqual(tplink.candidate_slugs("Tapo C410 KIT"), ["tapo-c410-kit", "tapo-c410", "c410-kit"])
        links = ["https://www.tp-link.com/uk/support/faq/2623/",
                 "https://www.tp-link.com/uk/home-networking/cloud-camera/tapo-c200c/",
                 "https://www.tp-link.com/uk/home-networking/cloud-camera/tapo-c200/#x"]
        self.assertEqual(tplink.pick_product_link(links, "Tapo C200 V3.20"),
                         "https://www.tp-link.com/uk/home-networking/cloud-camera/tapo-c200/")
        self.assertIsNone(tplink.pick_product_link(links, "Tapo C999"))
        amazon = "https://www.amazon.co.uk/Tapo/dp/B08ZNTM1X1/ref=sr_1_2?x=1"
        brand = "https://uk.store.tapo.com/products/smarthome-tapo-c210"
        self.assertEqual(tplink.promotion_for_shops([amazon]), "Available at Amazon")
        self.assertEqual(tplink.promotion_for_shops([amazon, amazon]), "Available at Amazon")
        self.assertEqual(tplink.promotion_for_shops([brand]), "Available at TP-Link Brand Store")
        self.assertEqual(tplink.promotion_for_shops([brand, amazon]), "Shop with retailers")
        self.assertEqual(tplink.shop_name("https://www.currys.co.uk/x"), "Currys")
        # a product on the Tapo store: its row (prices, promotion) is used, under the old sheet's model name
        from providers.tapo import sheets
        old_row = {c: "" for c in sheets.COLUMNS} | {"Model Name (SKU)": "Tapo C210 V2.2", "Product Name": "Old name",
                                                      "Promotional Price": "Out of stock", "Standard Price": "Out of stock"}
        store = dict(old_row, **{"Product Name": "Tapo C210 Indoor 2K", "Promotional Price": "\u00a318.99",
                                 "Standard Price": "\u00a327.99", "Promotion": "Save 32%"})
        row = sheets.lookup_row(old_row, "Save 32%", store)
        self.assertEqual((row["Product Name"], row["Promotional Price"], row["Model Name (SKU)"]),
                         ("Tapo C210 Indoor 2K", "\u00a318.99", "Tapo C210 V2.2"))
        self.assertEqual(sheets.lookup_row(old_row, "Shop with retailers")["Promotional Price"], "Out of stock")
        # the Brand Store link gives a 404 / the store's home page: the old row stays, marked out of stock
        gone = tplink.missing_on_store_row(dict(old_row, **{"Promotional Price": "Not Ranged", "Standard Price": "Not Ranged"}), [])
        self.assertEqual((gone["Product Name"], gone["Promotional Price"], gone["Standard Price"], gone["Promotion"]),
                         ("Old name", "Out of stock", "Out of stock", "-"))
        self.assertEqual(tplink.missing_on_store_row(old_row, ["https://amazon.co.uk/x"])["Promotion"], "Shop with retailers")

    def test_products_sheet_tab_compare_lookup_and_merge(self):
        import csv
        import runner
        from providers.tapo import export, sheets
        folder = os.path.join(db.SCREENSHOT_DIR, "d", "tapo-run8")
        os.makedirs(folder, exist_ok=True)
        row = export.build_row({"variants": [{"sku": "Tapo C500 V1", "price": 3999, "available": True}]}, {"title": "Tapo C500"})
        export.write_row(folder, row)
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tapo'").fetchone()["id"]
            rid = conn.execute("INSERT INTO runs (provider_id, started_at, status, folder, run_date) "
                               "VALUES (?,?,?,?,?)", (pid, db.utcnow(), "done", "d/tapo-run8", "d")).lastrowid
            db.set_setting(conn, pid, "tplink_lookup", "1")
        try:
            page = self.client.get(f"/runs/{rid}").get_data(as_text=True)
            self.assertIn('data-tab="sheet"', page)
            self.assertIn("Download sheet", page)
            # upload an older sheet
            bad = self.client.post(f"/runs/{rid}/sheet/compare", data={"sheet": (io.BytesIO(b"x,y\n1,2\n"), "bad.csv")},
                                   content_type="multipart/form-data", follow_redirects=True)
            self.assertIn("Model Name (SKU)", bad.get_data(as_text=True))
            self.client.post(f"/runs/{rid}/sheet/compare", data={"sheet": (io.BytesIO(self.OLD_SHEET), "old.csv")},
                             content_type="multipart/form-data")
            page = self.client.get(f"/runs/{rid}").get_data(as_text=True)
            self.assertIn("<b>1</b><span>already in this run's sheet (left out)</span>", page)
            self.assertIn('<details class="sheet-fold">', page)        # the run's own sheet is folded
            self.assertNotIn('<details class="sheet-fold" open', page)
            self.assertIn("Tapo C200 V3.20", page)
            self.assertIn("Compared with <b>old.csv</b>", page)
            self.assertIn("Or upload another sheet", page)
            self.assertIn("Check 2 products on the TP-Link site", page)
            # the lookup starts inside this run with the two products still to check
            seen = {}
            real = runner.resume_run
            runner.resume_run = lambda run_id, options, drop_shot_id=None: seen.update(run=run_id, options=options)
            try:
                self.client.post(f"/runs/{rid}/sheet/lookup")
            finally:
                runner.resume_run = real
            self.assertEqual([i["Model Name (SKU)"] for i in seen["options"]["tplink_items"]], ["Tapo C200 V3.20", "Tapo C310"])
            from providers.tapo import TapoProvider
            self.assertEqual(len(TapoProvider().jobs([], seen["options"])), 2)
            # one was looked up: the next lookup only does the other, and the merged sheet has both
            found = sheets.lookup_row(sheets.read_rows(self.OLD_SHEET, "o.csv")[0], "Available at Amazon")
            sheets.add_found(folder, found)
            page = self.client.get(f"/runs/{rid}").get_data(as_text=True)
            self.assertIn("Available at Amazon", page)
            self.assertIn("Check the other 1 product on the TP-Link site", page)
            self.assertIn("1 of them added from the TP-Link site", page)
            self.assertIn("<b>1</b><span>already in this run's sheet (left out)</span>", page)   # the added row does not count
            # the run's sheet itself got the product
            with open(os.path.join(folder, "products.csv"), newline="", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual([r["Model Name (SKU)"] for r in rows], ["Tapo C500 V1", "Tapo C200 V3.20"])
            self.assertEqual(rows[1]["Promotion"], "Available at Amazon")
            # retrying a failed lookup does only that product
            with db.get_db() as conn:
                sid = conn.execute("INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                                   "VALUES (?,?,?,?,?,?,?,?)", (rid, 5, "", "Tapo C310", "tplink", "", 1, db.utcnow())).lastrowid
            seen.clear()
            runner.resume_run = lambda run_id, options, drop_shot_id=None: seen.update(options=options)
            try:
                self.client.post(f"/runs/{rid}/retry", data={"shot_id": sid})
            finally:
                runner.resume_run = real
            self.assertEqual([i["Model Name (SKU)"] for i in seen["options"]["tplink_items"]], ["Tapo C310"])
            # removing the older sheet: the comparison goes, what was found stays
            self.client.post(f"/runs/{rid}/sheet/remove")
            page = self.client.get(f"/runs/{rid}").get_data(as_text=True)
            self.assertNotIn("Compared with", page)
            self.assertNotIn("To check on the TP-Link site", page)
            self.assertIn("added from the TP-Link site", page)
            self.client.post(f"/runs/{rid}/sheet/compare", data={"sheet": (io.BytesIO(self.OLD_SHEET), "old.csv")},
                             content_type="multipart/form-data")
            # start over: the earlier results go, every product is checked again
            sheets.add_found(folder, found)
            page = self.client.get(f"/runs/{rid}").get_data(as_text=True)
            self.assertIn("Start over: check all 2 again", page)
            seen.clear()
            runner.resume_run = lambda run_id, options, drop_shot_id=None: seen.update(options=options)
            try:
                self.client.post(f"/runs/{rid}/sheet/lookup", data={"fresh": "1"})
            finally:
                runner.resume_run = real
            self.assertEqual(len(seen["options"]["tplink_items"]), 2)
            self.assertFalse(os.path.exists(os.path.join(folder, sheets.LOOKUP_FILE)))
            with open(os.path.join(folder, "products.csv"), newline="", encoding="utf-8-sig") as f:   # and left the sheet
                self.assertEqual([r["Model Name (SKU)"] for r in csv.DictReader(f)], ["Tapo C500 V1"])
            # turned off in the settings: no lookup
            with db.get_db() as conn:
                db.set_setting(conn, pid, "tplink_lookup", "0")
            seen.clear()
            runner.resume_run = lambda run_id, options, drop_shot_id=None: seen.update(options=options)
            try:
                self.client.post(f"/runs/{rid}/sheet/lookup")
            finally:
                runner.resume_run = real
            self.assertEqual(seen, {})
        finally:
            import shutil
            shutil.rmtree(folder, ignore_errors=True)
            with db.get_db() as conn:
                db.set_setting(conn, pid, "tplink_lookup", "1")
                conn.execute("DELETE FROM runs WHERE id=?", (rid,))

    def test_a_screenshot_can_be_deleted(self):
        folder = os.path.join(db.SCREENSHOT_DIR, "d", "tapo-run7")
        os.makedirs(os.path.join(folder, ".thumbs"), exist_ok=True)
        for name in ("001_a.png", "002_b.png"):
            open(os.path.join(folder, name), "wb").write(b"x")
        open(os.path.join(folder, ".thumbs", "001_a.webp"), "wb").write(b"x")
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tapo'").fetchone()["id"]
            rid = conn.execute("INSERT INTO runs (provider_id, started_at, status, folder, run_date, screenshot_count) "
                               "VALUES (?,?,?,?,?,2)", (pid, db.utcnow(), "running", "d/tapo-run7", "d")).lastrowid
            ids = [conn.execute("INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                                "VALUES (?,?,?,?,?,?,0,?)", (rid, n, f, f, "urls", "", db.utcnow())).lastrowid
                   for n, f in ((1, "001_a.png"), (2, "002_b.png"))]
        try:
            page = self.client.get(f"/runs/{rid}").get_data(as_text=True)
            self.assertIn('class="shot-del"', page)
            # not while the run is going
            self.assertEqual(self.client.post(f"/screenshots/{ids[0]}/delete").status_code, 409)
            with db.get_db() as conn:
                conn.execute("UPDATE runs SET status='done' WHERE id=?", (rid,))
            reply = self.client.post(f"/screenshots/{ids[0]}/delete")
            self.assertEqual(reply.get_json()["deleted"], 1)
            self.assertFalse(os.path.exists(os.path.join(folder, "001_a.png")))
            self.assertFalse(os.path.exists(os.path.join(folder, ".thumbs", "001_a.webp")))
            self.assertTrue(os.path.exists(os.path.join(folder, "002_b.png")))
            with db.get_db() as conn:
                self.assertEqual(conn.execute("SELECT screenshot_count FROM runs WHERE id=?", (rid,)).fetchone()[0], 1)
            self.assertEqual(self.client.post(f"/screenshots/{ids[0]}/delete").status_code, 404)
        finally:
            import shutil
            shutil.rmtree(folder, ignore_errors=True)
            with db.get_db() as conn:
                conn.execute("DELETE FROM screenshots WHERE run_id=?", (rid,))
                conn.execute("DELETE FROM runs WHERE id=?", (rid,))

    def test_several_screenshots_can_be_deleted_at_once(self):
        import shutil
        folder = os.path.join(db.SCREENSHOT_DIR, "d", "tapo-run6")
        os.makedirs(folder, exist_ok=True)
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tapo'").fetchone()["id"]
            rid = conn.execute("INSERT INTO runs (provider_id, started_at, status, folder, run_date, screenshot_count) "
                               "VALUES (?,?,?,?,?,3)", (pid, db.utcnow(), "running", "d/tapo-run6", "d")).lastrowid
            ids = []
            for n in (1, 2, 3):
                with open(os.path.join(folder, f"00{n}_x.png"), "wb") as f:
                    f.write(b"x")
                ids.append(conn.execute("INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                                        "VALUES (?,?,?,?,?,?,0,?)", (rid, n, f"00{n}_x.png", "x", "urls", "", db.utcnow())).lastrowid)
        try:
            page = self.client.get("/gallery?run_id=%d" % rid).get_data(as_text=True)
            self.assertIn('id="bulk-bar"', page)
            self.assertIn('class="shot-select"', page)
            self.assertEqual(self.client.post("/screenshots/delete-selected", json={"ids": []}).status_code, 400)
            self.assertIn('id="bulk-zip"', page)
            self.assertEqual(self.client.post("/screenshots/download-selected", json={"ids": []}).status_code, 400)
            zipped = self.client.post("/screenshots/download-selected", json={"ids": ids[:2] + [999999]})
            self.assertEqual(zipped.mimetype, "application/zip")
            import io, zipfile
            self.assertEqual(sorted(zipfile.ZipFile(io.BytesIO(zipped.get_data())).namelist()), ["001_x.png", "002_x.png"])
            reply = self.client.post("/screenshots/delete-selected", json={"ids": ids}).get_json()
            self.assertEqual((reply["deleted"], reply["skipped"]), (0, 3))     # the run is still going
            with db.get_db() as conn:
                conn.execute("UPDATE runs SET status='done' WHERE id=?", (rid,))
            reply = self.client.post("/screenshots/delete-selected", json={"ids": ids[:2] + [999999]}).get_json()
            self.assertEqual((reply["deleted"], reply["skipped"]), (2, 0))
            self.assertEqual(sorted(os.listdir(folder)), ["003_x.png"])
            with db.get_db() as conn:
                self.assertEqual(conn.execute("SELECT screenshot_count FROM runs WHERE id=?", (rid,)).fetchone()[0], 1)
            # the Screenshots tab of a run has no Reset link
            self.assertNotIn(">Reset<", self.client.get(f"/runs/{rid}").get_data(as_text=True))
        finally:
            shutil.rmtree(folder, ignore_errors=True)
            with db.get_db() as conn:
                conn.execute("DELETE FROM screenshots WHERE run_id=?", (rid,))
                conn.execute("DELETE FROM runs WHERE id=?", (rid,))

    def test_homepage_sliders_of_customers_are_skipped(self):
        from providers.tapo import home
        self.assertEqual(home.skip_reason("pf-slider scrollfix", "\u201c Awesome Video Doorbell ... Verified Buyer"), "customer reviews")
        self.assertEqual(home.skip_reason("ai-ugc-carousel__wrapper-avffiuvyxmjhua0", "Maria Mike Dale Simon"), "customers' photos")
        self.assertIsNone(home.skip_reason("pf-slider pf-c-ct", "Indoor Security Cameras Outdoor Security Cameras"))
        self.assertIsNone(home.skip_reason("pf-slider scrollfix has-loaded", "Jan, 2026 Stonkingly good doorbell"))

    def test_run_progress_and_time_left(self):
        import progress
        from providers.tapo import TapoProvider
        urls = [{"name": "Info", "url": "https://x/pages/a", "page_type": "standard"},
                {"name": "Outdoor", "url": "https://x/collections/b", "page_type": "collection_products"}]
        parts = TapoProvider().jobs(urls, {})
        self.assertEqual([p.weight for p in parts], [1, 50])
        state = progress.Progress(parts, clock=lambda: 1000)
        state.finish(0)
        state.step(1, 25, 50, "b: product 26 of 50")
        shown = progress.view(state.to_json(), clock=lambda: 1000 + 600)
        self.assertEqual(shown["percent"], 50)
        self.assertEqual(shown["text"], "1 of 2 pages done \u00b7 b: product 26 of 50")
        self.assertEqual(shown["time"], "running 10 min \u00b7 about 10 min left")
        self.assertIsNone(progress.view(""))
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tapo'").fetchone()["id"]
            rid = conn.execute("INSERT INTO runs (provider_id, started_at, status, folder, run_date, progress) "
                               "VALUES (?,?,?,?,?,?)", (pid, db.utcnow(), "running", "d/tapo-run9", "d",
                                                        state.to_json())).lastrowid
        page = self.client.get(f"/runs/{rid}").get_data(as_text=True)
        self.assertIn('id="progress-fill"', page)
        self.assertEqual(self.client.get(f"/runs/{rid}/status.json").get_json()["progress"]["percent"], 50)
        with db.get_db() as conn:
            conn.execute("DELETE FROM runs WHERE id=?", (rid,))

    def test_tapo_product_export(self):
        import csv, io, tempfile
        from datetime import datetime
        from providers.tapo import export
        feed = {"title": "Tapo D235 Tapo Video Doorbell Camera", "type": "Smart Camera",
                "tags": ["Smart Video Doorbell", "tapo"],
                "variants": [{"sku": "Tapo D235", "price": 7999, "compare_at_price": 11999, "available": True}]}
        dom = {"title": "Tapo D235 Wired or Battery Video Doorbell + Chime Included", "save": "33",
               "earn": "Earn 399 Points with Tapo Rewards. Redeem for savings on your next order!",
               "highlights": ["210-Day Battery or Wired: 10000mAh battery.", "2K 5MP Clarity: finer details."]}
        row = export.build_row(feed, dom, "https://x/collections/smart-video-doorbells",
                               "Secret Santa Promotion - Unwrap a discount or Gift", datetime(2026, 12, 8))
        self.assertEqual(row["Date"], "08/12/2026")
        self.assertEqual((row["Provider"], row["Manufacturer"]), ("TP-Link", "Tapo"))
        self.assertEqual(row["Product Name"], "Tapo D235 Wired or Battery Video Doorbell + Chime Included")
        self.assertEqual((row["Model Name (SKU)"], row["Product Category"]), ("Tapo D235", "Video Doorbell"))
        self.assertEqual((row["Promotional Price"], row["Standard Price"]), ("\u00a379.99", "\u00a3119.99"))
        self.assertEqual(row["Promotion"], "Secret Santa Promotion - Unwrap a discount or Gift || Save 33% || "
                                           "Earn 399 Points with Tapo Rewards. Redeem for savings on your next order!")
        # no discount: both prices the same, no "Save"
        flat = dict(feed, variants=[{"sku": "C720", "price": 13999, "compare_at_price": None, "available": True}])
        row2 = export.build_row(flat, {"title": "Tapo C720 Floodlight"}, "https://x/collections/outdoor-security-camera", "Camp")
        self.assertEqual((row2["Promotional Price"], row2["Standard Price"], row2["Promotion"]),
                         ("\u00a3139.99", "\u00a3139.99", "Camp"))
        # out of stock
        gone = dict(feed, variants=[{"sku": "X", "price": 100, "available": False}])
        row3 = export.build_row(gone, {"title": "Gone"}, "", "Camp")
        self.assertEqual((row3["Promotional Price"], row3["Standard Price"], row3["Promotion"]),
                         ("Out of stock", "Out of stock", "-"))
        # categories
        crumbs = ["Home /", "All Tapo Products", "/ Security Cameras", "/ Indoor Security Cameras"]
        self.assertEqual(export.build_row({}, {"breadcrumb": crumbs})["Product Category"], "Indoor Security Cameras")
        self.assertEqual(export.breadcrumb_category(["Home /", "All Tapo Products"]), "")
        self.assertEqual(export.category_for("Tapo C246D Indoor/Outdoor Dual Lens Camera", [], "", ""), "Indoor/Outdoor Camera")
        self.assertEqual(export.category_for("Tapo C500 Security Camera", [], "Smart Camera", "https://x/collections/outdoor-security-camera"), "Outdoor Camera")
        self.assertEqual(export.category_for("Tapo C200 Security Camera", [], "", "https://x/collections/indoor-security-cameras"), "Indoor Camera")
        self.assertEqual(export.category_for("Smart Motion Sensor, Tapo T100", [], "", ""), "Motion Sensor")
        # the file: header once, a product only once, readable as UTF-8 with the pound sign
        folder = tempfile.mkdtemp()
        self.assertTrue(export.write_row(folder, row))
        self.assertFalse(export.write_row(folder, row))
        self.assertTrue(export.write_row(folder, row2))
        with open(folder + "/products.csv", newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["Model Name (SKU)"] for r in rows], ["Tapo D235", "C720"])
        self.assertEqual(list(rows[0]), export.COLUMNS)
        self.assertEqual(rows[0]["Standard Price"], "\u00a3119.99")

    def test_export_setting_and_download(self):
        page = self.client.get("/provider/tapo").get_data(as_text=True)
        self.assertIn('name="export_products"', page)
        self.assertIn('name="export_campaign"', page)
        self.assertNotIn('name="export_products"', self.client.get("/provider/tesco").get_data(as_text=True))
        self.assertNotIn('name="export_products"', self.client.get("/provider/vodafone").get_data(as_text=True))
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tapo'").fetchone()["id"]
            self.assertEqual(db.get_settings(conn, pid)["export_products"], "1")
        self.client.post("/provider/tapo", data={"action": "save_settings", "name": "Tapo", "base_url": "https://uk.store.tapo.com/",
                                                 "export_campaign": "Hello", "retention_days": "0"})
        with db.get_db() as conn:
            s = db.get_settings(conn, pid)
        self.assertEqual((s["export_products"], s["export_campaign"]), ("0", "Hello"))
        self.assertEqual(self.client.get("/runs/999999/products.csv").status_code, 404)

    def test_runs_split_into_one_part_per_page(self):
        from providers import get_provider
        urls = [{"name": "A", "url": "https://x/a", "page_type": "standard"},
                {"name": "B", "url": "https://x/b", "page_type": "standard"}]
        options = {"base_url": "https://x/"}
        self.assertEqual(len(get_provider("tesco").jobs(urls, options)), 2)  # the homepage is one of the 2 rows
        self.assertEqual(len(get_provider("ee").jobs(urls, options)), 2)

    def test_tesco_menus_are_captured_with_the_homepage_row(self):
        from unittest import mock
        from providers import get_provider
        p = get_provider("tesco")
        urls = [{"name": "A", "url": "https://x/a", "page_type": "standard"},
                {"name": "Home", "url": "https://x/", "page_type": "standard"}]
        for extra, menus, shots in (({}, 1, ["A", "Home"]), ({"pages": ["A"]}, 0, ["A"]),
                                    ({"pages": ["Home"], "steps": ["menu"]}, 1, [])):
            ctx = mock.MagicMock()
            ctx.goto.return_value = 200
            ctx.setting_on.return_value = True
            with mock.patch.multiple(p, _menus=mock.DEFAULT, _banners=mock.DEFAULT, _freeze_carousels=mock.DEFAULT,
                                     _open_accordions=mock.DEFAULT, _accordion_sections=mock.DEFAULT,
                                     _open_filters=mock.DEFAULT, _listing_loaded=mock.DEFAULT,
                                     _select_tab=mock.DEFAULT) as m:
                for job in p.jobs(urls, {"base_url": "https://x/", **extra}):
                    job(ctx)
            self.assertEqual(m["_menus"].call_count, menus, extra)
            self.assertEqual([c.args[0] for c in ctx.shot.call_args_list], shots, extra)
            ctx.record_error.assert_not_called()

    def test_each_url_list_is_remembered_separately(self):
        import config_files
        path = os.path.join(db.CONFIG_DIR, "providers", "tesco.json")
        with open(path, encoding="utf-8") as f:
            original = f.read()
        try:
            self.assertEqual(self.client.get("/provider/tesco?list=full").status_code, 200)
            with db.get_db() as conn:
                pid = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()["id"]
                gpc = [u["name"] for u in db.get_urls(conn, pid, profile="gpc")]
                full = [u["name"] for u in db.get_urls(conn, pid, profile="full")]
                self.assertEqual(gpc, full)  # starts as a copy
                same = len(db.urls_to_capture(conn, pid, "all"))
                self.assertEqual(same, len(db.urls_to_capture(conn, pid, "gpc")))  # nothing differs yet
                groups = [dict(g) for g in conn.execute(
                    "SELECT * FROM url_groups WHERE provider_id=? AND profile='full' ORDER BY sort_order, id", (pid,))]
                rows = {g["id"]: [dict(u) for u in db.get_urls(conn, pid, profile="full") if u["group_id"] == g["id"]]
                        for g in groups}

            # in Full checks: reverse the first group and switch its new first page off
            rows[groups[0]["id"]].reverse()
            rows[groups[0]["id"]][0]["enabled"] = 0
            payload = {"groups": [{"id": g["id"], "name": g["name"], "enabled": bool(g["enabled"]), "rows": [
                dict(u, accordion=u["accordion_shots"], slider=u["slider_shots"]) for u in rows[g["id"]]]} for g in groups]}
            reply = self.client.post("/provider/tesco/urls/save?list=full", json=payload)
            self.assertEqual(reply.status_code, 200, reply.get_json())
            # rows of one list cannot be saved into the other
            self.assertEqual(self.client.post("/provider/tesco/urls/save?list=gpc", json=payload).status_code, 400)

            with db.get_db() as conn:
                after = db.get_urls(conn, pid, profile="full")
                self.assertEqual(after[0]["name"], rows[groups[0]["id"]][0]["name"])
                self.assertFalse(after[0]["enabled"])
                self.assertEqual([u["name"] for u in db.get_urls(conn, pid, profile="gpc")], gpc)
                # and it survives the config file being loaded again (another computer, after a git pull)
                p = conn.execute("SELECT * FROM providers WHERE id=?", (pid,)).fetchone()
                saved = config_files.provider_data(conn, p)
                config_files._load_provider(conn, "tesco", saved)
                self.assertEqual(config_files.provider_data(conn, p), saved)
                self.assertFalse(db.get_urls(conn, pid, profile="full")[0]["enabled"])
        finally:
            with open(path, "w", encoding="utf-8") as f:
                f.write(original)
            with db.get_db() as conn:
                config_files._load_provider(conn, "tesco", json.loads(original))

    def test_ee_is_a_separate_provider(self):
        with db.get_db() as conn:
            p = conn.execute("SELECT * FROM providers WHERE key='ee'").fetchone()
            rows = db.get_urls(conn, p["id"])
            groups = [r["name"] for r in conn.execute(
                "SELECT name FROM url_groups WHERE provider_id=? ORDER BY sort_order", (p["id"],))]
        self.assertEqual(p["name"], "EE Limited")
        self.assertEqual(groups, ["General", "Shop & Products"])
        self.assertTrue(all(r["page_type"] in db.EE_PAGE_TYPES for r in rows))
        ee = self.client.get("/provider/ee").get_data(as_text=True)
        tesco = self.client.get("/provider/tesco").get_data(as_text=True)
        self.assertIn("Product list", ee)
        self.assertNotIn("Product list", tesco)
        self.assertNotIn("Pay as you go SIM</option>", ee)
        self.assertIn(".product-col { display: none; }", ee)
        self.assertNotIn(".product-col { display: none; }", tesco)
        self.assertIn("Pay as you go SIM", tesco)

    def test_ee_url_picks_the_script(self):
        from providers.ee import FLOWS, LIST_PAGES, STANDARD_PAGES, script_for
        self.assertLessEqual(set(STANDARD_PAGES.values()) | set(LIST_PAGES.values()), set(FLOWS))
        scripts = {name: script_for({"url": url, "page_type": page_type}) for name, url, page_type in urls_of("ee")}
        self.assertEqual(scripts, {
            "Homepage": "homepage", "Mobile page": "mobile", "EE One": "ee_one", "SIM only contracts": "sim_only",
            "Safer SIMs": "safer_sims", "Pay as you go SIM only": "plan_tabs", "Data SIM": "length_tabs",
            "Plans and packs": "full_page", "International calls": "accordions", "Roaming help": "help_hub",
            "Why EE": "banners", "Inclusive extras": "full_page", "Free SIM": "full_page",
            "Student Beans offer": "offers_box", "Call abroad help": "full_page", "Travel eSIM UK": "full_page",
            "iPhone 17 (256GB)": "phone", "Pay as you go phones": "product_list",
            "Sim free mobile phones": "product_list", "Wearables": "wearables",
            "Smartwatches without data": "product_list", "Tablets": "tablets"})

    def test_ee_old_page_types_are_converted(self):
        old = {"ee_phone": "product", "ee_sim_only": "sim_only", "ee_gallery": "list", "ee_wearables": "list",
               "ee_brand_gallery": "list", "ee_homepage": "standard", "ee_one": "standard"}
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='ee'").fetchone()["id"]
            ids = {conn.execute("INSERT INTO provider_urls (provider_id, name, url, page_type, enabled) "
                                "VALUES (?,?,?,?,0)", (pid, k, f"https://ee.co.uk/{k}", k)).lastrowid: new
                   for k, new in old.items()}
        try:
            db.init_db()
            with db.get_db() as conn:
                for uid, new in ids.items():
                    row = conn.execute("SELECT page_type FROM provider_urls WHERE id=?", (uid,)).fetchone()
                    self.assertEqual(row["page_type"], new)
        finally:
            with db.get_db() as conn:
                for uid in ids:
                    conn.execute("DELETE FROM provider_urls WHERE id=?", (uid,))

    def test_ee_screenshots_are_named_like_tesco(self):
        from providers.ee import bridge
        bridge.start_page({"name": "iPhone 17 (256GB)", "page_type": "product"}, "phone_journey")
        self.assertEqual(bridge.describe("phone_journey_12m_upfront_30"),
                         ("iPhone 17 (256GB) 12 months upfront £30", "upfront"))
        self.assertEqual(bridge.describe("phone_journey_basket"), ("iPhone 17 (256GB) basket", "basket"))
        bridge.start_page({"name": "Homepage", "page_type": "standard"}, "homepage")
        self.assertEqual(bridge.describe("homepage"), ("homepage", "homepage"))
        self.assertEqual(bridge.describe("homepage_banner_02"), ("homepage banner 1 slide 2", "banners"))
        self.assertEqual(bridge.describe("homepage_menu_02_sim_only"), ("menu SIM only", "menu"))

    def test_vodafone_urls_pick_the_script(self):
        from providers.vodafone import script_for
        scripts = {name: script_for({"url": url, "page_type": page_type})
                   for name, url, page_type in urls_of("vodafone")}
        self.assertEqual(scripts["Homepage"][0], "homepage")
        self.assertEqual(scripts["iPhone 17"][0], "phone")
        self.assertEqual(scripts["Galaxy S26"][0], "phone")
        self.assertEqual(scripts["Best SIM only deals"][0], "sim_plans")
        self.assertEqual(scripts["Vodafone Basics"][0], "basics")
        self.assertEqual(scripts["Pay monthly phones"][0], "product_list")
        self.assertEqual(scripts["Samsung phones"][2]["brand"], "samsung")
        # every standard page of the list has its own steps; none falls back to the general capture
        self.assertNotIn("page", [prefix for _, prefix, _ in scripts.values()])

    def test_vodafone_is_a_separate_provider(self):
        from providers import get_provider
        with db.get_db() as conn:
            p = conn.execute("SELECT * FROM providers WHERE key='vodafone'").fetchone()
            rows = db.get_urls(conn, p["id"])
        self.assertEqual(p["name"], "Vodafone")
        self.assertEqual(len(get_provider("vodafone").jobs([dict(r) for r in rows], {})), len(rows))
        self.assertTrue(all(r["page_type"] in db.page_types("vodafone") for r in rows))
        page = self.client.get("/provider/vodafone").get_data(as_text=True)
        self.assertIn("Product list", page)
        self.assertNotIn("Pay as you go SIM</option>", page)
        sample = self.client.get("/provider/vodafone/urls/sample.csv")
        self.assertEqual(sample.status_code, 200)
        self.assertIn("vodafone.co.uk", sample.get_data(as_text=True))

    def test_vodafone_screenshots_are_named_like_tesco(self):
        from providers.vodafone import bridge
        bridge.run_state.reset({"name": "iPhone 17", "url": "x"}, "phone")
        self.assertEqual(bridge.describe("build_your_plan_24_months_upfront_50"),
                         ("iPhone 17 build your plan 24 months upfront £50", "upfront"))
        self.assertEqual(bridge.describe("basket"), ("iPhone 17 basket", "basket"))
        bridge.run_state.reset({"name": "Homepage", "url": "x"}, "homepage")
        self.assertEqual(bridge.describe("homepage"), ("homepage", "homepage"))
        self.assertEqual(bridge.describe("homepage_banner_02"), ("homepage banner slide 2", "banners"))
        self.assertEqual(bridge.describe("homepage_menu_02_sim_only"), ("menu SIM only", "menu"))

    def test_pages_render(self):
        for path in ("/", "/provider/tesco", "/runs", "/gallery"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get("/provider/nope").status_code, 404)

    def test_gallery_and_run_fancybox_rendering(self):
        with db.get_db() as conn:
            p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
            cur = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                "VALUES (?, '2026-12-09T10:00:00Z', 'done', '2026-12-09/tesco', 2, 0, '2026-12-09')",
                (p["id"],),
            )
            run_id = cur.lastrowid
            conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?, 1, '001_homepage_homepage.png', 'homepage', 'homepage', 'https://www.tescomobile.com/', 0, '2026-12-09T10:00:01Z')",
                (run_id,),
            )
            conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?, 2, '002_urls_shop-page.png', 'Shop page', 'urls', 'https://www.tescomobile.com/shop', 0, '2026-12-09T10:00:02Z')",
                (run_id,),
            )

        try:
            run_resp = self.client.get(f"/runs/{run_id}")
            self.assertEqual(run_resp.status_code, 200)
            html = run_resp.get_data(as_text=True)
            self.assertIn("fancybox.umd.js", html)
            self.assertIn("fancybox.css", html)
            self.assertIn(f'data-fancybox="run-{run_id}"', html)
            self.assertIn("Shop page", html)
            self.assertIn('id="run-view-toggle"', html)
            self.assertIn('data-grid-id="gallery"', html)

            status_resp = self.client.get(f"/runs/{run_id}/status.json")
            self.assertEqual(status_resp.status_code, 200)
            payload = status_resp.get_json()
            self.assertEqual(len(payload["shots"]), 2)
            self.assertEqual(payload["shots"][1]["url"], "https://www.tescomobile.com/shop")

            gal_resp = self.client.get(f"/gallery?run_id={run_id}&section=urls&q=Shop")
            self.assertEqual(gal_resp.status_code, 200)
            gal_html = gal_resp.get_data(as_text=True)
            self.assertIn('data-fancybox="gallery"', gal_html)
            self.assertIn("002_urls_shop-page.png", gal_html)
            self.assertNotIn("001_homepage_homepage.png", gal_html)
            self.assertNotIn('class="shot-file"', gal_html)
            self.assertIn('id="gallery-view-toggle"', gal_html)
            self.assertIn('data-view="grid"', gal_html)
            self.assertIn('data-view="list"', gal_html)

            prov_resp = self.client.get("/provider/tesco")
            self.assertEqual(prov_resp.status_code, 200)
            self.assertIn("Latest screenshots", prov_resp.get_data(as_text=True))
        finally:
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))

    def test_gallery_pagination_and_lazy_loading(self):
        with db.get_db() as conn:
            p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
            run_id = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                "VALUES (?, '2026-12-09T11:00:00Z', 'done', '2026-12-09/tesco', 135, 0, '2026-12-09')",
                (p["id"],),
            ).lastrowid
            for i in range(1, 136):
                conn.execute(
                    "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                    "VALUES (?, ?, ?, ?, 'urls', 'https://www.tescomobile.com/shop', 0, '2026-12-09T11:00:01Z')",
                    (run_id, i, f"{i:03d}_urls_page-{i}.png", f"Page {i}"),
                )

        try:
            p1 = self.client.get(f"/gallery?run_id={run_id}")
            self.assertEqual(p1.status_code, 200)
            html1 = p1.get_data(as_text=True)
            self.assertIn("Showing 1&ndash;120 of 135 screenshots", html1)
            self.assertIn("Page 1 of 2", html1)
            self.assertIn("data-src=", html1)
            self.assertIn("Page 120", html1)
            self.assertNotIn("Page 121", html1)
            for opt in ('<option value="120"', '<option value="180"', '<option value="240"'):
                self.assertIn(opt, html1)
            self.assertNotIn('<option value="60"', html1)

            p2 = self.client.get(f"/gallery?run_id={run_id}&page=2")
            self.assertEqual(p2.status_code, 200)
            html2 = p2.get_data(as_text=True)
            self.assertIn("Showing 121&ndash;135 of 135 screenshots", html2)
            self.assertIn("Page 121", html2)
            self.assertIn("Page 135", html2)

            p180 = self.client.get(f"/gallery?run_id={run_id}&per_page=180")
            self.assertEqual(p180.status_code, 200)
            self.assertIn("Showing 1&ndash;135 of 135 screenshots", p180.get_data(as_text=True))

            r1 = self.client.get(f"/runs/{run_id}")
            self.assertEqual(r1.status_code, 200)
            rhtml1 = r1.get_data(as_text=True)
            self.assertIn("Showing 1&ndash;120 of 135 screenshots", rhtml1)
            self.assertIn("Page 1 of 2", rhtml1)
            self.assertIn("Page 120", rhtml1)
            self.assertNotIn("Page 121", rhtml1)
            for opt in ('<option value="120"', '<option value="180"', '<option value="240"'):
                self.assertIn(opt, rhtml1)
            self.assertNotIn('<option value="60"', rhtml1)
            self.assertIn('data-pill-section="urls"', rhtml1)
            self.assertIn('<span class="pill-count">135</span>', rhtml1)

            r2 = self.client.get(f"/runs/{run_id}?page=2")
            self.assertEqual(r2.status_code, 200)
            rhtml2 = r2.get_data(as_text=True)
            self.assertIn("Showing 121&ndash;135 of 135 screenshots", rhtml2)
            self.assertIn("Page 121", rhtml2)
            self.assertIn("Page 135", rhtml2)

            r240 = self.client.get(f"/runs/{run_id}?per_page=240")
            self.assertEqual(r240.status_code, 200)
            self.assertIn("Showing 1&ndash;135 of 135 screenshots", r240.get_data(as_text=True))
        finally:
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))

    # ---- URL list with groups -------------------------------------------
    def _tesco_id(self, conn):
        return conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()["id"]

    def _new_group(self, name):
        with db.get_db() as conn:
            pid = self._tesco_id(conn)
            return conn.execute("INSERT INTO url_groups (provider_id, name, sort_order) VALUES (?,?,99)",
                                (pid, name)).lastrowid

    def _drop_group(self, gid):
        with db.get_db() as conn:
            conn.execute("DELETE FROM provider_urls WHERE group_id=?", (gid,))
            conn.execute("DELETE FROM url_groups WHERE id=?", (gid,))

    def _group_rows(self, gid):
        with db.get_db() as conn:
            return conn.execute("SELECT * FROM provider_urls WHERE group_id=? ORDER BY sort_order, id",
                                (gid,)).fetchall()

    def _save(self, groups, **extra):
        return self.client.post("/provider/tesco/urls/save", json=dict(groups=groups, **extra))

    @staticmethod
    def _row(name, url, uid=None, **flags):
        return dict({"id": uid, "name": name, "url": url, "enabled": True, "accordion": False, "colour": "", "storage": "",
                     "slider": False, "page_type": "standard"}, **flags)

    def test_seeded_urls_are_in_the_general_group(self):
        with db.get_db() as conn:
            pid = self._tesco_id(conn)
            gid = db.default_group_id(conn, pid)
            self.assertEqual(conn.execute("SELECT name FROM url_groups WHERE id=?", (gid,)).fetchone()[0], "General")
            groups = {r["id"] for r in conn.execute("SELECT id FROM url_groups WHERE provider_id=?", (pid,))}
            self.assertTrue(all(u["group_id"] in groups for u in db.get_urls(conn, pid)))

    def test_save_new_group_order_move_and_delete(self):
        created = []
        try:
            resp = self._save([
                {"id": None, "name": "Test A", "enabled": True,
                 "rows": [self._row("One", "https://example.test/1"), self._row("Two", "https://example.test/2"),
                          self._row("", "")]},  # an empty new row is ignored
                {"id": None, "name": "Test B", "enabled": True, "rows": []},
            ])
            self.assertEqual(resp.status_code, 200, resp.get_json())
            with db.get_db() as conn:
                ids = {r["name"]: r["id"] for r in conn.execute("SELECT * FROM url_groups WHERE name LIKE 'Test %'")}
            a, b = ids["Test A"], ids["Test B"]
            created = [a, b]
            one, two = self._group_rows(a)
            self.assertEqual((one["name"], two["name"]), ("One", "Two"))

            # B goes above A, "Two" moves into B, "One" is edited
            resp = self._save([
                {"id": b, "name": "Test B", "enabled": True,
                 "rows": [self._row("Two", two["url"], two["id"], page_type="product", slider=True)]},
                {"id": a, "name": "Test A", "enabled": True, "rows": [self._row("One!", one["url"], one["id"])]},
            ])
            self.assertEqual(resp.status_code, 200, resp.get_json())
            with db.get_db() as conn:
                pid = self._tesco_id(conn)
                names = [u["name"] for u in db.get_urls(conn, pid) if u["group_id"] in created]
            self.assertEqual(names, ["Two", "One!"])
            moved = self._group_rows(b)[0]
            self.assertEqual((moved["page_type"], moved["slider_shots"], moved["accordion_shots"]), ("product", 1, 0))

            # a disabled group is not captured
            self._save([{"id": a, "name": "Test A", "enabled": False, "rows": []}])
            with db.get_db() as conn:
                enabled = [u["name"] for u in db.get_urls(conn, self._tesco_id(conn), enabled_only=True)]
            self.assertIn("Two", enabled)
            self.assertNotIn("One!", enabled)

            # a group with pages cannot be deleted; an emptied one can
            resp = self._save([], deleted_groups=[a])
            self.assertEqual(resp.status_code, 400)
            resp = self._save([], deleted_groups=[a], deleted_rows=[one["id"]])
            self.assertEqual(resp.status_code, 200)
            with db.get_db() as conn:
                self.assertIsNone(conn.execute("SELECT 1 FROM url_groups WHERE id=?", (a,)).fetchone())
        finally:
            for gid in created:
                self._drop_group(gid)

    def test_rejected_save_changes_nothing(self):
        gid = self._new_group("Keep")
        try:
            resp = self._save([{"id": gid, "name": "Renamed", "enabled": True,
                                "rows": [self._row("Fine", "https://example.test/ok"), self._row("No URL", "")]}])
            self.assertEqual(resp.status_code, 400)
            self.assertIn("both a page name and a URL", resp.get_json()["error"])
            with db.get_db() as conn:
                self.assertEqual(conn.execute("SELECT name FROM url_groups WHERE id=?", (gid,)).fetchone()[0], "Keep")
            self.assertEqual(self._group_rows(gid), [])
        finally:
            self._drop_group(gid)

    def _import(self, gid, filename, content, mode="add"):
        return self.client.post(f"/provider/tesco/groups/{gid}/import", follow_redirects=True,
                                content_type="multipart/form-data",
                                data={"mode": mode, "file": (io.BytesIO(content), filename)})

    def test_import_csv_add_and_replace(self):
        gid = self._new_group("Imported")
        try:
            sample = self.client.get("/provider/tesco/urls/sample.csv")
            self.assertEqual(sample.status_code, 200)
            self.assertIn("attachment", sample.headers["Content-Disposition"])
            html = self._import(gid, "sample.csv", sample.data).get_data(as_text=True)
            self.assertIn("3 URL(s) imported", html)  # the same URL in two colours is two rows
            self.assertEqual([(r["name"], r["page_type"], r["colour"], r["storage"]) for r in self._group_rows(gid)],
                             [("Shop Apple Products", "standard", "", ""),
                              ("iPhone 17 Black 256GB", "product", "Black", "256GB"),
                              ("iPhone 17 White 256GB", "product", "White", "256GB")])

            # adding again skips what is already there; a repeated line in the file counts once
            more = b"Page name,URL\r\nNew,https://example.test/n\r\nNew,https://example.test/n\r\n" \
                   b"Old,https://www.tescomobile.com/shop/pay-monthly?manufacturer=Apple\r\n"
            html = self._import(gid, "more.csv", more).get_data(as_text=True)
            self.assertIn("1 URL(s) imported", html)
            self.assertIn("2 duplicate row(s) skipped", html)
            self.assertEqual([r["name"] for r in self._group_rows(gid)][-1], "New")

            self._import(gid, "more.csv", more, mode="replace")
            self.assertEqual([r["name"] for r in self._group_rows(gid)], ["New", "Old"])
        finally:
            self._drop_group(gid)

    def test_import_excel_and_bad_files(self):
        import openpyxl
        gid = self._new_group("Excel")
        try:
            wb = openpyxl.Workbook()
            wb.active.append(["Page name", "URL", "Type", "Color", "Variant"])
            wb.active.append(["SIM", "https://example.test/sim", "SIM only", None, 128])
            buf = io.BytesIO()
            wb.save(buf)
            self._import(gid, "list.xlsx", buf.getvalue())
            self.assertEqual([(r["name"], r["page_type"], r["colour"], r["storage"]) for r in self._group_rows(gid)],
                             [("SIM", "sim_only", "", "128")])

            # a bad file imports nothing, even in replace mode
            for filename, content, message in (
                ("a.csv", b"Page name,URL\nGood,https://example.test/g\nBad,not-a-url\n", "Row 3"),
                ("b.csv", b"Product,Variant\nPixel,128GB\n", "column titles"),
                ("c.csv", b"Page name,URL,Type\nX,https://example.test/x,Phone\n", "unknown type"),
                ("d.xlsx", b"not excel", "could not be opened"),
                ("e.txt", b"hello", "Only .csv and .xlsx"),
                ("f.csv", b"", "empty"),
            ):
                html = self._import(gid, filename, content, mode="replace").get_data(as_text=True)
                self.assertIn("Nothing was imported", html, filename)
                self.assertIn(message, html, filename)
                self.assertEqual([r["name"] for r in self._group_rows(gid)], ["SIM"], filename)
        finally:
            self._drop_group(gid)

    def test_screenshot_route_blocks_path_escape(self):
        self.assertEqual(self.client.get("/shots/..%2fdb.py").status_code, 404)

    def test_payg_page_type_and_retry_step(self):
        self.assertIn("payg", db.PAGE_TYPES)
        with db.get_db() as conn:
            p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
            uid = conn.execute(
                "INSERT INTO provider_urls (provider_id, name, url, enabled, sort_order, page_type) "
                "VALUES (?, 'Temp PAYG', 'https://example.test/payg', 1, 999, 'payg')",
                (p["id"],),
            ).lastrowid
            run_id = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                "VALUES (?, '2026-12-10T10:00:00Z', 'partial', '2026-12-10/tesco', 0, 1, '2026-12-10')",
                (p["id"],),
            ).lastrowid
            shot_id = conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?, 1, '', 'Temp PAYG [plan-10gb-data]', 'basket', 'https://example.test/payg', 1, '2026-12-10T10:00:01Z')",
                (run_id,),
            ).lastrowid
        import app as app_module
        calls = []
        orig_resume = app_module.runner.resume_run
        app_module.runner.resume_run = lambda rid, opts, drop_shot_id=None: calls.append((rid, opts, drop_shot_id))
        try:
            resp = self.client.post(f"/runs/{run_id}/retry", data={"shot_id": shot_id})
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(calls, [(run_id, {"sections": ["urls"], "pages": ["Temp PAYG"], "steps": ["plan-10gb-data"]}, shot_id)])
        finally:
            app_module.runner.resume_run = orig_resume
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))
                conn.execute("DELETE FROM provider_urls WHERE id=?", (uid,))

    def test_delete_single_and_selected_runs_removes_screenshots(self):
        def make_run(status, folder, filename):
            with db.get_db() as conn:
                p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
                rid = conn.execute(
                    "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                    "VALUES (?, '2026-12-10T12:00:00Z', ?, ?, 1, 0, '2026-12-10')",
                    (p["id"], status, folder),
                ).lastrowid
                conn.execute(
                    "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                    "VALUES (?, 1, ?, 'Shot', 'urls', 'https://example.test/', 0, '2026-12-10T12:00:01Z')",
                    (rid, filename),
                )
            folder_path = os.path.join(db.SCREENSHOT_DIR, *folder.split("/"))
            os.makedirs(folder_path, exist_ok=True)
            img_path = os.path.join(folder_path, filename)
            with open(img_path, "wb") as f:
                f.write(b"fake-png")
            return rid, folder_path, img_path

        r1, dir1, img1 = make_run("done", "2026-12-10/del-1", "001_urls_a.png")
        r2, dir2, img2 = make_run("done", "2026-12-10/del-2", "001_urls_b.png")
        r3, dir3, img3 = make_run("done", "2026-12-10/del-3", "001_urls_c.png")
        r_active, dir_act, img_act = make_run("running", "2026-12-10/del-active", "001_urls_d.png")

        try:
            # Delete controls appear on dashboard, provider page, run detail, and history
            self.assertIn(f"/runs/{r1}/delete", self.client.get("/").get_data(as_text=True))
            self.assertIn(f"/runs/{r1}/delete", self.client.get("/provider/tesco").get_data(as_text=True))
            self.assertIn(f"/runs/{r1}/delete", self.client.get(f"/runs/{r1}").get_data(as_text=True))
            self.assertIn("/runs/delete-selected", self.client.get("/runs").get_data(as_text=True))

            # Single delete removes DB records and folder/images, honors safe local next
            resp1 = self.client.post(f"/runs/{r1}/delete", data={"next": "/provider/tesco#runs"})
            self.assertEqual(resp1.status_code, 302)
            self.assertTrue(resp1.headers["Location"].endswith("/provider/tesco#runs"))
            self.assertFalse(os.path.exists(img1))
            self.assertFalse(os.path.exists(dir1))

            # External next URL is ignored
            resp_ext = self.client.post(f"/runs/{r2}/delete", data={"next": "//evil.example/x"})
            self.assertEqual(resp_ext.status_code, 302)
            self.assertTrue(resp_ext.headers["Location"].endswith("/runs"))
            self.assertFalse(os.path.exists(img2))

            # Bulk delete deletes finished r3 and skips active r_active
            resp_bulk = self.client.post("/runs/delete-selected", data={"run_id": [str(r3), str(r_active)]})
            self.assertEqual(resp_bulk.status_code, 302)
            self.assertFalse(os.path.exists(img3))
            self.assertFalse(os.path.exists(dir3))
            self.assertTrue(os.path.exists(img_act))

            with db.get_db() as conn:
                for rid in (r1, r2, r3):
                    self.assertIsNone(conn.execute("SELECT 1 FROM runs WHERE id=?", (rid,)).fetchone())
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM screenshots WHERE run_id=?", (rid,)).fetchone()[0], 0)
                self.assertIsNotNone(conn.execute("SELECT 1 FROM runs WHERE id=?", (r_active,)).fetchone())
        finally:
            import shutil
            shutil.rmtree(dir_act, ignore_errors=True)
            with db.get_db() as conn:
                for rid in (r1, r2, r3, r_active):
                    conn.execute("DELETE FROM runs WHERE id=?", (rid,))

    def test_download_run_zip(self):
        import io
        import shutil
        import zipfile

        folder = "2026-12-10/zip-test"
        folder_path = os.path.join(db.SCREENSHOT_DIR, *folder.split("/"))
        os.makedirs(folder_path, exist_ok=True)
        with open(os.path.join(folder_path, "001_urls_a.png"), "wb") as f:
            f.write(b"png-bytes-1")
        with open(os.path.join(folder_path, "002_basket_b.png"), "wb") as f:
            f.write(b"png-bytes-2")

        with db.get_db() as conn:
            p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
            rid = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                "VALUES (?, '2026-12-10T13:00:00Z', 'done', ?, 2, 0, '2026-12-10')",
                (p["id"], folder),
            ).lastrowid
            conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?, 1, '001_urls_a.png', 'A', 'urls', 'https://example.test/a', 0, '2026-12-10T13:00:01Z')",
                (rid,),
            )
            conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?, 2, '002_basket_b.png', 'B', 'basket', 'https://example.test/b', 0, '2026-12-10T13:00:02Z')",
                (rid,),
            )
            empty_rid = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                "VALUES (?, '2026-12-10T13:05:00Z', 'failed', '2026-12-10/zip-empty', 0, 0, '2026-12-10')",
                (p["id"],),
            ).lastrowid

        try:
            detail_html = self.client.get(f"/runs/{rid}").get_data(as_text=True)
            self.assertIn(f"/runs/{rid}/download", detail_html)
            self.assertIn("Download ZIP", detail_html)

            resp = self.client.get(f"/runs/{rid}/download")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.mimetype, "application/zip")
            self.assertIn(f"tesco-run-{rid}.zip", resp.headers.get("Content-Disposition", ""))
            with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
                self.assertEqual(zf.namelist(), ["001_urls_a.png", "002_basket_b.png"])
                self.assertEqual(zf.read("001_urls_a.png"), b"png-bytes-1")
                self.assertEqual(zf.read("002_basket_b.png"), b"png-bytes-2")

            empty_resp = self.client.get(f"/runs/{empty_rid}/download")
            self.assertEqual(empty_resp.status_code, 302)
            self.assertTrue(empty_resp.headers["Location"].endswith(f"/runs/{empty_rid}"))
            self.assertEqual(self.client.get("/runs/999999/download").status_code, 404)
        finally:
            shutil.rmtree(folder_path, ignore_errors=True)
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id IN (?, ?)", (rid, empty_rid))

    def test_thumbnails_pipeline_and_routes(self):
        import shutil
        from PIL import Image
        import thumbs

        folder = "2026-12-11/thumb-test"
        folder_path = os.path.join(db.SCREENSHOT_DIR, *folder.split("/"))
        os.makedirs(folder_path, exist_ok=True)
        src_path = os.path.join(folder_path, "001_urls_tall.png")
        Image.new("RGB", (800, 2000), color=(30, 90, 180)).save(src_path, format="PNG")

        try:
            # Before building: /thumb falls back to original PNG
            with self.client.get(f"/thumb/{folder}/001_urls_tall.png") as r_before:
                self.assertEqual(r_before.status_code, 200)
                self.assertEqual(r_before.mimetype, "image/png")

            st_before = self.client.get("/settings/thumbs/status.json").get_json()
            self.assertGreaterEqual(st_before["total_images"], 1)
            self.assertGreaterEqual(st_before["missing"], 1)

            settings_html = self.client.get("/settings").get_data(as_text=True)
            self.assertIn("Generate missing thumbnails", settings_html)
            self.assertIn('id="thumb-progress-fill"', settings_html)

            res = thumbs.build_missing()
            self.assertGreaterEqual(res["created"], 1)
            self.assertEqual(res["failed"], 0)
            self.assertEqual(res["missing"], 0)

            thumb_file = thumbs.thumb_path_for(folder_path, "001_urls_tall.png")
            self.assertTrue(os.path.isfile(thumb_file))
            self.assertTrue(os.path.isfile(os.path.join(folder_path, ".thumbs", ".done")))
            with Image.open(thumb_file) as im:
                self.assertEqual(im.format, "WEBP")
                self.assertEqual(im.size, (300, 255))

            # After building: /thumb serves WebP while /shots still serves original PNG
            with self.client.get(f"/thumb/{folder}/001_urls_tall.png") as r_after:
                self.assertEqual(r_after.status_code, 200)
                self.assertEqual(r_after.mimetype, "image/webp")
            with self.client.get(f"/shots/{folder}/001_urls_tall.png") as r_orig:
                self.assertEqual(r_orig.status_code, 200)
                self.assertEqual(r_orig.mimetype, "image/png")

            # Second run skips already-built thumbnails
            res2 = thumbs.build_missing()
            self.assertEqual(res2["created"], 0)

            start_resp = self.client.post("/settings/thumbs/start", headers={"X-Requested-With": "fetch"})
            self.assertEqual(start_resp.status_code, 200)
            self.assertIn("total_images", start_resp.get_json())
        finally:
            shutil.rmtree(folder_path, ignore_errors=True)

    def test_providers_page_and_dashboard_recent_limit(self):
        dash_html = self.client.get("/").get_data(as_text=True)
        self.assertIn('href="/providers"', dash_html)
        self.assertLessEqual(dash_html.count('class="pcard"'), 4)

        prov_list_html = self.client.get("/providers").get_data(as_text=True)
        self.assertIn("All configured providers", prov_list_html)
        self.assertIn('id="provider-sort"', prov_list_html)
        self.assertIn('value="name"', prov_list_html)
        self.assertIn('value="recent"', prov_list_html)
        for name in ("EE Limited", "SimpliSafe", "Sky", "Tapo", "Tesco Mobile", "Vodafone"):
            self.assertIn(name, prov_list_html)
        # Default order is alphabetical by name
        self.assertLess(prov_list_html.index("EE Limited"), prov_list_html.index("Vodafone"))

        # Dashboard orders the 4 cards by most recently run, and /providers?sort=recent orders all by latest run
        with db.get_db() as conn:
            provs = {r["key"]: r["id"] for r in conn.execute("SELECT id, key FROM providers").fetchall()}
            created = []
            for idx, key in enumerate(("vodafone", "sky", "tapo", "simplisafe", "tesco"), 1):
                rid = conn.execute(
                    "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                    "VALUES (?, ?, 'done', '2026-12-16/t', 1, 0, '2026-12-16')",
                    (provs[key], f"2099-01-01T00:0{idx}:00Z"),
                ).lastrowid
                created.append(rid)
        try:
            dhtml = self.client.get("/").get_data(as_text=True)
            self.assertEqual(dhtml.count('class="pcard"'), 4)
            # vodafone was oldest (00:01) of the 5, so tesco/simplisafe/tapo/sky appear, not vodafone card
            cards_section = dhtml.split('<div class="cards">', 1)[1].split('<section class="card">', 1)[0]
            for shown in ("Tesco Mobile", "SimpliSafe", "Tapo", "Sky"):
                self.assertIn(shown, cards_section)
            self.assertNotIn("Vodafone", cards_section)
            self.assertNotIn("EE Limited", cards_section)

            recent_list = self.client.get("/providers?sort=recent").get_data(as_text=True)
            r_rows = recent_list.split('<tbody id="providers-body">', 1)[1]
            self.assertLess(r_rows.index("Tesco Mobile"), r_rows.index("SimpliSafe"))
            self.assertLess(r_rows.index("SimpliSafe"), r_rows.index("Tapo"))
            self.assertLess(r_rows.index("Tapo"), r_rows.index("Vodafone"))
        finally:
            with db.get_db() as conn:
                for rid in created:
                    conn.execute("DELETE FROM runs WHERE id=?", (rid,))


if __name__ == "__main__":
    unittest.main()
