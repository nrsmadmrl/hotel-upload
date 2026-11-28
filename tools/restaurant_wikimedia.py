"""One-off search for Rotelio #88: freely licensed photos of the bundled restaurants.

Asks Wikidata for eating places in Türkiye that have an image (P18) and a coordinate, keeps
those within 150 m of a Rotelio restaurant whose name matches, and reads each file's author
and licence from Wikimedia Commons. Writes one JSON summary of the matches.

    python tools/restaurant_wikimedia.py OUT_JSON
"""
import json
import math
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

UA = {"User-Agent": "rotelio-restaurant-photos/1.0 (course project; https://github.com/nrsmadmrl/hotel-upload)"}
SPARQL = """
SELECT ?item ?itemLabel ?coord ?image WHERE {
  VALUES ?type { wd:Q11707 wd:Q30022 wd:Q1631129 wd:Q5307737 wd:Q1043639 wd:Q3343298 wd:Q2207288 wd:Q1501212 wd:Q856584 }
  ?item wdt:P31/wdt:P279* ?type; wdt:P17 wd:Q43; wdt:P625 ?coord; wdt:P18 ?image.
  SERVICE wikibase:label { bd:serviceParam wikibase:language "tr,en". }
}"""


def get(url):
    for attempt in range(4):
        time.sleep(0.5 + 5 * attempt)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return json.loads(r.read())
        except (OSError, ValueError) as error:
            print("retry", attempt + 1, type(error).__name__, error)
    return {}


def norm(text):
    text = unicodedata.normalize("NFKD", text.lower().replace("ı", "i"))
    return re.sub(r"[^a-z0-9 ]", " ", "".join(c for c in text if not unicodedata.combining(c))).split()


def metres(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def main(out):
    restaurants = json.load(open("tools/restaurants.json", encoding="utf-8"))
    rows = get("https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(SPARQL)).get("results", {}).get("bindings", [])
    print("wikidata eating places with images:", len(rows))
    stop = {"restaurant", "restoran", "restorani", "lokantasi", "lokanta", "cafe", "kafe", "ve", "the"}
    matches = []
    for row in rows:
        lon, lat = map(float, re.findall(r"[-\d.]+", row["coord"]["value"])[:2])
        label = row["itemLabel"]["value"]
        words = set(norm(label)) - stop
        for r in restaurants:
            d = metres((lat, lon), (r["latitude"], r["longitude"]))
            if d <= 150 and words & (set(norm(r["name"])) - stop):
                matches.append({"place_id": r["place_id"], "name": r["name"], "wikidata": row["item"]["value"],
                                "label": label, "metres": round(d), "image": row["image"]["value"]})
    print("wikidata matches:", len(matches))
    seen = {m["place_id"] for m in matches}
    for r in restaurants:
        if r["place_id"] in seen:
            continue
        words = {w for w in norm(r["name"]) if len(w) > 2} - stop
        if not words:
            continue
        found = get("https://commons.wikimedia.org/w/api.php?action=query&format=json&list=geosearch"
                    f"&gscoord={r['latitude']}|{r['longitude']}&gsradius=100&gsnamespace=6&gslimit=50")
        for g in found.get("query", {}).get("geosearch", []):
            title_words = set(norm(g["title"][5:].rsplit(".", 1)[0]))
            if len(words & title_words) >= min(2, len(words)):
                matches.append({"place_id": r["place_id"], "name": r["name"], "wikidata": None,
                                "label": g["title"], "metres": round(g["dist"]),
                                "image": "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(g["title"])})
                break
    print("matches:", len(matches))
    for m in matches:
        title = "File:" + urllib.parse.unquote(m["image"].rsplit("/", 1)[-1])
        info = get("https://commons.wikimedia.org/w/api.php?action=query&format=json&prop=imageinfo"
                   "&iiprop=url|extmetadata&iiurlwidth=960&titles=" + urllib.parse.quote(title))
        page = next(iter(info.get("query", {}).get("pages", {}).values()), {})
        if not page.get("imageinfo"):
            continue
        ii = page["imageinfo"][0]
        meta = ii.get("extmetadata", {})
        pick = lambda k: re.sub("<[^>]+>", "", (meta.get(k) or {}).get("value", "")).strip()
        m.update(url=ii.get("thumburl") or ii["url"], page_url=ii["descriptionurl"], artist=pick("Artist"),
                 license=pick("LicenseShortName"), license_url=pick("LicenseUrl") or None)
    json.dump(matches, open(out, "w"), ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main(sys.argv[1])
