"""FIA entry list: fetch, parse and map to model IDs (2027 path; Q5 "FIA entry list before FP1").

EXPERIMENTAL_OFFLINE_NOT_PROMOTED. Not scheduled or wired to a workflow.

Why the parser reads font sizes: the FIA PDF marks some car numbers with a
superscript footnote digit. Plain text extraction glues it to the number, so
Russell 63 + note 2 reads "632", Hadjar 6 + note 1 reads "61" (a valid-looking
but wrong number), and FP1-only drivers get the note in front ("136" for Iwasa 36).
The parser keeps only body-size text, records the small digits as footnotes,
and then cross-checks every number against the reference roster. Anything it
cannot map exactly (new driver, unknown team, number mismatch) is a HOLD, so
the weekend is MISSED rather than run on a guessed roster.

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
ROW = re.compile(r"^(\d{1,2})\s+([A-Z]{3})\s+(.+?)\s+([A-Z]{3})\s+(.+)$")
# Earliest match in the team text wins ("Visa Cash App Racing Bulls ... Red Bull Ford" -> rb).
TEAM_PATTERNS = (("McLaren", "mclaren"), ("Mercedes", "mercedes"), ("Racing Bulls", "rb"), ("Red Bull", "red_bull"),
                 ("Ferrari", "ferrari"), ("Williams", "williams"), ("Aston Martin", "aston_martin"), ("Haas", "haas"),
                 ("Audi", "audi"), ("Alpine", "alpine"), ("Cadillac", "cadillac"))
LINK = re.compile(r'href="(/system/files/decision-document/[^"]*entry[_ ]list[^"]*\.pdf)"', re.I)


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
        if size < SUPERSCRIPT_RATIO * body:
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
        m = ROW.match(t)
        if m:
            row = {"car_number": int(m.group(1)), "tla": m.group(2), "driver_name": m.group(3).strip(),
                   "nationality": m.group(4), "team_text": m.group(5).strip(), "footnotes": ln["footnotes"]}
            (entrants if section == "race" else fp1_only).append(row)
    if not entrants:
        raise EntryListHold("no entrant rows parsed")
    return {"parser": PARSER_ID, "body_font_size": body, "meta": meta, "entrants": entrants, "fp1_only": fp1_only}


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


def map_entry_list(parsed, tla_to_driver, driver_numbers, season, rnd, meeting_key, source):
    """Build a weekend_entry_list_v1 record. Any unmapped or inconsistent row raises EntryListHold."""
    holds, entries = [], []
    for r in parsed["entrants"]:
        did = tla_to_driver.get(r["tla"])
        cid = constructor_for(r["team_text"])
        if did is None:
            holds.append(f"#{r['car_number']} {r['tla']}: driver not in the reference roster (new driver: model fallback not built)")
            continue
        if cid is None:
            holds.append(f"#{r['car_number']} {r['tla']}: team {r['team_text']!r} not recognised")
            continue
        if driver_numbers.get(did) not in (None, r["car_number"]):
            holds.append(f"#{r['car_number']} {r['tla']}: number differs from reference #{driver_numbers[did]}")
            continue
        entries.append({"car_number": r["car_number"], "driver_id": did, "constructor_id": cid, "tla": r["tla"],
                        "fia_footnotes": r["footnotes"]})
    if holds:
        raise EntryListHold("; ".join(holds))
    el = {"schema": src.ENTRY_LIST_SCHEMA, "season": season, "round": rnd, "meeting_key": meeting_key,
          "source": source, "captured_utc": source.get("captured_utc"), "entries": sorted(entries, key=lambda e: e["car_number"]),
          "fp1_only_not_entrants": [{"car_number": r["car_number"], "tla": r["tla"]} for r in parsed["fp1_only"]],
          "parser": PARSER_ID, "fia_meta": parsed["meta"]}
    return src.validate_entry_list(el)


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
