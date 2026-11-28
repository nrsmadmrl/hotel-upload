import csv
import json
import tempfile
import unittest
from pathlib import Path

import hotel_rules as hr


class HotelRulesTest(unittest.TestCase):
    def test_reads_stated_times_and_never_guesses(self):
        ok = json.dumps({"data": {"hotelRules": {"checkInTime": "14:00", "checkOutTime": "12:00"}}})
        self.assertEqual(hr.parse_rules(ok), ("14:00", "12:00"))
        self.assertEqual(hr.parse_rules(json.dumps({"data": {"hotelRules": {"checkInTime": "9.30"}}})),
                         ("09:30", None))
        for odd in ("", "24:00", "öğleden sonra", None, "14:00-16:00"):
            self.assertIsNone(hr.clock(odd))
        self.assertEqual(hr.parse_rules(json.dumps({"data": {}})), (None, None))
        self.assertEqual(hr.parse_rules("not json"), (None, None))

    def test_lists_latest_hotels_and_continues_after_read_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "obilet" / "2026-11-24" / "erzurum"
            folder.mkdir(parents=True)
            (folder / "hotels.csv").write_text(
                "region_id,hotel_id,seen_available\nerzurum,2,1\nerzurum,10,4\nerzurum,7,0\n", encoding="utf-8")
            (folder / "manifest.json").write_text(json.dumps({"region_id": "erzurum", "cycle_start": "2026-11-24"}),
                                                  encoding="utf-8")
            older = root / "obilet" / "2026-10-30" / "erzurum"
            older.mkdir(parents=True)
            (older / "hotels.csv").write_text("region_id,hotel_id,seen_available\nerzurum,2,3\n", encoding="utf-8")
            (older / "manifest.json").write_text(json.dumps({"region_id": "erzurum", "cycle_start": "2026-10-30"}),
                                                 encoding="utf-8")
            hotels = hr.latest_hotels(root, None)
            self.assertEqual(hotels, [("erzurum", "2"), ("erzurum", "10")])
            self.assertEqual(hr.latest_hotels(root, {"antalya"}), [])
            out = root / "obilet" / "hotel_rules.csv"
            rows = {("erzurum", "10"): dict(region_id="erzurum", hotel_id="10", check_in_time="14:00",
                                            check_out_time="", observed_at="x", http_status=200,
                                            source="obilet"),
                    ("erzurum", "2"): dict(region_id="erzurum", hotel_id="2", http_status=503)}
            hr.write_rules(out, rows)
            back = hr.read_rules(out)
            self.assertEqual(hr.remaining(hotels, back), [("erzurum", "2")])
            with open(out, encoding="utf-8") as handle:
                self.assertEqual([r["hotel_id"] for r in csv.DictReader(handle)], ["2", "10"])


if __name__ == "__main__":
    unittest.main()
