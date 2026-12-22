"""FIA entry list parser and mapping (offline; real 2026 Abu Dhabi document as fixture)."""
import datetime as dt
import hashlib
import json
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts", "weekend_2027"))

import fia_entry_list_v1 as fia  # noqa: E402
import weekend_sources_v1 as src  # noqa: E402

PDF = os.path.join(REPO, "tests", "fixtures", "fia", "2026_abu_dhabi_grand_prix_-_entry_list.pdf")
PDF_SHA = "07feff9fa990b6cd299434a0da8783b6f3abcfecc617e511c8eaa102259c5ba0"
URL = "https://www.fia.com/system/files/decision-document/2026_abu_dhabi_grand_prix_-_entry_list.pdf"
LISTS = os.path.join(REPO, "data", "weekend_2027", "fia_entry_lists", "2026")
REG = os.path.join(REPO, "data", "weekend_2027", "registry", "jolpica_drivers_2026.json")
SOURCE = {"kind": "FIA_ENTRY_LIST_DOCUMENT", "url": URL, "document_sha256": PDF_SHA,
          "published_utc": "2026-12-04T06:25:00Z", "captured_utc": "2026-12-04T07:00:00Z"}


def register(drop=()):
    with open(REG) as f:
        payload = json.load(f)
    payload["MRData"]["DriverTable"]["Drivers"] = [d for d in payload["MRData"]["DriverTable"]["Drivers"]
                                                   if d.get("code") not in drop]
    return fia.DriverRegister().add_jolpica_drivers(payload, "test")


def parse_file(path):
    with open(path, "rb") as f:
        return fia.parse_entry_list(f.read())


def pdf_bytes():
    with open(PDF, "rb") as f:
        return f.read()


class TestParse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        b = pdf_bytes()
        assert hashlib.sha256(b).hexdigest() == PDF_SHA, "fixture changed"
        cls.p = fia.parse_entry_list(b)

    def test_sections(self):
        self.assertEqual(len(self.p["entrants"]), 22)
        self.assertEqual([r["tla"] for r in self.p["fp1_only"]], ["IWA", "VES", "CRA", "VAN"])

    def test_superscripts_are_footnotes_not_digits(self):
        by = {r["tla"]: r for r in self.p["entrants"] + self.p["fp1_only"]}
        # plain text extraction reads 632, 61, 184, 143, 136, 272, 334, 435
        for tla, raw, note in (("RUS", "63", "2"), ("HAD", "6", "1"), ("STR", "18", "4"), ("ALO", "14", "3"),
                               ("IWA", "36", "1"), ("VES", "72", "2"), ("CRA", "34", "3"), ("VAN", "35", "4")):
            self.assertEqual((by[tla]["raw_number"], by[tla]["footnotes"]), (raw, [note]), tla)

    def test_teams(self):
        got = {r["tla"]: fia.constructor_for(r["team_text"]) for r in self.p["entrants"]}
        self.assertEqual(got["LIN"], "rb")
        self.assertEqual(got["VER"], "red_bull")
        self.assertEqual(got["ALB"], "williams")
        self.assertEqual(got["PIA"], "mclaren")
        self.assertNotIn(None, got.values())

    def test_meta(self):
        self.assertEqual(self.p["meta"]["document"], "13")
        self.assertEqual(self.p["meta"]["time"], "10:25")


