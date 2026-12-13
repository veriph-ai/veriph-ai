"""Word comments are short status statements (decisions 2026-12-06, "Word comments: short
status statements").

- No comment line names a color, except the summary's legend, where each color word is written
  in its own highlight.
- Each item comment is at most AN.MAX_ITEM_LINES lines, each under LINE_CAP characters.
- Each line is a plain status and the case it was checked against.
All names here are made up.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile

from beacon import annotate as AN
from beacon.schema import (
    Authority,
    CheckClass,
    Determination,
    Finding,
    NameMismatch,
    Severity,
)
from test_annotate import BRIEF, _run
from test_docx_intake import P, R, docx
from test_store_build import isolated  # noqa: F401  (fixture)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
COLOR_WORD = re.compile(r"\b(?:red|yellow|green|gr[ae]y|light ?gr[ae]y|colou?r(?:ed|s)?|highlight)\b", re.I)
LINE_CAP = 120
HIGHLIGHT_OF = {"red": "red", "yellow": "yellow", "light gray": "lightGray", "green": "green"}

#: Two citations with a quotation, a statute, and a heading: every kind of item.
FULL = docx(
    P(R("ARGUMENT"))
    + P(R("See Alder v. Birch, 512 F.3d 101 (9th Cir. 2008), holding that "),
        R('"a promise in writing binds the party who signs it."'))
    + P(R("Accord Cedar v. Dogwood, 513 F.3d 202, 205 (9th Cir. 2009)."))
    + P(R("The statute reaches it. 42 U.S.C. § 1983."))
)


def _comments(path) -> list[tuple[str, list[list[tuple[str, str | None]]]]]:
    """(author, paragraphs) per comment; a paragraph is its runs as (text, highlight)."""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/comments.xml"))
    out = []
    for c in root.iter(f"{W}comment"):
        paras = []
        for p in c.iter(f"{W}p"):
            runs = []
            for r in p.iter(f"{W}r"):
                h = r.find(f"{W}rPr/{W}highlight")
                runs.append(("".join(t.text or "" for t in r.iter(f"{W}t")),
                             h.get(f"{W}val") if h is not None else None))
            paras.append(runs)
        out.append((c.get(f"{W}author"), paras))
    return out


def _text(para) -> str:
    return "".join(t for t, _ in para)


def _written(tmp_path, data=FULL, *flags):
    _, _, out, rec = _run(tmp_path, "--annotate", *flags, data=data)
    assert rec["annotated"]["written"] is True, rec["annotated"]
    comments = _comments(out / "brief.annotated.docx")
    assert comments and comments[-1][0] == AN.SUMMARY_AUTHOR
    return comments


def test_no_comment_line_names_a_color_but_the_legend(isolated, tmp_path):  # noqa: F811
    comments = _written(tmp_path)
    assert len(comments) >= 4, "the run should comment on several items"
    legend = [p for _, paras in comments for p in paras if any(h for _, h in p)]
    assert len(legend) == 1, "the summary should hold exactly one legend line"
    named = [_text(p) for _, paras in comments for p in paras if p not in legend and COLOR_WORD.search(_text(p))]
    assert named == []


def test_the_pattern_finds_a_color_word():
    """Positive control for the test above: the pattern matches the words it must catch."""
    for line in ("Color: red FLAGGED; light grey UNVERIFIED.", "Not colored, because ...", "green VERIFIED"):
        assert COLOR_WORD.search(line), line
    assert not COLOR_WORD.search("Year wrong: cited 2008, decided 2007.")


def test_every_legend_color_word_carries_its_own_highlight(isolated, tmp_path):  # noqa: F811
    summary = _written(tmp_path)[-1][1]
    legend = [p for p in summary if any(h for _, h in p)]
    assert len(legend) == 1, [_text(p) for p in summary]
    marked = {t: h for t, h in legend[0] if h}
    assert marked == HIGHLIGHT_OF
    # every color word in the line is inside a highlighted run, and no plain run names a color
    assert [t for t, h in legend[0] if not h and COLOR_WORD.search(t.replace("Colors:", ""))] == []
    # the legend's colors are the ones the items are painted with
    assert set(marked.values()) == set(AN.COLOURS.values())


def test_no_color_writes_no_legend(isolated, tmp_path):  # noqa: F811
    summary = _written(tmp_path, FULL, "--no-color")[-1][1]
    assert [p for p in summary if any(h for _, h in p)] == []
    assert AN.T_SUM_NO_COLOUR in [_text(p) for p in summary]


def test_each_item_comment_fits_under_the_cap(isolated, tmp_path):  # noqa: F811
    comments = _written(tmp_path)
    items = [(a, [_text(p) for p in paras]) for a, paras in comments[:-1]]
    assert items
    for author, lines in items:
        # at most MAX_ITEM_LINES, the first leading with the item's number
        assert 1 <= len(lines) <= AN.MAX_ITEM_LINES, (author, lines)
        assert re.match(r"^Item \d+\. ", lines[0]), (author, lines)
        assert all(len(x) <= LINE_CAP for x in lines), (author, lines)


def test_the_summary_is_short(isolated, tmp_path):  # noqa: F811
    summary = [_text(p) for p in _written(tmp_path, BRIEF)[-1][1]]
    assert summary[0] == AN.T_SUM_HEAD and summary[-1] == AN.T_SUM_REPORT_FILE.format(report="brief.veriph-report.docx")
    assert len(summary) <= 8, summary
    assert all(len(x) <= LINE_CAP for x in summary), summary


# ---- the statements, finding by finding


def _f(check, det, summary, severity=None, **kw) -> Finding:
    return Finding.model_construct(check=check, determination=det, summary=summary, basis="b",
                                   severity=severity, **kw)


IQBAL = Authority.model_construct(citation="556 U.S. 662", case_name="Ashcroft v. Iqbal", year=2009)
TWOMBLY = Authority.model_construct(citation="550 U.S. 544", case_name="Bell Atlantic Corp. v. Twombly")


def test_statements_name_the_status_and_the_case():
    cases = [
        (_f(CheckClass.CITATION_EXISTENCE, Determination.VERIFIED, "556 U.S. 662 resolves to a real opinion",
            about_citation="556 U.S. 662", checked_against=[IQBAL]),
         "Citation found: Ashcroft v. Iqbal, 556 U.S. 662."),
        (_f(CheckClass.CITATION_DATE, Determination.FLAGGED,
            "550 U.S. 544 is cited as 2008; the decision is from 2007", Severity.WARNING,
            about_citation="550 U.S. 544"),
         "Year wrong: cited 2008, decided 2007."),
        (_f(CheckClass.QUOTE_INTEGRITY, Determination.VERIFIED, "Quotation verified",
            about_citation="550 U.S. 544", checked_against=[TWOMBLY]),
         "Quotation found in Bell Atlantic Corp. v. Twombly, 550 U.S. 544."),
        (_f(CheckClass.QUOTE_INTEGRITY, Determination.UNVERIFIED,
            "Quotation from 550 U.S. 544 not verified: “no such words”",
            about_citation="550 U.S. 544", checked_against=[TWOMBLY]),
         "Quotation not found in Bell Atlantic Corp. v. Twombly, 550 U.S. 544. Check the source."),
        (_f(CheckClass.CITATION_EXISTENCE, Determination.FLAGGED, "512 F.3d 101 does not resolve to any known opinion",
            Severity.BLOCKING, about_citation="512 F.3d 101"),
         "Citation not found: 512 F.3d 101 matches no opinion. Check the citation."),
        (_f(CheckClass.CITATION_EXISTENCE, Determination.VERIFIED_WITH_MISMATCH, "x", Severity.WARNING,
            about_citation="556 U.S. 662", checked_against=[IQBAL],
            name_mismatch=NameMismatch.model_construct(cited_name="Ashcroft v. Iqball",
                                                       resolved_name="Ashcroft v. Iqbal")),
         "Name differs: the brief says Ashcroft v. Iqball; the case is Ashcroft v. Iqbal."),
    ]
    for f, want in cases:
        assert AN.statement(f) == want


def test_an_item_comment_is_capped_and_says_how_many_more():
    fs = [_f(CheckClass.CITATION_EXISTENCE, Determination.UNVERIFIED, f"c{i}", about_citation=f"{i} U.S. {i}")
          for i in range(1, 6)]
    lines = AN.item_lines(fs)
    assert len(lines) == AN.MAX_ITEM_LINES
    assert lines[-1] == AN.T_MORE.format(n=5 - (AN.MAX_ITEM_LINES - 1))


def test_an_item_comment_puts_the_most_serious_first():
    ok = _f(CheckClass.CITATION_EXISTENCE, Determination.VERIFIED, "x", about_citation="556 U.S. 662",
            checked_against=[IQBAL])
    bad = _f(CheckClass.CITATION_DATE, Determination.FLAGGED, "556 U.S. 662 is cited as 2010; the decision is from 2009",
             Severity.WARNING, about_citation="556 U.S. 662")
    assert AN.item_lines([ok, bad]) == ["Year wrong: cited 2010, decided 2009.", "Citation found: Ashcroft v. Iqbal, 556 U.S. 662."]


def test_an_authority_the_gate_did_not_examine_reads_its_own_status():
    f = _f(CheckClass.CITATION_EXISTENCE, Determination.UNVERIFIED, "42 U.S.C. § 1983 was NOT CHECKED",
           about_citation="42 U.S.C. § 1983")
    # its status is UNVERIFIED, so the line opens with that status's words, as the heading does
    assert AN.statement(f) == "Not verified: 42 U.S.C. § 1983 was not examined. Check it by hand."
