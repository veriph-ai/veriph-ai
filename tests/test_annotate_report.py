"""The full Word report beside the annotated copy (decisions 2026-12-06, "Word write-back: a
full Word report beside the annotated copy").

- `--annotate` writes OUT/<name>.veriph-report.docx, a valid package.
- Every item has one number, shared by its comment, the report and the JSON.
- Each comment starts "Item N.", and the summary names the report.
- Each comment line (after "Item N. ") is the opening of a paragraph in its item's report
  entry: the same words, cut short, never different words.
- Each report entry leads with the item's words, then its place: a paragraph or a note.
All names here are made up.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
import zipfile

import docx_package_check as K
from beacon import annotate as AN
from beacon import intake as I
from test_annotate import _run
from test_annotate_short_comments import FULL, _comments, _text
from test_store_build import isolated  # noqa: F401  (fixture)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
REPORT = "brief.veriph-report.docx"
FIRST = re.compile(r"^Item (\d+)\. (.+)$")
ITEM_HEAD = re.compile(r"^Item (\d+)\. ")


def _paragraphs(path) -> list[str]:
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    return ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in root.iter(f"{W}p")]


def _sections(paras: list[str]) -> dict[int, list[str]]:
    """Report paragraphs under each "Item N." heading, up to the next heading of any kind."""
    out: dict[int, list[str]] = {}
    cur = None
    for x in paras:
        m = ITEM_HEAD.match(x)
        if m:
            cur = out.setdefault(int(m[1]), [])
        elif x == "Findings about the whole document":
            cur = None
        elif cur is not None:
            cur.append(x)
    return out


def _written(tmp_path, *flags):
    _, _, out, rec = _run(tmp_path, "--annotate", *flags, data=FULL)
    block = rec["annotated"]
    assert block["written"] is True, block
    return out, block


def test_the_report_is_written_and_is_a_valid_package(isolated, tmp_path):  # noqa: F811
    out, block = _written(tmp_path)
    report = out / REPORT
    assert report.exists() and block["report"] == REPORT
    assert K.problems(report) == []
    from beacon import docx_text
    assert docx_text.read_docx(report).text  # intake's own reader reads it


def test_every_comment_number_is_in_the_report_and_the_json(isolated, tmp_path):  # noqa: F811
    out, block = _written(tmp_path)
    comments = _comments(out / "brief.annotated.docx")
    numbers = []
    for _, paras in comments[:-1]:
        m = FIRST.match(_text(paras[0]))
        assert m, _text(paras[0])
        assert not any(_text(p).startswith("Details:") for p in paras)
        numbers.append(int(m[1]))
    assert len(numbers) >= 4 and len(set(numbers)) == len(numbers)
    sections = _sections(_paragraphs(out / REPORT))
    assert set(numbers) <= set(sections)
    json_numbers = [x["number"] for x in block["items"]]
    assert json_numbers == list(range(1, block["items_identified"] + 1))
    assert sorted(sections) == json_numbers


def _unmatched(out) -> tuple[int, list]:
    """(comment lines checked, those that open no paragraph of their item's report entry)."""
    sections = _sections(_paragraphs(out / REPORT))
    checked, bad = 0, []
    for _, paras in _comments(out / "brief.annotated.docx")[:-1]:
        lines = [_text(p) for p in paras]
        m = FIRST.match(lines[0])
        n = int(m[1])
        for line in [m[2], *lines[1:]]:
            if line.endswith(" more in the full report."):
                continue
            checked += 1
            if not any(p.startswith(line) for p in sections.get(n, [])):
                bad.append((n, line))
    return checked, bad


def test_each_comment_line_opens_a_paragraph_of_its_report_entry(isolated, tmp_path):  # noqa: F811
    out, _ = _written(tmp_path)
    checked, bad = _unmatched(out)
    assert checked >= 4 and bad == []


def test_a_reworded_report_entry_fails_the_shorthand_check(isolated, tmp_path, monkeypatch):  # noqa: F811
    """The check above is not vacuous: when the report words a statement differently from the
    comment, it finds the line."""
    from beacon import docx_report
    real = docx_report._p
    monkeypatch.setattr(docx_report, "_p", lambda text, **k: real("In short: " + text if k.get("bold") and not k.get("size") else text, **k))
    out, _ = _written(tmp_path)
    checked, bad = _unmatched(out)
    assert len(_sections(_paragraphs(out / REPORT))) >= 4, "the item headings must still be found"
    assert checked >= 4 and len(bad) == checked, bad


def test_the_summary_names_the_report(isolated, tmp_path):  # noqa: F811
    out, _ = _written(tmp_path)
    summary = [_text(p) for p in _comments(out / "brief.annotated.docx")[-1][1]]
    assert AN.T_SUM_REPORT_FILE.format(report=REPORT) in summary


def test_the_report_holds_every_finding_in_full(isolated, tmp_path):  # noqa: F811
    seen: list = []
    real = AN.plan

    def spy(verdict, *a, **k):
        seen.extend(verdict.findings)
        return real(verdict, *a, **k)

    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(AN, "plan", spy)
    try:
        out, _ = _written(tmp_path)
    finally:
        mp.undo()
    paras = _paragraphs(out / REPORT)
    placed = [f for f in seen if f.claim_id is not None]
    assert placed
    for f in placed:
        from beacon import docx_report
        assert f"Found: {docx_report.plain(f.summary)}" in paras, f.summary


def test_numbers_do_not_move_when_items_are_left_out(isolated, tmp_path):  # noqa: F811
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    _, every = _written(tmp_path / "a")
    _, some = _written(tmp_path / "b", "--comment-on", "flagged")
    assert [(x["number"], x["label"]) for x in every["items"]] == [(x["number"], x["label"]) for x in some["items"]]
    assert {x["comment"] for x in some["items"]} == {"left out"}


def test_no_report_without_annotate(isolated, tmp_path):  # noqa: F811
    _, _, out, rec = _run(tmp_path, data=FULL)
    assert not (out / REPORT).exists()
    assert "annotated" not in rec or rec["annotated"].get("report") is None
    assert (out / I.RECORD_NAME).exists()


def test_a_report_that_does_not_read_back_removes_the_copy(isolated, tmp_path, monkeypatch):  # noqa: F811
    """Fail closed: no comment may name a report that is not there."""
    from beacon import docx_report
    monkeypatch.setattr(docx_report, "build", lambda *a, **k: b"not a zip")
    _, _, out, rec = _run(tmp_path, "--annotate", data=FULL)
    assert rec["annotated"]["written"] is False and "report" in rec["annotated"]["reason"]
    assert not (out / "brief.annotated.docx").exists() and not (out / REPORT).exists()
    assert not list(out.glob("*.tmp"))


def test_the_json_record_lists_the_items(isolated, tmp_path):  # noqa: F811
    out, block = _written(tmp_path)
    rec = json.loads((out / I.RECORD_NAME).read_text())
    assert rec["annotated"]["items"] == block["items"]
    assert all(x["comment"] == "written" for x in block["items"])


def _entries_lead_with_words_and_place(out, block) -> list:
    """Items whose report entry does not open with its words and then its place."""
    text = (out / "text.txt").read_text(encoding="utf-8")
    sections = _sections(_paragraphs(out / REPORT))
    bad = []
    for x in block["items"]:
        s = sections.get(x["number"], [])
        words = " ".join(text[x["start"]:x["end"]].split())
        if len(s) < 2 or s[0] != words or not re.match(r"^Where: (Paragraph|Footnote|Endnote) \d+", s[1]):
            bad.append((x["number"], s[:2]))
    return bad


def test_each_report_entry_leads_with_its_words_and_place(isolated, tmp_path):  # noqa: F811
    out, block = _written(tmp_path)
    assert _entries_lead_with_words_and_place(out, block) == []
    places = [x["place"] for x in block["items"]]
    assert places[0] == "Paragraph 2" and places[-1] == "Paragraph 4", places


def test_the_report_gives_no_character_offsets(isolated, tmp_path):  # noqa: F811
    out, _ = _written(tmp_path)
    assert [p for p in _paragraphs(out / REPORT) if re.search(r"\bcharacters?\b", p, re.I)] == []


def test_an_item_in_a_footnote_is_placed_in_its_footnote(isolated, tmp_path):  # noqa: F811
    from test_docx_color_matrix import valid_docx
    from test_docx_intake import P, R
    body = P(R("The rule is settled."), '<w:r><w:footnoteReference w:id="1"/></w:r>')
    data = valid_docx(body, footnotes={"1": P(R("See Alder v. Birch, 512 F.3d 101 (9th Cir. 2008)."))})
    _, _, out, rec = _run(tmp_path, "--annotate", data=data)
    block = rec["annotated"]
    assert block["written"] is True, block
    assert [x["place"] for x in block["items"] if "512 F.3d 101" in x["label"]] == ["Footnote 1"]
    assert _entries_lead_with_words_and_place(out, block) == []


def test_basis_lines_print_the_finding_text_and_the_setup_is_given_once(isolated, tmp_path):  # noqa: F811
    """A basis line prints the finding's text as written (1.2.1), setting names included. The
    limits' setup line appears once; a basis line written with lookups off repeats the setup
    sentence, as the finding gives it."""
    from beacon import docx_report, netpolicy
    out, _ = _written(tmp_path)
    paras = _paragraphs(out / REPORT)
    assert paras.count(docx_report.T_SETUP) == 1
    assert any(p.startswith("Basis: ") and netpolicy.NETWORK_OFF in p for p in paras), paras


# ---- the review of the 70cb36d sample: links, headings, internal lines, jargon


def _report_with(findings, tmp_path, *, kind="citation", words="556 U.S. 662"):
    """A report built directly, for a finding the lookups-off runs cannot produce."""
    import datetime
    import types

    from beacon import docx_report
    v = types.SimpleNamespace(status="pass", audit_event_id="ev-1", findings=findings,
                              completed_at=datetime.datetime(2026, 12, 6, tzinfo=datetime.UTC))
    e = AN.Entry(1, "c1: 556 U.S. 662", kind, words, "Paragraph 1", AN.VERIFIED, 10, 22, findings,
                 [AN.statement(f) for f in findings], True)
    p = AN.Plan(items=[], summary=None, statuses=[AN.VERIFIED], entries=[e])
    path = tmp_path / REPORT
    path.write_bytes(docx_report.build(v, p, src_name="brief.docx", copy_name="brief.annotated.docx",
                                       not_anchored=[]))
    return path


def _found(url):
    from beacon.schema import Authority, CheckClass, Determination, Finding
    a = Authority.model_construct(citation="556 U.S. 662", case_name="Ashcroft v. Iqbal", year=2009,
                                  source_uri=url)
    return Finding.model_construct(check=CheckClass.CITATION_EXISTENCE, determination=Determination.VERIFIED,
                                   summary="556 U.S. 662 resolves to a real opinion",
                                   basis="matched in ground truth", about_citation="556 U.S. 662",
                                   checked_against=[a])


def test_a_case_found_by_lookup_carries_its_link(tmp_path):
    url = "https://www.courtlistener.com/opinion/145875/ashcroft-v-iqbal/"
    path = _report_with([_found(url)], tmp_path)
    assert K.problems(path) == []
    with zipfile.ZipFile(path) as z:
        rels = z.read("word/_rels/document.xml.rels").decode()
        doc = z.read("word/document.xml").decode()
    rid = re.search(r'Id="(rIdL\d+)" Type="[^"]+/hyperlink" Target="([^"]+)" TargetMode="External"', rels)
    assert rid and rid[2] == url
    assert f'<w:hyperlink r:id="{rid[1]}">' in doc
    paras = _paragraphs(path)
    assert "Opinion: " + url in paras
    assert not any(p.startswith("Case links: none") for p in paras)
    from beacon import docx_text
    assert url in docx_text.read_docx(path).text


def test_a_local_source_is_not_written_as_a_link(tmp_path):
    path = _report_with([_found("local-cluster:42")], tmp_path)
    with zipfile.ZipFile(path) as z:
        assert "hyperlink" not in z.read("word/_rels/document.xml.rels").decode()
    assert any(p.startswith("Case links: none in this run.") for p in _paragraphs(path))


def test_headings_carry_no_internal_claim_id(isolated, tmp_path):  # noqa: F811
    out, block = _written(tmp_path)
    heads = [p for p in _paragraphs(out / REPORT) if ITEM_HEAD.match(p)]
    assert len(heads) == block["items_identified"]
    assert [h for h in heads if re.search(r"\bc\d+:", h)] == []
    assert any(h.endswith(": citation") for h in heads), heads


def test_the_report_writes_no_internal_lines_or_jargon(isolated, tmp_path):  # noqa: F811
    out, _ = _written(tmp_path)
    paras = _paragraphs(out / REPORT)
    assert [p for p in paras if "Comment: written" in p] == []
    # A finding's own text is printed as written (1.2.1), so "ground truth" may appear there,
    # but in no line the report writes itself.
    assert [p for p in paras if re.search(r"ground[- ]truth", p, re.I)
            and not p.startswith(("Found: ", "Basis: "))] == []


def test_plain_prints_a_finding_text_as_written():
    """1.2.1: the report never alters brief or source text, and a finding's text joins both
    with the product's words, so the product's own words are printed as written too."""
    from beacon import docx_report, netpolicy
    for s in ("Could not verify — ground truth unavailable", "ground truth unreachable: NOT CHECKED",
              "the year could not be checked: ground truth unreachable: " + netpolicy.NETWORK_OFF,
              "NOT RUN: no model is configured (BEACON_LOCAL_VERIFIER_URL or BEACON_CLOUD_MODEL)"):
        assert docx_report.plain(s) == s
    # A finding's text is not renamed: "Beacon" there may be a case name (1.2.1).
    assert docx_report.plain("Matched Beacon Theatres, Inc. v. Westover.") == \
        "Matched Beacon Theatres, Inc. v. Westover."


def test_the_report_says_where_a_comment_carries_its_number(isolated, tmp_path):  # noqa: F811
    """The report's own description of the comments matches them: each starts with its number."""
    from beacon import docx_report
    out, _ = _written(tmp_path)
    head = docx_report.T_COPY.format(copy="brief.annotated.docx")
    assert head in _paragraphs(out / REPORT)
    assert "starts with its item number" in head
    first = [_text(paras[0]) for _, paras in _comments(out / "brief.annotated.docx")[:-1]]
    assert first and all(FIRST.match(x) for x in first)


# ---- review of the 8e8a2c2 sample: a statement that contradicts its finding, two status words,
# ---- and the product name and capitals in the report's sentences


def _footnote_run(tmp_path):
    from test_docx_color_matrix import valid_docx
    from test_docx_intake import P, R
    body = P(R("The rule is settled."), '<w:r><w:footnoteReference w:id="1"/></w:r>')
    data = valid_docx(body, footnotes={"1": P(R("See also Elm v. Fir, 514 F.3d 303 (9th Cir. 2010)."))})
    _, _, out, rec = _run(tmp_path, "--annotate", data=data)
    assert rec["annotated"]["written"] is True, rec["annotated"]
    return out, rec["annotated"]


def test_a_citation_with_no_quotation_reads_no_quotation_to_check(isolated, tmp_path):  # noqa: F811
    out, _ = _footnote_run(tmp_path)
    comments = [_text(p) for _, paras in _comments(out / "brief.annotated.docx")[:-1] for p in paras]
    paras = _paragraphs(out / REPORT)
    # the finding this case is about is in the report: a quotation check with nothing to check
    assert any(p.startswith("Found: Not applicable: 514 F.3d 303 is cited without a quotation") for p in paras)
    assert "No quotation to check." in paras
    assert any(x.endswith("No quotation to check.") for x in comments), comments
    assert [x for x in comments + paras if "Quotation not confirmed in 514 F.3d 303" in x] == []


def test_a_not_applicable_finding_never_reads_as_a_miss():
    from beacon.schema import CheckClass, Determination, Finding
    f = Finding.model_construct(check=CheckClass.QUOTE_INTEGRITY, determination=Determination.NOT_APPLICABLE,
                                summary="Not applicable: 514 F.3d 303 is cited without a quotation",
                                basis="b", about_citation="514 F.3d 303")
    assert AN.statement(f) == "No quotation to check."


def test_an_items_heading_and_statement_use_one_status_word(isolated, tmp_path):  # noqa: F811
    from beacon import docx_report
    out, block = _written(tmp_path)
    paras = _paragraphs(out / REPORT)
    sections = _sections(paras)
    statute = [x for x in block["items"] if x["kind"] == "statutory citation"]
    assert statute
    n = statute[0]["number"]
    head = next(p for p in paras if p.startswith(f"Item {n}. "))
    word = docx_report.status_words(statute[0]["status"])
    assert head.startswith(f"Item {n}. {word}: ")
    statements = [p for p in sections[n] if "was not examined" in p and not p.startswith("Basis:")]
    assert statements and all(p.startswith(word + ":") for p in statements), statements
    assert f"Result: {word.lower()}." in " ".join(sections[n])


#: Capitalized words the report's own lines may hold: acronyms, never emphasis.
_KEEP_CAPS = {"API", "URL", "PDF", "JSON", "ECF", "DOCX", "HTML", "CSV", "OCR", "AI", "PACER", "ESI", "CM"}


def test_the_reports_own_lines_start_no_sentence_with_the_product_name_and_shout_nothing(isolated, tmp_path):  # noqa: F811
    """The lines the report writes itself. A finding's own text (Found and Basis) is printed as
    written since 1.2.1 and may hold capitals or start a sentence with the product name."""
    out, _ = _written(tmp_path)
    paras = _paragraphs(out / REPORT)
    own = [p for p in paras if not p.startswith(("Found: ", "Basis: "))]
    # positive control: the finding lines of this run do hold capitals, so the split is real
    assert any(re.search(r"\bNOT CHECKED\b", p) for p in paras if p.startswith(("Found: ", "Basis: ")))
    starts = [p for p in own if re.search(r"(^|[.!?]\s+|: )(Veriph|veriph\.ai)\b", p)
              and not p.startswith(("veriph.ai report:", "Review copy from veriph.ai"))]
    assert starts == [], starts
    shouts = sorted({w for p in own for w in re.findall(r"\b[A-Z]{3,}\b", p)} - _KEEP_CAPS)
    assert shouts == [], shouts
