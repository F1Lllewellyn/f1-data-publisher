"""FIA entry list: fetch, parse and map to model IDs (2027 path; Q5 "FIA entry list before FP1").

EXPERIMENTAL_OFFLINE_NOT_PROMOTED. Not scheduled or wired to a workflow.

Why car numbers are never taken at face value: the FIA PDF marks some car
numbers with a superscript footnote digit, and it does so in two ways. Sometimes
the digit is a separate small-font text run (2026 Abu Dhabi: Russell 63 + note 2,
Hadjar 6 + note 1, which plain text reads as "632" and "61"). Sometimes it sits
inside the same run as the number (2026 Belgium: Alonso reads "141"), or the whole
row is set in the small font (Belgium reserve Crawford). So the parser keeps every
row, records separate small digits as footnotes, and gives each row its possible
numbers (the raw digits, or the raw digits with one footnote digit removed from
either end). ``map_entry_list`` then picks the number the driver register confirms
for that driver code. A driver the register does not know, a number it does not
confirm, an unknown team, or a list that is not N teams x 2 cars is a HOLD, so the
weekend is MISSED rather than run on a guessed roster.

Two sections are kept apart: race entrants, and drivers who "may also take part
in FP1" (reserves). Only race entrants form the forecast roster (C04).
"""
import datetime as dt
import hashlib
import io
import re
import urllib.parse

import weekend_sources_v1 as src

FIA_BASE = "https://www.fia.com"
CHAMPIONSHIP_PAGE = FIA_BASE + "/documents/championships/fia-formula-one-world-championship-14"
PARSER_ID = "fia_entry_list_parser_v1"
FP1_MARKER = "may also take part in"
SUPERSCRIPT_RATIO = 0.8
ROW = re.compile(r"^(\d{1,3})\s+([A-Z]{3})\s+(.+?)\s+([A-Z]{3})\s+(.+)$")
# Earliest match in the team text wins ("Visa Cash App Racing Bulls ... Red Bull Ford" -> rb).
TEAM_PATTERNS = (("McLaren", "mclaren"), ("Mercedes", "mercedes"), ("Racing Bulls", "rb"), ("Red Bull", "red_bull"),
                 ("Ferrari", "ferrari"), ("Williams", "williams"), ("Aston Martin", "aston_martin"), ("Haas", "haas"),
                 ("Audi", "audi"), ("Alpine", "alpine"), ("Cadillac", "cadillac"))
LINK_PATH = re.compile(r"^/system/files/decision-document/[^/]*entry[_ ]list[^/]*\.pdf$", re.I)
# Jolpica race name -> FIA heading wording, where they differ. Reviewed additions only; a mismatch HOLDs.
EVENT_ALIASES = {}
LINK = re.compile(r'href="(/system/files/decision-document/[^"]*entry[_ ]list[^"]*\.pdf)"', re.I)


def norm_heading(text):
    """Letters and digits only, upper case: '2026\xa0B E L G I A N  G R A N D  P R I X' -> '2026BELGIANGRANDPRIX'."""
    import unicodedata
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]", "", t.upper())


class EntryListHold(RuntimeError):
    """The document cannot be turned into a trustworthy roster."""


def _mult(a, b):
    return [a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2],
            a[2] * b[1] + a[3] * b[3], a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5]]


def pdf_chunks(pdf_bytes):
    """(page, text, effective_font_size, x, y) for every text run in the PDF."""
    import pypdf  # imported here so the rest of the pipeline needs no PDF library
    out = []
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
    for pno, page in enumerate(reader.pages):
        def visit(text, cm, tm, font, size, pno=pno):
            if text and text.strip():
                m = _mult(tm, cm)
                out.append((pno, text.strip(), float(size) * abs(m[3]), m[4], m[5]))
        page.extract_text(visitor_text=visit)
    return out


def lines_from_chunks(chunks):
    """Group body-size runs into lines; attach superscript digits to the nearest line as footnotes."""
    if not chunks:
        raise EntryListHold("PDF has no text")
    sizes = sorted(round(c[2], 1) for c in chunks)
    body = max(set(sizes), key=sizes.count)
    lines, notes = {}, []
    for pno, text, size, x, y in chunks:
        if size < SUPERSCRIPT_RATIO * body and text.isdigit() and len(text) <= 2:
            notes.append((pno, text, x, y))
            continue
        key = (pno, round(y))
        near = next((k for k in lines if k[0] == pno and abs(k[1] - y) <= 2), key)
        lines.setdefault(near, []).append((x, text))
    out = []
    for (pno, y), parts in sorted(lines.items(), key=lambda kv: (kv[0][0], -kv[0][1])):
        fn = sorted(t for p, t, x, ny in notes if p == pno and abs(ny - y) <= 6 and t.isdigit())
        out.append({"page": pno, "y": y, "text": " ".join(t for _, t in sorted(parts)), "footnotes": fn})
    return out, body


