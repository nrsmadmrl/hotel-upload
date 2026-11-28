"""Does obilet state a hotel's check-in and check-out times? (Rotelio N12, #56)

Opens one results page per region like a visitor, then the detail pages of a few hotels
listed there, and records only what answers the question:
  - every key of one hotel object in the results JSON (are there time fields?)
  - the background JSON calls a detail page makes (URL, status, top-level keys)
  - each JSON value and page-text line that mentions check-in/out or giriş/çıkış, with the
    hours found in it

Writes one summary JSON, no prices and no whole pages. Paced like the collector (30 s
between pages); a refusal stops the probe.

    python obilet_times_probe.py --out DIR [--regions antalya,erzurum] [--hotels 3]
"""

import argparse
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

import obilet

TZ = ZoneInfo("Europe/Istanbul")
TIME_WORDS = re.compile(r"check[\s_-]?in|check[\s_-]?out|giri[sş]|[cç][ıi]k[ıi][sş]|checkin|checkout", re.I)
HOUR = re.compile(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b")
GAP_SECONDS = 30


def walk(value, path=""):
    """Yield (path, scalar) for every scalar in a JSON value."""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from walk(inner, f"{path}.{key}" if path else key)
    elif isinstance(value, list):
        for index, inner in enumerate(value[:50]):
            yield from walk(inner, f"{path}[{index}]")
    else:
        yield path, value


def time_mentions(data):
    """JSON paths whose key or text mentions check-in/out, with the hours they contain."""
    found = []
    for path, value in walk(data):
        text = "" if value is None else str(value)
        if TIME_WORDS.search(path) or TIME_WORDS.search(text[:300]):
            found.append(dict(path=path, value=text[:200], hours=[":".join(h) for h in HOUR.findall(text)]))
    return found[:40]


def text_mentions(page):
    try:
        body = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
    except Exception:
        return []
    lines = [line.strip() for line in body.splitlines() if TIME_WORDS.search(line)]
    return [dict(line=line[:200], hours=[":".join(h) for h in HOUR.findall(line)]) for line in lines[:30]]


def blocked(page, response):
    if response is not None and response.status in obilet.BLOCK_STATUS:
        return True
    try:
        body = (page.evaluate("() => document.body ? document.body.innerText.slice(0, 4000) : ''") or "").lower()
    except Exception:
        return False
    return any(t in body for t in obilet.BLOCK_TEXT)


def probe_detail(page, url):
    calls = []

    def on_response(resp):
        if "json" not in (resp.headers.get("content-type") or "") or len(calls) >= 40:
            return
        entry = dict(url=resp.url.split("?")[0][:200], status=resp.status)
        if "getproductinfo" in resp.url:
            req = resp.request
            entry["request"] = dict(full_url=resp.url[:400], method=req.method,
                                    headers={k: v for k, v in req.headers.items()
                                             if k.lower() not in ("cookie", "authorization")},
                                    post_data=(req.post_data or "")[:400])
        try:
            data = resp.json()
            entry["keys"] = sorted(data.keys())[:60] if isinstance(data, dict) else type(data).__name__
            entry["time_mentions"] = time_mentions(data)
        except Exception as error:
            entry["error"] = type(error).__name__
        calls.append(entry)

    page.on("response", on_response)
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(8000)
        if blocked(page, response):
            return dict(url=url, blocked=True)
        return dict(url=url, status=response.status if response else None, final_url=page.url,
                    page_time_lines=text_mentions(page), json_calls=calls)
    finally:
        page.remove_listener("response", on_response)


def detail_links(page, ids, limit):
    """Links on the results page that name one of the listed hotels' IDs, plus a sample of
    hotel-looking links so the URL shape is visible even when none match."""
    hrefs = page.evaluate(
        "() => [...document.querySelectorAll('a[href]')].map(a => a.href)"
    ) or []
    unique = list(dict.fromkeys(hrefs))
    matched = [h for h in unique if any(re.search(rf"(?<!\d){i}(?!\d)", h) for i in ids)]
    sample = [h for h in unique if "/otel" in h][:25]
    return matched[:limit], sample


def card_targets(page, limit):
    """When cards are not links: open the first cards by clicking and note where they go."""
    found = []
    cards = page.locator("[class*=hotel-item], [class*=HotelItem], [class*=hotel-card], [data-id]")
    for index in range(min(cards.count(), limit)):
        try:
            with page.context.expect_page(timeout=8000) as opened:
                cards.nth(index).click(timeout=5000)
            new = opened.value
            new.wait_for_load_state("domcontentloaded", timeout=30000)
            found.append(new.url)
            new.close()
        except Exception as error:
            found.append(f"no new tab: {type(error).__name__}; page now {page.url}")
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--regions", default="antalya,erzurum,nevsehir")
    ap.add_argument("--hotels", type=int, default=3)
    ap.add_argument("--url", default="", help="probe only this hotel detail page")
    args = ap.parse_args(argv)
    if args.url:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_context(locale="tr-TR", timezone_id="Europe/Istanbul").new_page()
            report = dict(probed_at=datetime.now(TZ).isoformat(timespec="seconds"),
                          details=[probe_detail(page, args.url)])
            browser.close()
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"times_probe_url_{datetime.now(TZ):%Y%m%d_%H%M}.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"wrote {path}")
        return
    cfg = obilet.load_config()
    wanted = args.regions.split(",")
    regions = [r for r in cfg["regions"] if r["region_id"] in wanted]
    check_in = date.today() + timedelta(days=14)
    stay = dict(check_in_date=check_in.isoformat(), check_out_date=(check_in + timedelta(days=1)).isoformat(),
                nights=1, adults=2, kind="night")
    report = dict(probed_at=datetime.now(TZ).isoformat(timespec="seconds"), stay=stay, regions=[])
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(locale="tr-TR", timezone_id="Europe/Istanbul",
                                      viewport={"width": 1366, "height": 900})
        page = context.new_page()
        first = True
        for region in regions:
            if not first:
                time.sleep(GAP_SECONDS)
            first = False
            res = obilet.navigate_and_capture(page, region, stay)
            entry = dict(region_id=region["region_id"], results_status=res["status"])
            if res["status"] in obilet.BLOCK_STATUS:
                entry["stopped"] = "refused"
                report["regions"].append(entry)
                break
            try:
                data = json.loads(res["text"]) if res["status"] == 200 else None
            except ValueError:
                data = None
            if data is not None:
                entry["results_time_mentions"] = time_mentions(data)
                sample = None
                stack = [data]
                while stack and sample is None:
                    node = stack.pop()
                    if isinstance(node, dict):
                        if "id" in node and "name" in node and ("stars" in node or "averageScore" in node):
                            sample = node
                        else:
                            stack.extend(node.values())
                    elif isinstance(node, list):
                        stack.extend(node)
                entry["hotel_object_keys"] = sorted(sample.keys()) if sample else None
            ids = []
            for item in (data or {}).get("data", {}).get("searchHotel", []) if isinstance(data, dict) else []:
                hotel_id = (item.get("hotel") or item).get("id") if isinstance(item, dict) else None
                if hotel_id:
                    ids.append(str(hotel_id))
            entry["listed_ids"] = ids[:10]
            page.wait_for_timeout(4000)
            links, sample_links = detail_links(page, ids, args.hotels)
            entry["detail_links"] = links
            entry["sample_hotel_links"] = sample_links
            if not links:
                entry["card_targets"] = card_targets(page, args.hotels)
                links = [u for u in entry["card_targets"] if u.startswith("http")]
                entry["detail_links"] = links
            entry["details"] = []
            for url in entry["detail_links"]:
                time.sleep(GAP_SECONDS)
                result = probe_detail(page, url)
                entry["details"].append(result)
                if result.get("blocked"):
                    entry["stopped"] = "refused"
                    break
            report["regions"].append(entry)
            if entry.get("stopped"):
                break
        browser.close()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"times_probe_{datetime.now(TZ):%Y%m%d_%H%M}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    found = any(d.get("page_time_lines") or any(c.get("time_mentions") for c in d.get("json_calls", []))
                for r in report["regions"] for d in r.get("details", []))
    print(f"wrote {path}; time mentions on detail pages: {found}")


if __name__ == "__main__":
    main()
