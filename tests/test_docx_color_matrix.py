"""The color matrix: for every status and every shape a brief puts a citation or quotation in,
the Word copy colors exactly the item's characters, in the item's color, and nothing else.

The writer runs with fixed statuses (no check, no lookups), so this tests the writer's placing
and coloring, not what any check decides. Each shape uses its own citations, so the same table
builds one brief holding every shape (`matrix_docx`) for a person to open in Word, with the
expected colors beside it (`expected_lines`). All names and citations are made up.

The colored stretches are read from the copy's runs: consecutive runs with text and the same
highlight join into one stretch; a run with no text (a comment or note reference) does not break
one. Each shape lists every stretch it expects, in order, per part, including a highlight the
original already had. The writer's own check 7 compares every character as well.
"""
from __future__ import annotations

import hashlib
import io
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field

import pytest

import docx_package_check as K
from beacon import annotate as AN
from beacon import docx_annotate as A
from beacon import docx_text as D
from test_docx_intake import P, R, docx

W = f"{{{D.W}}}"
DATE = "2026-12-06T00:00:00Z"
RED, YELLOW, GRAY, GREEN = "red", "yellow", "lightGray", "green"


def FN(i: str) -> str:
    return f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:footnoteReference w:id="{i}"/></w:r>'


def INS(run: str) -> str:
    return f'<w:ins w:id="91" w:author="a" w:date="2026-12-01T00:00:00Z">{run}</w:ins>'


def DEL(text: str) -> str:
    return (f'<w:del w:id="92" w:author="a" w:date="2026-12-01T00:00:00Z"><w:r>'
            f'<w:delText xml:space="preserve">{text}</w:delText></w:r></w:del>')


def TABLE(*cells: str) -> str:
    cols = "".join('<w:gridCol w:w="4500"/>' for _ in cells)
    tcs = "".join(f'<w:tc><w:tcPr><w:tcW w:w="4500" w:type="dxa"/></w:tcPr>{c}</w:tc>' for c in cells)
    return (f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr><w:tblGrid>{cols}</w:tblGrid>'
            f"<w:tr>{tcs}</w:tr></w:tbl>")


#: A package Word opens without repair: every part typed, with styles and settings, and the
#: note separators the settings name. The suite's minimal builder (test_docx_intake.docx) is
#: enough for the reader, but Word reported unreadable content on the first matrix brief built
#: with it (2026-12-06): its notes part was typed application/xml and its table had no grid.
_WML = "application/vnd.openxmlformats-officedocument.wordprocessingml."
_STYLES = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles xmlns:w="{D.W}">'
           '<w:docDefaults><w:rPrDefault><w:rPr><w:sz w:val="22"/></w:rPr></w:rPrDefault><w:pPrDefault/>'
           '</w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
           '</w:style></w:styles>')
_SETTINGS = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:settings xmlns:w="{D.W}">'
             '<w:footnotePr><w:footnote w:id="-1"/><w:footnote w:id="0"/></w:footnotePr></w:settings>')