def parse_entry_list(pdf_bytes):
    """Rows of the entry list: race entrants and FP1-only drivers, with footnote markers kept apart."""
    lines, body = lines_from_chunks(pdf_chunks(pdf_bytes))
    meta, entrants, fp1_only, section = {}, [], [], "race"
    for ln in lines:
        t = re.sub(r"\s+", " ", ln["text"]).strip()
        if FP1_MARKER in t:
            section = "fp1_only"
            continue
        for key, rx in (("document", r"Document (\d+)"), ("date", r"Date (\d{1,2} \w+ \d{4})"), ("time", r"Time (\d{1,2}:\d{2})")):
            m = re.search(rx, t)
            if m and key not in meta:
                meta[key] = m.group(1)
        m = re.match(r"^(\d{4}) (.+GRAND PRIX)$", t)
        if m and "event" not in meta:
            meta["event"] = f"{m.group(1)} {m.group(2)}"
        m = re.match(r"^(20\d\d[A-Z]+?GRANDPRIX)", norm_heading(t))
        if m and "heading_norm" not in meta:
            meta["heading_norm"] = m.group(1)
        m = re.search(r"Title (Entry List)", t, re.I)
        if m and "title_norm" not in meta:
            meta["title_norm"] = norm_heading(m.group(1))
        m = ROW.match(t)
        if m:
            row = {"raw_number": m.group(1), "number_candidates": number_candidates(m.group(1)), "tla": m.group(2),
                   "driver_name": m.group(3).strip(), "nationality": m.group(4), "team_text": m.group(5).strip(),
                   "footnotes": ln["footnotes"]}
            (entrants if section == "race" else fp1_only).append(row)
    if not entrants:
        raise EntryListHold("no entrant rows parsed")
    return {"parser": PARSER_ID, "body_font_size": body, "meta": meta, "entrants": entrants, "fp1_only": fp1_only}


def number_candidates(raw):
    """Possible car numbers for raw digits: as read, or with one footnote digit dropped from either end."""
    c = {raw}
    if len(raw) >= 2:
        c |= {raw[:-1], raw[1:]}
    return sorted({int(x) for x in c if x and not x.startswith("0") and 1 <= int(x) <= 99})


class DriverRegister:
    """Driver code -> (driverId, permanent number) from Jolpica season driver lists (identity fields only).

    A code that maps to two different drivers or numbers across the loaded
    lists is recorded as a conflict and never resolves.
    """

    def __init__(self):
        self.by_tla, self.conflicts, self.sources = {}, {}, []

    def add_jolpica_drivers(self, payload, label):
        drivers = payload["MRData"]["DriverTable"]["Drivers"]
        for d in drivers:
            tla, num = d.get("code"), d.get("permanentNumber")
            rec = {"driver_id": d["driverId"], "number": int(num) if num else None, "source": label}
            if not tla:
                continue
            old = self.by_tla.get(tla)
            if old and (old["driver_id"], old["number"]) != (rec["driver_id"], rec["number"]):
                self.conflicts.setdefault(tla, [old]).append(rec)
            else:
                self.by_tla.setdefault(tla, rec)
        self.sources.append({"label": label, "n_drivers": len(drivers)})
        return self

    def resolve(self, tla, candidates):
        """(driver_id, number, None) or (None, None, reason)."""
        if tla in self.conflicts:
            return None, None, f"driver code {tla} is ambiguous in the register: {self.conflicts[tla]}"
        rec = self.by_tla.get(tla)
        if rec is None:
            return None, None, f"driver code {tla} not in the driver register (new driver not yet listed)"
        if rec["number"] is None:
            return None, None, f"{tla} ({rec['driver_id']}) has no permanent number in the register"
        if rec["number"] not in candidates:
            return None, None, f"{tla}: register number {rec['number']} not among readings {candidates}"
        return rec["driver_id"], rec["number"], None


def constructor_for(team_text):
    hits = [(team_text.find(p), cid) for p, cid in TEAM_PATTERNS if p in team_text]
    if not hits:
        return None
    return min(hits)[1]


def reference_roster(events, before):
    """TLA -> (driverId, number) from the latest race result available before ``before`` (Jolpica identity fields)."""
    ref = {}
    for e in sorted((e for e in events if e.result_available_at < before), key=lambda e: e.race_time):
        for x in e.entrants:
            ref[x.driver] = x.number
    return ref


