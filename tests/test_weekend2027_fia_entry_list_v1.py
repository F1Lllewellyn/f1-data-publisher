"""FIA entry list parser and mapping (offline; real 2026 Abu Dhabi document as fixture)."""
import datetime as dt
import hashlib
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
REF = {"PIA": "piastri", "NOR": "norris", "RUS": "russell", "ANT": "antonelli", "VER": "max_verstappen",
       "HAD": "hadjar", "LEC": "leclerc", "HAM": "hamilton", "ALB": "albon", "SAI": "sainz", "LIN": "arvid_lindblad",
       "LAW": "lawson", "STR": "stroll", "ALO": "alonso", "BEA": "bearman", "HUL": "hulkenberg", "BOR": "bortoleto",
       "GAS": "gasly", "COL": "colapinto", "PER": "perez", "BOT": "bottas"}
NUMS = {"piastri": 81, "norris": 1, "russell": 63, "antonelli": 12, "max_verstappen": 3, "hadjar": 6, "leclerc": 16,
        "hamilton": 44, "albon": 23, "sainz": 55, "arvid_lindblad": 41, "lawson": 30, "stroll": 18, "alonso": 14,
        "bearman": 87, "hulkenberg": 27, "bortoleto": 5, "gasly": 10, "colapinto": 43, "perez": 11, "bottas": 77}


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
        for tla, num, note in (("RUS", 63, "2"), ("HAD", 6, "1"), ("STR", 18, "4"), ("ALO", 14, "3"),
                               ("IWA", 36, "1"), ("VES", 72, "2"), ("CRA", 34, "3"), ("VAN", 35, "4")):
            self.assertEqual((by[tla]["car_number"], by[tla]["footnotes"]), (num, [note]), tla)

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
    def setUp(self):
        self.p = fia.parse_entry_list(pdf_bytes())
        self.source = {"kind": "FIA_ENTRY_LIST_DOCUMENT", "url": URL, "document_sha256": PDF_SHA,
                       "published_utc": "2026-12-04T06:25:00Z", "captured_utc": "2026-12-04T07:00:00Z"}

    def test_new_driver_is_hold(self):
        with self.assertRaises(fia.EntryListHold) as cm:
            fia.map_entry_list(self.p, REF, NUMS, 2026, 24, 1, self.source)
        self.assertIn("CAM", str(cm.exception))

    def test_full_mapping_excludes_reserves(self):
        ref = dict(REF, CAM="camara")
        el = fia.map_entry_list(self.p, ref, NUMS, 2026, 24, 1, self.source)
        self.assertEqual(len(el["entries"]), 22)
        self.assertNotIn(36, [e["car_number"] for e in el["entries"]])
        self.assertEqual(len(el["fp1_only_not_entrants"]), 4)
        src.validate_entry_list(el)

    def test_number_mismatch_is_hold(self):
        with self.assertRaises(fia.EntryListHold):
            fia.map_entry_list(self.p, dict(REF, CAM="camara"), dict(NUMS, hadjar=61), 2026, 24, 1, self.source)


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
