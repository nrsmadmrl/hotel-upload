"""obilet hotel check-in and check-out times (Rotelio N12, #56).

A hotel's detail page POSTs {} to /json/otel/getproductinfo/<hotel id>, whose data.hotelRules
holds checkInTime and checkOutTime ("14:00"). These are hotel facts, not prices, so one
reading per hotel is enough. This reads them for every hotel seen with a price in any
collected cycle (the hotels Rotelio imports), from one open obilet page like the detail page does, and keeps them in
<data>/obilet/hotel_rules.csv:

    region_id hotel_id check_in_time check_out_time observed_at http_status source

A time obilet does not state, or states in another form, stays blank (never guessed).
Hotels already read with HTTP 200 are skipped, so the next run continues. Paced (gap
seconds between requests) with a fresh session every few minutes; a refusal (401/403/429)
or three failures in a row ends the run.

    python hotel_rules.py --data DIR [--budget 800] [--gap 6] [--region all]
"""

import argparse
import csv
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")
SITE = "https://www.obilet.com"
FIELDS = "region_id hotel_id check_in_time check_out_time observed_at http_status source".split()
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
BLOCK_STATUS = (401, 403, 429)

GET_JS = """async (path) => {
  const t0 = performance.now();
  try {
    const r = await fetch(path, {method: "POST", credentials: "include",
      headers: {"content-type": "application/json", "x-correlation-id": ""}, body: "{}"});
    return {status: r.status, ms: performance.now() - t0, text: await r.text()};
  } catch (e) {
    return {status: null, ms: performance.now() - t0, text: String(e)};
  }
}"""


# ---------------- parsing and files (no network, tested offline) ----------------

def clock(value):
    """'14:00' -> '14:00'; '9:30' -> '09:30'; anything else -> None."""
    text = str(value or "").strip().replace(".", ":")
    if re.fullmatch(r"\d:[0-5]\d", text):
        text = "0" + text
    return text if TIME.match(text) else None


def parse_rules(text):
    """(check_in_time, check_out_time) from a getproductinfo response; None when not stated."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None, None
    rules = ((data or {}).get("data") or {}).get("hotelRules") or {}
    return clock(rules.get("checkInTime")), clock(rules.get("checkOutTime"))


def latest_hotels(data_dir, regions):
    """[(region_id, hotel_id)] of every hotel seen with a price in any collected cycle, the
    hotels Rotelio imports, each once and newest cycle first."""
    root = Path(data_dir) / "obilet"
    seen, out = set(), []
    for manifest in sorted(root.glob("*/*/manifest.json"), reverse=True):
        info = json.loads(manifest.read_text(encoding="utf-8"))
        region_id = info.get("region_id") or manifest.parent.name
        if "cycle_start" not in info or (regions and region_id not in regions):
            continue
        with open(manifest.parent / "hotels.csv", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                key = (region_id, row["hotel_id"])
                if key not in seen and int(row.get("seen_available") or 0) > 0:
                    seen.add(key)
                    out.append(key)
    return sorted(out, key=lambda k: (k[0], int(k[1]) if k[1].isdigit() else k[1]))


def read_rules(path):
    if not path.exists():
        return {}
    with open(path, encoding="utf-8", newline="") as handle:
        return {(r["region_id"], r["hotel_id"]): r for r in csv.DictReader(handle)}


def write_rules(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for key in sorted(rows, key=lambda k: (k[0], int(k[1]) if k[1].isdigit() else k[1])):
            writer.writerow({f: rows[key].get(f, "") for f in FIELDS})
    tmp.replace(path)


def remaining(hotels, rows):
    return [h for h in hotels if str((rows.get(h) or {}).get("http_status")) != "200"]


# ---------------- network ----------------

def run(args):
    from playwright.sync_api import sync_playwright

    out = Path(args.data) / "obilet" / "hotel_rules.csv"
    regions = None if args.region == "all" else set(args.region.split(","))
    hotels = latest_hotels(args.data, regions)
    rows = read_rules(out)
    todo = remaining(hotels, rows)
    if args.budget:
        todo = todo[: args.budget]
    print(f"{len(hotels)} hotels, {len(hotels) - len(remaining(hotels, rows))} already read, {len(todo)} this run")
    if not todo:
        return 0
    code, fails = 0, 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = page = None
        started = 0.0

        def fresh():
            nonlocal context, page, started
            if context:
                context.close()
            context = browser.new_context(locale="tr-TR", timezone_id="Europe/Istanbul",
                                          viewport={"width": 1366, "height": 900})
            page = context.new_page()
            page.goto(f"{SITE}/otel", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)
            started = time.monotonic()

        fresh()
        for index, (region_id, hotel_id) in enumerate(todo, 1):
            if time.monotonic() - started > args.session_minutes * 60:
                time.sleep(args.gap)
                fresh()
            elif index > 1:
                time.sleep(args.gap)
            try:
                res = page.evaluate(GET_JS, f"/json/otel/getproductinfo/{hotel_id}")
            except Exception as error:
                res = dict(status=None, text=f"{type(error).__name__}: {error}")
            check_in, check_out = parse_rules(res["text"]) if res["status"] == 200 else (None, None)
            rows[(region_id, hotel_id)] = dict(
                region_id=region_id, hotel_id=hotel_id, check_in_time=check_in or "",
                check_out_time=check_out or "", observed_at=datetime.now(TZ).isoformat(timespec="seconds"),
                http_status=res["status"] if res["status"] is not None else "", source="obilet")
            if index % 25 == 0:
                write_rules(out, rows)
                print(f"  {index}/{len(todo)}")
            if res["status"] in BLOCK_STATUS:
                print(f"::warning::obilet refused hotel {hotel_id} (HTTP {res['status']}); stopping, the next run continues")
                code = 3
                break
            fails = fails + 1 if res["status"] != 200 else 0
            if fails >= 3:
                print("::warning::three failures in a row; stopping")
                code = 2
                break
        browser.close()
    write_rules(out, rows)
    read = [r for r in rows.values() if str(r.get("http_status")) == "200"]
    stated = [r for r in read if r["check_in_time"] or r["check_out_time"]]
    print(f"read {len(read)} hotels; {len(stated)} state a time; remaining {len(remaining(hotels, rows))}")
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--data", required=True, help="the private data repository checkout")
    ap.add_argument("--region", default="all")
    ap.add_argument("--budget", type=int, default=800)
    ap.add_argument("--gap", type=float, default=6.0, help="seconds between requests")
    ap.add_argument("--session-minutes", type=float, default=8.0)
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