def valid_docx(body: str, footnotes: dict[str, str] | None = None) -> bytes:
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
    parts = {
        "word/document.xml": (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document '
                              f'xmlns:w="{D.W}"><w:body>{body}<w:sectPr/></w:body></w:document>'),
        "word/styles.xml": _STYLES,
        "word/settings.xml": _SETTINGS,
    }
    rels = [("rS", "styles", "styles.xml"), ("rT", "settings", "settings.xml")]
    types = [("document.xml", "document.main+xml"), ("styles.xml", "styles+xml"), ("settings.xml", "settings+xml")]
    if footnotes:
        notes = "".join(f'<w:footnote w:id="{i}">{x}</w:footnote>' for i, x in footnotes.items())
        parts["word/footnotes.xml"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:footnotes xmlns:w="{D.W}">'
            '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
            '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p>'
            f"</w:footnote>{notes}</w:footnotes>")
        rels.append(("rF", "footnotes", "footnotes.xml"))
        types.append(("footnotes.xml", "footnotes+xml"))
    parts["word/_rels/document.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="'
        f'{D.PKG_RELS}">' + "".join(f'<Relationship Id="{i}" Type="{rel}{t}" Target="{x}"/>' for i, t, x in rels)
        + "</Relationships>")
    parts["_rels/.rels"] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{D.PKG_RELS}">'
                            f'<Relationship Id="r1" Type="{rel}officeDocument" Target="word/document.xml"/></Relationships>')
    parts["[Content_Types].xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="{D.CT}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        + "".join(f'<Override PartName="/word/{n}" ContentType="{_WML}{t}"/>' for n, t in types) + "</Types>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("[Content_Types].xml", "_rels/.rels", *[n for n in parts if n not in ("[Content_Types].xml", "_rels/.rels")]):
            z.writestr(name, parts[name])
    return buf.getvalue()


@dataclass
class Shape:
    name: str
    body: str
    #: (words, status), placed at the words' first place in the text; words are unique per shape.
    items: list[tuple[str, str]]
    #: (part, text, color): every colored stretch, in order within its part.
    expect: list[tuple[str, str, str]]
    footnotes: dict[str, str] = field(default_factory=dict)


BODY, NOTES = "word/document.xml", "word/footnotes.xml"
Q1 = "a claim that is plausible on its face."
Q2 = "Labels and conclusions will not do."

SHAPES = [
    Shape("every status, one citation each",
          "".join(P(R(f"See Ash v. Elm, {n} F.3d 1{n} (9th Cir. 2001).")) for n in range(601, 607)),
          [(f"{n} F.3d 1{n}", s) for n, s in zip(range(601, 607), AN.STATUS_ORDER, strict=True)],
          [(BODY, f"{n} F.3d 1{n}", AN.COLOURS[s]) for n, s in zip(range(601, 607), AN.STATUS_ORDER, strict=True)]),
    Shape("an italic case name and its citation, one item",
          P(R("See "), R("Alder v. Birch", "<w:i/>"), R(", 611 F.3d 101 (9th Cir. 2008).")),
          [("Alder v. Birch, 611 F.3d 101", AN.FLAGGED)],
          [(BODY, "Alder v. Birch, 611 F.3d 101", RED)]),
    Shape("a citation split across runs",
          P(R("See Alder v. Birch, 612 F."), R("3d 102 (9th Cir. 2008).")),
          [("612 F.3d 102", AN.VERIFIED)],
          [(BODY, "612 F.3d 102", GREEN)]),
    Shape("a quotation in smart quotes, marks included",
          P(R("The court said “the duty reaches every carrier in the state” and so held. 613 F.3d 103.")),
          [("“the duty reaches every carrier in the state”", AN.MISMATCH),
           ("613 F.3d 103", AN.VERIFIED)],
          [(BODY, "“the duty reaches every carrier in the state”", YELLOW), (BODY, "613 F.3d 103", GREEN)]),
    Shape("a footnote marker inside the item",
          P(R("See Alder v. Birch, 614 F.3d 104"), FN("1"), R(" (9th Cir. 2008).")),
          [("614 F.3d 104 (9th Cir. 2008)", AN.UNVERIFIED)],
          [(BODY, "614 F.3d 104 (9th Cir. 2008)", GRAY), (NOTES, "A note on 614.", None)],
          footnotes={"1": P(R("A note on 614."))}),
    Shape("a citation in a footnote",
          P(R("The rule is settled for 615."), FN("2")),
          [("616 U.S. 106", AN.FOR_REVIEW)],
          [(NOTES, "616 U.S. 106", YELLOW)],
          footnotes={"2": P(R("See Roe v. Wade, 616 U.S. 106 (1973)."))}),
    Shape("a citation in a table cell",
          TABLE(P(R("Cedar v. Dogwood, 617 F.3d 107 (9th Cir. 2009)")), P(R("cell two for 617"))),
          [("617 F.3d 107", AN.FLAGGED)],
          [(BODY, "617 F.3d 107", RED)]),
    Shape("items at the very start and end of a paragraph",
          P(R("618 F.3d 108 is cited here, as is 619 F.3d 109")),
          [("618 F.3d 108", AN.VERIFIED), ("619 F.3d 109", AN.FLAGGED)],
          [(BODY, "618 F.3d 108", GREEN), (BODY, "619 F.3d 109", RED)]),
    Shape("a run the user already highlighted keeps its highlight",
          P(R("See Alder v. Birch, "), R("620 F.3d", '<w:highlight w:val="cyan"/>'), R(" 110 (9th Cir. 2008).")),
          [("Birch, 620 F.3d 110", AN.FLAGGED)],
          [(BODY, "Birch, ", RED), (BODY, "620 F.3d", "cyan"), (BODY, " 110", RED)]),
    Shape("a run the user already shaded is not colored",
          P(R("See Alder v. Birch, "), R("621 F.3d", '<w:shd w:val="clear" w:color="auto" w:fill="FFFF00"/>'),
            R(" 111 (9th Cir. 2008).")),
          [("Birch, 621 F.3d 111", AN.VERIFIED)],
          [(BODY, "Birch, ", GREEN), (BODY, " 111", GREEN)]),
    Shape("tracked changes: an inserted citation, and a deletion inside an item",
          P(R("See Alder v. Birch, "), INS(R("622 F.3d 112")), R(" (9th Cir. 2008); Cedar v. Dogwood, 623 F.3d"),
            DEL(" 999"), R(" 113 (9th Cir. 2009).")),
          [("622 F.3d 112", AN.VERIFIED), ("623 F.3d 113", AN.MISMATCH)],
          # The deleted run holds no w:t, so the stretch joins across it; a test below checks the
          # deleted run itself is not colored.
          [(BODY, "622 F.3d 112", GREEN), (BODY, "623 F.3d 113", YELLOW)]),
    Shape("two citations in one sentence with different statuses",
          P(R("See Alder v. Birch, 624 F.3d 114 (9th Cir. 2008); Cedar v. Dogwood, 625 F.3d 115 (9th Cir. 2009).")),
          [("624 F.3d 114", AN.VERIFIED), ("625 F.3d 115", AN.FLAGGED)],
          [(BODY, "624 F.3d 114", GREEN), (BODY, "625 F.3d 115", RED)]),
    Shape("a string cite of three",
          P(R("See 626 F.3d 116; 627 F.3d 117; 628 F.3d 118.")),
          [("626 F.3d 116", AN.VERIFIED), ("627 F.3d 117", AN.MISMATCH), ("628 F.3d 118", AN.NOT_CHECKED)],
          [(BODY, "626 F.3d 116", GREEN), (BODY, "627 F.3d 117", YELLOW), (BODY, "628 F.3d 118", GRAY)]),
    Shape("a verified citation nested in an unverified sentence",
          P(R("The rule is settled. See Alder v. Birch, 629 F.3d 119 (9th Cir. 2008), and others.")),
          [("See Alder v. Birch, 629 F.3d 119 (9th Cir. 2008), and others.", AN.UNVERIFIED),
           ("629 F.3d 119", AN.VERIFIED)],
          [(BODY, "See Alder v. Birch, ", GRAY), (BODY, "629 F.3d 119", GREEN),
           (BODY, " (9th Cir. 2008), and others.", GRAY)]),
    Shape("the two-quote sentence: sentence, two quotations, two citations",
          P(R(f"A pleading must state “{Q1}” Alder v. Birch, 630 F.3d 120 (9th Cir. 2008). "
              f"“{Q2}” Cedar v. Dogwood, 631 F.3d 121 (9th Cir. 2009).")),
          [(f"A pleading must state “{Q1}” Alder v. Birch, 630 F.3d 120 (9th Cir. 2008). "
            f"“{Q2}” Cedar v. Dogwood, 631 F.3d 121 (9th Cir. 2009).", AN.UNVERIFIED),
           (Q1, AN.VERIFIED), (Q2, AN.VERIFIED), ("630 F.3d 120", AN.VERIFIED), ("631 F.3d 121", AN.FLAGGED)],
          [(BODY, "A pleading must state “", GRAY), (BODY, Q1, GREEN), (BODY, "” Alder v. Birch, ", GRAY),
           (BODY, "630 F.3d 120", GREEN), (BODY, " (9th Cir. 2008). “", GRAY), (BODY, Q2, GREEN),
           (BODY, "” Cedar v. Dogwood, ", GRAY), (BODY, "631 F.3d 121", RED),
           (BODY, " (9th Cir. 2009).", GRAY)]),
]


def _items(text: str, shape: Shape) -> list[A.Item]:
    out = []
    for n, (words, status) in enumerate(shape.items):
        start = text.index(words)
        assert text.find(words, start + 1) == -1, f"{words!r} is not unique"
        out.append(A.Item(start=start, end=start + len(words), author=f"veriph.ai {status}",
                          colour=AN.COLOURS[status], lines=[status], rank=AN.STATUS_ORDER.index(status),
                          label=f"{shape.name}: {n}"))
    return out


def write(tmp_path, data: bytes, shapes: list[Shape], name: str = "brief.docx"):
    src = tmp_path / name
    src.write_bytes(data)
    doc = D.read_docx(src)
    items = [i for s in shapes for i in _items(doc.text, s)]
    dest = tmp_path / name.replace(".docx", ".annotated.docx")
    result = A.write_annotated(src, dest, text_sha256=hashlib.sha256(doc.text.encode("utf-8")).hexdigest(),
                               items=items, date=DATE)
    return dest, result


def stretches(path) -> list[tuple[str, str, str | None]]:
    """(part, text, highlight) per colored stretch, plus each stretch of a note, so a note that
    was not colored is listed with None (it must not be colored)."""
    out: list[tuple[str, str, str | None]] = []
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        for part in (BODY, NOTES):
            if part not in names:
                continue
            root = ET.fromstring(z.read(part))
            for p in root.iter(f"{W}p"):
                cur: list = []  # [text, color]
                for run in p.iter(f"{W}r"):
                    t = "".join(x.text or "" for x in run.iter(f"{W}t"))
                    if not t:
                        continue
                    hl = run.find(f"{W}rPr/{W}highlight")
                    color = hl.get(f"{W}val") if hl is not None else None
                    if cur and cur[1] == color:
                        cur[0] += t
                        continue
                    if cur and (cur[1] is not None or part == NOTES):
                        out.append((part, cur[0], cur[1]))
                    cur = [t, color]
                if cur and (cur[1] is not None or part == NOTES):
                    out.append((part, cur[0], cur[1]))
    return out


def _wanted(shapes: list[Shape], got_notes: bool) -> list[tuple[str, str, str | None]]:
    body = [e for s in shapes for e in s.expect if e[0] == BODY]
    notes = [e for s in shapes for e in s.expect if e[0] == NOTES]
    return body + notes


def highlights_in_ranges(path) -> list[str]:
    """The text of every highlighted run that lies inside a comment range, in the body and the
    notes. Word for Mac draws a comment range's shading over a highlight, so such a run shows
    no color (2026-12-06); the writer anchors each comment at a point instead."""
    import xml.etree.ElementTree as ET
    w = f"{{{D.W}}}"
    out: list[str] = []
    with zipfile.ZipFile(path) as z:
        for part in ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml"):
            if part not in z.namelist():
                continue
            open_ids: set[str] = set()
            for el in ET.fromstring(z.read(part)).iter():
                if el.tag == w + "commentRangeStart":
                    open_ids.add(el.get(w + "id"))
                elif el.tag == w + "commentRangeEnd":
                    open_ids.discard(el.get(w + "id"))
                elif el.tag == w + "r" and open_ids and el.find(f"{w}rPr/{w}highlight") is not None:
                    out.append("".join(t.text or "" for t in el.iter(w + "t")))
    return out


def _doc_for(shapes: list[Shape]) -> bytes:
    notes = {k: v for s in shapes for k, v in s.footnotes.items()}
    return valid_docx("".join(s.body for s in shapes), footnotes=notes or None)


@pytest.mark.parametrize("shape", SHAPES, ids=[s.name for s in SHAPES])
def test_each_shape_colors_exactly_its_items(tmp_path, shape):
    dest, result = write(tmp_path, _doc_for([shape]), [shape])
    assert result.not_anchored == [], result.not_anchored
    # The input passes the package checks, and the writer's copy still does.
    assert K.problems(tmp_path / "brief.docx") == [] and K.problems(dest) == []
    assert highlights_in_ranges(dest) == []
    got = stretches(dest)
    # A note's uncolored stretch is listed; keep only the notes the shape names.
    named_notes = {e[1] for e in shape.expect if e[0] == NOTES}
    got = [g for g in got if g[0] == BODY or g[2] is not None or g[1] in named_notes]
    assert got == _wanted([shape], True), got


def test_the_italic_run_keeps_its_italics_when_colored(tmp_path):
    shape = SHAPES[1]
    dest, _ = write(tmp_path, _doc_for([shape]), [shape])
    with zipfile.ZipFile(dest) as z:
        root = ET.fromstring(z.read(BODY))
    run = next(r for r in root.iter(f"{W}r") if "".join(t.text or "" for t in r.iter(f"{W}t")) == "Alder v. Birch")
    assert run.find(f"{W}rPr/{W}i") is not None and run.find(f"{W}rPr/{W}highlight").get(f"{W}val") == RED


def test_the_footnote_reference_mark_inside_an_item_is_not_colored(tmp_path):
    shape = SHAPES[4]
    dest, _ = write(tmp_path, _doc_for([shape]), [shape])
    with zipfile.ZipFile(dest) as z:
        root = ET.fromstring(z.read(BODY))
    marks = [r for r in root.iter(f"{W}r") if r.find(f"{W}footnoteReference") is not None]
    assert len(marks) == 1 and marks[0].find(f"{W}rPr/{W}highlight") is None


def test_deleted_text_inside_an_item_is_not_colored(tmp_path):
    shape = SHAPES[10]
    dest, _ = write(tmp_path, _doc_for([shape]), [shape])
    with zipfile.ZipFile(dest) as z:
        root = ET.fromstring(z.read(BODY))
    deleted = [r for d in root.iter(f"{W}del") for r in d.iter(f"{W}r")]
    assert len(deleted) == 1 and deleted[0].find(f"{W}rPr/{W}highlight") is None


def test_all_shapes_in_one_brief(tmp_path):
    """The matrix brief a person opens in Word: every shape together, the same stretches."""
    dest, result = write(tmp_path, matrix_docx(), SHAPES, name="matrix.docx")
    assert result.not_anchored == [], result.not_anchored
    assert K.problems(tmp_path / "matrix.docx") == [] and K.problems(dest) == []
    assert highlights_in_ranges(dest) == []
    named_notes = {e[1] for s in SHAPES for e in s.expect if e[0] == NOTES}
    got = [g for g in stretches(dest) if g[0] == BODY or g[2] is not None or g[1] in named_notes]
    # Shape titles are uncolored paragraphs, so they add no stretch.
    assert got == _wanted(SHAPES, True), got


# --- the matrix brief, for a person to open in Word ----------------------------------------------


def matrix_docx() -> bytes:
    """Every shape, each after a title paragraph naming it."""
    body = "".join(P(R(f"Shape {n}: {s.name}.", "<w:b/>")) + s.body for n, s in enumerate(SHAPES, 1))
    notes = {k: v for s in SHAPES for k, v in s.footnotes.items()}
    return valid_docx(body, footnotes=notes)


def expected_lines() -> list[str]:
    names = {RED: "red", YELLOW: "yellow", GRAY: "light gray", GREEN: "green", "cyan": "turquoise (yours)",
             None: "no color"}
    out = []
    for n, s in enumerate(SHAPES, 1):
        out.append(f"Shape {n}: {s.name}")
        for words, status in s.items:
            out.append(f"  item {status}: {words}")
        for part, text, color in s.expect:
            where = "footnote" if part == NOTES else "text"
            out.append(f"  expect {names[color]} ({where}): {text}")
    return out


def build_matrix(folder) -> tuple:
    """Write matrix.docx, its annotated copy and expected-colors.txt into `folder`."""
    from pathlib import Path
    folder = Path(folder)
    dest, result = write(folder, matrix_docx(), SHAPES, name="matrix.docx")
    (folder / "expected-colors.txt").write_text("\n".join(expected_lines()) + "\n", encoding="utf-8")
    return dest, result


def test_the_matrix_builds_and_its_list_names_every_item(tmp_path):
    dest, _ = build_matrix(tmp_path)
    listed = (tmp_path / "expected-colors.txt").read_text(encoding="utf-8")
    assert sum(len(s.items) for s in SHAPES) == listed.count("  item ")
    assert dest.exists() and io.BytesIO(dest.read_bytes()).getbuffer().nbytes > 0


def test_the_package_check_fires_on_the_minimal_builder(tmp_path):
    """The check is not vacuous: the suite's minimal builder, which Word refused for the first
    matrix brief, fails it on the notes part's type and the table grid."""
    src = tmp_path / "minimal.docx"
    gridless = "<w:tbl><w:tblPr/><w:tblGrid/><w:tr><w:tc><w:tcPr/>" + P(R("a cell")) + "</w:tc></w:tr></w:tbl>"
    src.write_bytes(docx(gridless + SHAPES[5].body, footnotes=SHAPES[5].footnotes))
    got = K.problems(src)
    assert "word/footnotes.xml is a footnotes part typed application/xml" in got, got
    assert "a table has no grid column" in got, got


def test_the_range_check_fires_on_a_range_around_a_highlight(tmp_path):
    """The check is not vacuous: a comment range around a highlighted run, as the writer wrote
    before point anchors, is found."""
    body = P('<w:commentRangeStart w:id="0"/>' + R("colored words", '<w:highlight w:val="red"/>')
             + '<w:commentRangeEnd w:id="0"/>')
    src = tmp_path / "ranged.docx"
    src.write_bytes(valid_docx(body))
    assert highlights_in_ranges(src) == ["colored words"]