def map_entry_list(parsed, register, season, rnd, meeting_key, source, prior_drivers=frozenset(),
                   cars_per_team=2, expected_heading=None):
    """Build a weekend_entry_list_v1 record. Any unconfirmed row or a malformed field raises EntryListHold.

    expected_heading: normalised event heading of the target round (e.g. '2026BELGIANGRANDPRIX').
    The document's own heading must equal it before any target identity is assigned (R418-2).

    prior_drivers: driver IDs with a race result before this weekend; any other
    entrant is flagged NEW_TO_MODEL (the model has no history for them).
    """
    holds, entries = [], []
    if expected_heading is not None and parsed["meta"].get("heading_norm") != expected_heading:
        raise EntryListHold(f"document heading {parsed['meta'].get('heading_norm')!r} is not the target event "
                            f"{expected_heading!r}")
    for r in parsed["entrants"]:
        did, num, why = register.resolve(r["tla"], r["number_candidates"])
        cid = constructor_for(r["team_text"])
        if why:
            holds.append(f"raw #{r['raw_number']} {why}")
            continue
        if cid is None:
            holds.append(f"#{num} {r['tla']}: team {r['team_text']!r} not recognised")
            continue
        entries.append({"car_number": num, "driver_id": did, "constructor_id": cid, "tla": r["tla"],
                        "raw_number": r["raw_number"], "fia_footnotes": r["footnotes"],
                        "new_to_model": did not in prior_drivers})
    teams = {}
    for e in entries:
        teams.setdefault(e["constructor_id"], []).append(e["tla"])
    odd = {t: v for t, v in teams.items() if len(v) != cars_per_team}
    if not holds and odd:
        holds.append(f"teams without exactly {cars_per_team} entrants: {odd}")
    nums = [e["car_number"] for e in entries]
    if len(set(nums)) != len(nums):
        holds.append("two entrants resolved to the same car number")
    if holds:
        raise EntryListHold("; ".join(holds))
    el = {"schema": src.ENTRY_LIST_SCHEMA, "season": season, "round": rnd, "meeting_key": meeting_key,
          "source": source, "captured_utc": source.get("captured_utc"), "entries": sorted(entries, key=lambda e: e["car_number"]),
          "fp1_only_not_entrants": [{"raw_number": r["raw_number"], "tla": r["tla"]} for r in parsed["fp1_only"]],
          "new_to_model": sorted(e["driver_id"] for e in entries if e["new_to_model"]),
          "register_sources": register.sources, "parser": PARSER_ID, "fia_meta": parsed["meta"]}
    return src.validate_entry_list(el)


def published_utc(meta, gmt_offset):
    """FIA document date + time (event local time) to UTC, using the meeting's gmt_offset ('+HH:MM:SS' or 'HH:MM:SS')."""
    if not meta.get("date") or not meta.get("time"):
        return None
    local = dt.datetime.strptime(f"{meta['date']} {meta['time']}", "%d %B %Y %H:%M")
    sign = -1 if gmt_offset.startswith("-") else 1
    h, m, *_ = (int(x) for x in gmt_offset.lstrip("+-").split(":"))
    return src.iso((local - sign * dt.timedelta(hours=h, minutes=m)).replace(tzinfo=dt.timezone.utc))


def find_entry_list_links(page_html, event_slug):
    """Entry-list PDF links on an FIA documents page whose file name names the event (e.g. 'abu_dhabi')."""
    slug = event_slug.lower().replace(" ", "_")
    return sorted({urllib.parse.urljoin(FIA_BASE, h) for h in LINK.findall(page_html) if slug in h.lower()})


def capture_entry_list(event_slug, clock=lambda: dt.datetime.now(dt.timezone.utc), fetch=None,
                       page_url=CHAMPIONSHIP_PAGE):
    """Fetch the FIA documents page and the event's entry-list PDF. Returns bytes, digests and capture time."""
    fetch = fetch or src.http_get_bytes
    started = clock()
    page = fetch(page_url)
    links = find_entry_list_links(page.decode("utf-8", "replace"), event_slug)
    if len(links) != 1:
        raise EntryListHold(f"{len(links)} entry-list documents for {event_slug!r} on {page_url}: {links}")
    pdf = fetch(links[0])
    done = clock()
    return {"url": links[0], "page_url": page_url, "page_sha256": hashlib.sha256(page).hexdigest(),
            "document_sha256": hashlib.sha256(pdf).hexdigest(), "document_bytes": len(pdf), "pdf": pdf,
            "fetch_started_utc": src.iso(started), "captured_utc": src.iso(done)}
