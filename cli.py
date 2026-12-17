"""Command-line runner: python cli.py list | python cli.py run tesco [--sections ...] [--limit N]"""
import argparse
import sys

import db
import runner
import thumbs


def main():
    ap = argparse.ArgumentParser(description="Provider screenshot tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list providers")
    t = sub.add_parser("thumbs", help="build missing screenshot thumbnails")
    t.add_argument("--rebuild", action="store_true", help="regenerate thumbnails for all screenshots")
    r = sub.add_parser("run", help="run a capture")
    r.add_argument("provider")
    r.add_argument("--list", dest="profile", choices=[*db.PROFILES, db.ALL_PROFILES], default=db.DEFAULT_PROFILE,
                   help="which URL list to capture (default: gpc)")
    r.add_argument("--sections", help="what to capture: urls")
    r.add_argument("--pages", help='only these URL-list entries, by page name, e.g. "Sim only products,Clubcard"')
    r.add_argument("--name", default="", help="a label to tell this run apart in the lists")
    r.add_argument("--steps", help="only these steps. Product page: page,offers,prices,full,basket. "
                                   "SIM only page: page, 12m (all of 12 months), 12m-list, 12m-unlimited-data, 12m-family. "
                                   "Pay as you go SIM page: page, offers, plan-<slug>")
    r.add_argument("--limit", type=int, help="only the first N URLs of the list")
    r.add_argument("--browsers", type=int, help="browsers working at the same time, 1-5 (default: the Settings page)")
    r.add_argument("--headed", action="store_true", help="show the browser")
    r.add_argument("--headless", action="store_true", help="hide the browser")
    args = ap.parse_args()

    db.init_db()
    if args.cmd == "thumbs":
        res = thumbs.build_missing(rebuild=args.rebuild)
        print(f"Thumbnails: {res['created']} created, {res['failed']} failed | "
              f"Ready: {res['ready']}/{res['total_images']} (missing: {res['missing']})")
        return 1 if res["failed"] else 0
    with db.get_db() as conn:
        if args.cmd == "list":
            for p in conn.execute("SELECT * FROM providers ORDER BY id"):
                n = conn.execute("SELECT COUNT(*) FROM provider_urls WHERE provider_id=?", (p["id"],)).fetchone()[0]
                print(f"{p['key']:10} {p['name']:20} {p['base_url']}  ({n} URLs)")
            return 0
        p = conn.execute("SELECT id FROM providers WHERE key=?", (args.provider,)).fetchone()
    if not p:
        print(f"Unknown provider '{args.provider}'. Try: python cli.py list")
        return 2
    options = {"profile": args.profile}
    if args.sections:
        options["sections"] = [s.strip() for s in args.sections.split(",") if s.strip()]
        bad = [s for s in options["sections"] if s != "urls"]
        if bad:
            print(f"Unknown section(s): {', '.join(bad)}")
            return 2
    if args.pages:
        options["pages"] = [x.strip() for x in args.pages.split(",") if x.strip()]
    if args.steps:
        options["steps"] = [x.strip() for x in args.steps.split(",") if x.strip()]
    if args.limit:
        options["limit"] = args.limit
    if args.browsers:
        options["browsers"] = args.browsers
    if args.headed:
        options["headless"] = False
    if args.headless:
        options["headless"] = True
    run_id = runner.start_run(p["id"], options, name=args.name)
    runner.wait_for_run(run_id)
    with db.get_db() as conn:
        run = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    print(db.local_log(run["log"]))
    print(f"Status: {run['status']} | Screenshots: {run['screenshot_count']} | "
          f"Errors: {run['error_count']} | Folder: screenshots/{run['folder']}")
    return {"done": 0, "partial": 1}.get(run["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
