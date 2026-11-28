"""One-off check for Rotelio N11 (#55): which airport coordinates reach the road network.

For each candidate point of the eight trip airports, asks the public FOSSGIS OSRM service
(the router Rotelio uses) for the nearest drivable road and a drive to the area centre
of the collector's region. Writes one JSON summary; one request per 1.1 seconds.

    python tools/airport_probe.py OUT_JSON
"""
import json
import sys
import time
import urllib.request

BASE = "https://routing.openstreetmap.de/routed-car"
REGIONS = {"AYT": "antalya", "ADB": "izmir_cesme", "BJV": "mugla_bodrum", "DLM": "mugla_fethiye",
           "TZX": "trabzon", "NAV": "nevsehir", "GZT": "gaziantep", "ERZ": "erzurum"}
CANDIDATES = {
    "AYT": [(36.8987, 30.8005), (36.9054, 30.8012), (36.8982, 30.7934), (36.9033, 30.7930)],
    "ADB": [(38.2924, 27.1570), (38.2893, 27.1517), (38.2918, 27.1491)],
    "BJV": [(37.2506, 27.6643), (37.2483, 27.6627), (37.2449, 27.6672)],
    "DLM": [(36.7131, 28.7925), (36.7149, 28.7869), (36.7119, 28.7836)],
    "TZX": [(40.9951, 39.7897), (40.9973, 39.7822), (40.9989, 39.7869)],
    "NAV": [(38.7719, 34.5345), (38.7731, 34.5296), (38.7756, 34.5307)],
    "GZT": [(36.9472, 37.4787), (36.9449, 37.4743), (36.9431, 37.4717)],
    "ERZ": [(39.9565, 41.1702), (39.9532, 41.1691), (39.9529, 41.1748)],
}


def get(url):
    time.sleep(1.1)
    req = urllib.request.Request(url, headers={"User-Agent": "rotelio-airport-probe (course project)"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def main(out):
    regions = {r["region_id"]: r for r in json.load(open("hotels/obilet_regions.json"))["regions"]}
    report = {}
    for code, points in CANDIDATES.items():
        center = regions[REGIONS[code]]["center"]
        lat, lon = (center["lat"], center["lon"]) if isinstance(center, dict) else center
        rows = []
        for plat, plon in points:
            row = {"point": [plat, plon]}
            try:
                near = get(f"{BASE}/nearest/v1/driving/{plon},{plat}?number=1")
                wp = near["waypoints"][0]
                row.update(snap_m=round(wp["distance"]), road=wp.get("name"), snapped=wp["location"][::-1])
                route = get(f"{BASE}/route/v1/driving/{plon},{plat};{lon},{lat}?overview=false")
                r = route["routes"][0]
                row.update(km=round(r["distance"] / 1000, 1), minutes=round(r["duration"] / 60),
                           start_snap_m=round(route["waypoints"][0]["distance"]))
            except Exception as error:
                row["error"] = f"{type(error).__name__}: {error}"
            rows.append(row)
        report[code] = {"region": REGIONS[code], "center": [lat, lon], "candidates": rows}
        print(code, rows)
    json.dump(report, open(out, "w"), ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main(sys.argv[1])