class TestMap(unittest.TestCase):
    def test_abu_dhabi_maps_22(self):
        el = fia.map_entry_list(parse_file(PDF), register(), 2026, 24, 1, SOURCE)
        self.assertEqual(len(el["entries"]), 22)
        self.assertEqual({e["tla"]: e["car_number"] for e in el["entries"]}["HAD"], 6)
        self.assertEqual(len(el["fp1_only_not_entrants"]), 4)

    def test_embedded_footnote_in_same_run(self):
        # Belgium 2026: Alonso's "14" + note "1" is one text run ("141"); the reserve row is small-font.
        p = parse_file(os.path.join(LISTS, "2026_belgian_grand_prix_-_entry_list.pdf"))
        self.assertEqual([r["tla"] for r in p["fp1_only"]], ["CRA"])
        el = fia.map_entry_list(p, register(), 2026, 10, 1290, SOURCE)
        alo = next(e for e in el["entries"] if e["tla"] == "ALO")
        self.assertEqual((alo["raw_number"], alo["car_number"]), ("141", 14))

    def test_hungary_five_embedded_footnotes(self):
        p = parse_file(os.path.join(LISTS, "2026_hungarian_grand_prix_-_entry_list.pdf"))
        el = fia.map_entry_list(p, register(), 2026, 11, 1291, SOURCE)
        got = {e["tla"]: (e["raw_number"], e["car_number"]) for e in el["entries"] if e["raw_number"] != str(e["car_number"])}
        self.assertEqual(got, {"ANT": ("121", 12), "COL": ("435", 43), "BOT": ("773", 77), "PIA": ("812", 81), "BEA": ("874", 87)})
        self.assertEqual([r["tla"] for r in p["fp1_only"]], ["VES", "FOR", "HER", "HIR", "ARO"])

    def test_unknown_driver_is_hold(self):
        with self.assertRaises(fia.EntryListHold) as cm:
            fia.map_entry_list(parse_file(PDF), register(drop={"CAM"}), 2026, 24, 1, SOURCE)
        self.assertIn("CAM", str(cm.exception))

    def test_number_not_confirmed_is_hold(self):
        reg = register()
        reg.by_tla["HAD"] = dict(reg.by_tla["HAD"], number=61)  # "6"+note "1": 61 is NOT a reading here
        with self.assertRaises(fia.EntryListHold):
            fia.map_entry_list(parse_file(PDF), reg, 2026, 24, 1, SOURCE)

    def test_conflicting_register_is_hold(self):
        reg = register()
        reg.add_jolpica_drivers({"MRData": {"DriverTable": {"Drivers": [
            {"code": "HAD", "driverId": "someone_else", "permanentNumber": "6"}]}}}, "conflict")
        with self.assertRaises(fia.EntryListHold):
            fia.map_entry_list(parse_file(PDF), reg, 2026, 24, 1, SOURCE)

    def test_team_count_check(self):
        p = parse_file(PDF)
        p["entrants"] = p["entrants"][:-1]  # a dropped row must never pass as a 21-car list
        with self.assertRaises(fia.EntryListHold) as cm:
            fia.map_entry_list(p, register(), 2026, 24, 1, SOURCE)
        self.assertIn("exactly 2", str(cm.exception))

    def test_new_to_model_flag(self):
        el = fia.map_entry_list(parse_file(PDF), register(), 2026, 24, 1, SOURCE, prior_drivers=frozenset({"norris"}))
        self.assertIn("rafael_camara", el["new_to_model"])
        self.assertNotIn("norris", el["new_to_model"])

    def test_number_candidates(self):
        self.assertEqual(fia.number_candidates("141"), [14, 41])
        self.assertEqual(fia.number_candidates("61"), [1, 6, 61])
        self.assertEqual(fia.number_candidates("5"), [5])

    def test_published_utc(self):
        self.assertEqual(fia.published_utc({"date": "17 July 2026", "time": "11:55"}, "02:00:00"), "2026-07-17T09:55:00Z")
        self.assertEqual(fia.published_utc({"date": "01 May 2026", "time": "10:02"}, "-04:00:00"), "2026-05-01T14:02:00Z")


class TestCapture(unittest.TestCase):
    def test_capture_with_fake_fetch(self):
        page = ('<a href="/system/files/decision-document/2026_abu_dhabi_grand_prix_-_entry_list.pdf">x</a>'
                '<a href="/system/files/decision-document/2026_qatar_grand_prix_-_entry_list.pdf">y</a>').encode()
        def fetch(url):
            return page if "championship" in url else pdf_bytes()
        t = iter([dt.datetime(2026, 12, 4, 6, 59, tzinfo=dt.timezone.utc), dt.datetime(2026, 12, 4, 7, 0, tzinfo=dt.timezone.utc)])
        cap = fia.capture_entry_list("abu_dhabi", clock=lambda: next(t), fetch=fetch)
        self.assertEqual(cap["url"], URL)
        self.assertEqual(cap["document_sha256"], PDF_SHA)
        self.assertEqual(cap["captured_utc"], "2026-12-04T07:00:00Z")

    def test_missing_or_ambiguous_link_is_hold(self):
        with self.assertRaises(fia.EntryListHold):
            fia.capture_entry_list("monaco", fetch=lambda u: b"<html></html>")


if __name__ == "__main__":
    unittest.main()
