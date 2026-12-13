"""Word write-back end to end: `intake --annotate`, the statuses, the flag, and the comment words.

Every .docx is built in the test with intake's builders. Lookups are off in these runs, so a
citation reads UNVERIFIED or NOT CHECKED; the mapping tests build findings directly. All names
here are made up.
"""
from __future__ import annotations

import json
import re
import string
import zipfile

import pytest

from beacon import annotate as AN
from beacon import cli
from beacon import intake as I
from beacon.schema import (
    CHECK_LABELS,
    CheckClass,
    Determination,
    Finding,
    FindingMode,
    GateStatus,
    Severity,
)
from test_docx_intake import P, R, docx
from test_store_build import isolated  # noqa: F401  (fixture)

BRIEF = docx(
    P(R("The rule is long settled in this circuit and in others."))
    + P(R("See Alder v. Birch, 512 F.3d 101 (9th Cir. 2008), holding that "),
        R('"a promise in writing binds the party who signs it."'))
    + P(R("The statute reaches it. 42 U.S.C. § 1983."))
)


def _run(tmp_path, *flags, data=BRIEF):
    src = tmp_path / "brief.docx"
    src.write_bytes(data)
    out = tmp_path / "out"
    code = cli.main(["intake", str(src), "--out", str(out), *flags])
    rec = json.loads((out / I.RECORD_NAME).read_text())
    return code, src, out, rec


def _comments(path) -> list[tuple[str, list[str]]]:
    """(author, paragraphs) per comment."""
    import xml.etree.ElementTree as ET
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/comments.xml"))
    return [(c.get(f"{w}author"), ["".join(t.text or "" for t in p.iter(f"{w}t")) for p in c.iter(f"{w}p")])
            for c in root.iter(f"{w}comment")]


def test_annotate_writes_a_copy_with_every_item_and_the_summary(isolated, tmp_path):  # noqa: F811
    _, src, out, rec = _run(tmp_path, "--annotate")
    block = rec["annotated"]
    assert block["written"] is True, block
    dest = out / "brief.annotated.docx"
    assert dest.exists() and src.read_bytes() == BRIEF
    comments = _comments(dest)
    authors = [a for a, _ in comments]
    assert authors[-1] == AN.SUMMARY_AUTHOR
    assert block["items_identified"] == 3  # the citation, the quotation, the statute
    assert block["comments_written"] == 3 and block["left_out"] == 0 and block["not_placed"] == []
    assert sum(block["by_status"].values()) == 3
    summary = comments[-1][1]
    assert summary[0] == AN.T_SUM_HEAD and summary[-1] == AN.T_SUM_REPORT_FILE.format(report="brief.veriph-report.docx")


def test_annotate_does_not_change_the_exit_code(isolated, tmp_path):  # noqa: F811
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    plain, *_ = _run(tmp_path / "a")
    annotated, *_ = _run(tmp_path / "b", "--annotate")
    assert plain == annotated


def test_comment_on_leaves_items_out_and_the_summary_counts_them(isolated, tmp_path):  # noqa: F811
    _, _, out, rec = _run(tmp_path, "--annotate", "--comment-on", "flagged")
    block = rec["annotated"]
    assert block["comment_on"] == ["flagged"]
    assert block["comments_written"] + block["left_out"] == block["items_identified"] == 3
    comments = _comments(out / "brief.annotated.docx")
    assert comments[-1][0] == AN.SUMMARY_AUTHOR  # always written
    assert block["left_out"] > 0
    assert AN.T_SUM_LEFT_OUT.format(n=block["left_out"]) in comments[-1][1]


def test_no_color_writes_no_highlight(isolated, tmp_path):  # noqa: F811
    _, _, out, rec = _run(tmp_path, "--annotate", "--no-color")
    with zipfile.ZipFile(out / "brief.annotated.docx") as z:
        assert b"highlight" not in z.read("word/document.xml")
    assert rec["annotated"]["color"] is False


def test_colour_is_on_by_default(isolated, tmp_path):  # noqa: F811
    _, _, out, _ = _run(tmp_path, "--annotate")
    with zipfile.ZipFile(out / "brief.annotated.docx") as z:
        assert b"<w:highlight" in z.read("word/document.xml")


@pytest.mark.parametrize("flags", [["--comment-on", "flagged"], ["--no-color"],
                                   ["--annotate", "--comment-on", "flaged"],
                                   ["--annotate", "--comment-on", ""]])
def test_flag_misuse_is_a_usage_error(isolated, tmp_path, flags):  # noqa: F811
    src = tmp_path / "brief.docx"
    src.write_bytes(BRIEF)
    with pytest.raises(SystemExit) as e:
        cli.main(["intake", str(src), "--out", str(tmp_path / "out"), *flags])
    assert e.value.code == 2


def test_comment_on_parses_every_word_and_all():
    assert AN.parse_comment_on(None) == frozenset(AN.STATUS_ORDER)
    assert AN.parse_comment_on("all") == frozenset(AN.STATUS_ORDER)
    assert AN.parse_comment_on(",".join(AN.FLAG_WORDS)) == frozenset(AN.STATUS_ORDER)
    assert AN.parse_comment_on("for-review,mismatch") == {AN.FOR_REVIEW, AN.MISMATCH}


# ---------------------------------------------------------------- the statuses


def _f(det, **kw) -> Finding:
    """A finding for the mapping only: built without the schema's validators, which ask for
    grounding this test does not need."""
    return Finding.model_construct(check=kw.pop("check", CheckClass.CITATION_EXISTENCE), determination=det,
                                   summary=kw.pop("summary", "s"), basis=kw.pop("basis", "b"), **kw)


@pytest.mark.parametrize("finding,status", [
    (_f(Determination.FLAGGED, severity=Severity.BLOCKING), AN.FLAGGED),
    (_f(Determination.FLAGGED, severity=Severity.WARNING), AN.FLAGGED),
    (_f(Determination.FLAGGED, severity=Severity.ADVISORY), AN.FOR_REVIEW),
    (_f(Determination.VERIFIED_WITH_MISMATCH, severity=Severity.WARNING), AN.MISMATCH),
    (_f(Determination.UNVERIFIED), AN.UNVERIFIED),
    (_f(Determination.UNVERIFIED, not_performed=True, reached=False), AN.NOT_CHECKED),
    (_f(Determination.NOT_APPLICABLE), AN.NOT_CHECKED),
    (_f(Determination.VERIFIED), AN.VERIFIED),
])
def test_each_determination_has_its_status(finding, status):
    assert AN.status_of(finding) == status


def test_a_mismatch_is_never_counted_as_verified():
    assert AN.STATUS_ORDER.index(AN.MISMATCH) < AN.STATUS_ORDER.index(AN.VERIFIED)
    assert AN.COLOURS[AN.MISMATCH] != AN.COLOURS[AN.VERIFIED]


def test_a_models_adverse_verified_reads_no_adverse_authority_found():
    f = _f(Determination.VERIFIED, check=CheckClass.ADVERSE_AUTHORITY_OMISSION, mode=FindingMode.FLAG)
    assert AN.statement(f) == "No adverse authority found."
    assert AN.status_of(f) == AN.VERIFIED


def test_the_colours_are_the_accepted_ones():
    assert AN.COLOURS == {"FLAGGED": "red", "MISMATCH": "yellow", "FOR REVIEW": "yellow",
                          "UNVERIFIED": "lightGray", "NOT CHECKED": "lightGray", "VERIFIED": "green"}


# ---------------------------------------------------------------- the comment words: a formatter


def _alt(words) -> str:
    return "(?:" + "|".join(re.escape(w) for w in words) + ")"


#: What each placeholder may hold. A placeholder that could hold any text would let any line
#: pass (the first version of this guard did, and the paraphrase test caught it), so free text
#: is allowed only inside fixed words, for labels and reasons the writer itself produced.
_FIELDS = {
    "status": _alt([*AN.STATUS_ORDER, *(str(s) for s in GateStatus)]),
    "mark": _alt([*AN.STATUS_ORDER, "NOT FLAGGED"]),
    "check": _alt(CHECK_LABELS.values()),
    "kind": _alt(["citation", "quotation", "statutory citation"]),
    "n": r"\d+", "written": r"\d+", "left_out": r"\d+", "not_placed": r"\d+",
    "by_status": "(?:none checked|\\d+ " + _alt([x.lower() for x in AN.STATUS_ORDER]) + "(?:, \\d+ "
                 + _alt([x.lower() for x in AN.STATUS_ORDER]) + ")*)",
    "event": r"[0-9A-Za-z_-]+",
    "report": r"[\w.-]+\.veriph-report\.docx",
    "summary": "(?P<summary>.*)",
    "line": "(?P<summary>.*)",  # "Item N. <statement>": the statement must be a finding's own
}


def _template_re(template: str) -> re.Pattern:
    parts = []
    for literal, name, _, _ in string.Formatter().parse(template):
        parts.append(re.escape(literal))
        if name is not None:
            parts.append(_FIELDS.get(name, ".+?"))
    return re.compile("^" + "".join(parts) + "$", re.S)


def test_no_template_is_only_free_text():
    """A template made only of free placeholders would match any line."""
    for t in AN.TEMPLATES:
        fields = [n for _, n, _, _ in string.Formatter().parse(t) if n is not None]
        literal = "".join(lit for lit, _, _, _ in string.Formatter().parse(t))
        assert literal.strip() or all(f in _FIELDS and f != "summary" for f in fields), t


def _authored(lines: list[str], findings: list[Finding], extra: list[str]) -> list[str]:
    """Lines that are neither a fixed template nor a finding's own text."""
    # A finding's statement: the one line the writer makes from it.
    own = {AN.statement(f) for f in findings} | {"".join(t for t, _ in AN.LEGEND)} | set(extra)
    bad = []
    for line in lines:
        if line in own:
            continue
        for t in AN.TEMPLATES:
            m = _template_re(t).match(line)
            if m and ("summary" not in m.groupdict() or m.group("summary") in own):
                break
        else:
            bad.append(line)
    return bad


def _all_lines(tmp_path, isolated_env):
    _, _, out, rec = _run(tmp_path, "--annotate")
    return [line for _, paras in _comments(out / "brief.annotated.docx") for line in paras], rec


def test_every_comment_line_is_a_template_or_a_findings_own_text(isolated, tmp_path, monkeypatch):  # noqa: F811
    seen: list = []
    real = AN.plan

    def spy(verdict, *a, **k):
        seen.extend(verdict.findings)
        return real(verdict, *a, **k)

    monkeypatch.setattr(AN, "plan", spy)
    lines, _ = _all_lines(tmp_path, isolated)
    assert seen and lines
    from beacon import docx_text
    labels = docx_text.label_lines(docx_text.read_docx(tmp_path / "brief.docx").counts)
    assert _authored(lines, seen, labels) == []


def test_a_paraphrased_comment_fails_the_guard(isolated, tmp_path, monkeypatch):  # noqa: F811
    """The negative fixture: an 'improved' sentence must be caught."""
    seen: list = []
    real = AN.plan

    def spy(verdict, *a, **k):
        seen.extend(verdict.findings)
        return real(verdict, *a, **k)

    monkeypatch.setattr(AN, "plan", spy)
    lines, _ = _all_lines(tmp_path, isolated)
    mutated = [line.replace("Review copy from veriph.ai.", "veriph.ai has confirmed this brief.") for line in lines]
    assert mutated != lines, "mutation did not land"
    assert _authored(mutated, seen, []) != []


def test_check_8_fires_when_the_counts_do_not_add_up(isolated, tmp_path, monkeypatch):  # noqa: F811
    """Guard proof: one identified item that is neither written, left out nor reported unplaced."""
    real = AN.plan

    def plan(*a, **k):
        p = real(*a, **k)
        p.statuses.append(AN.VERIFIED)
        return p

    monkeypatch.setattr(AN, "plan", plan)
    _, _, out, rec = _run(tmp_path, "--annotate")
    assert rec["annotated"]["written"] is False and "check 8" in rec["annotated"]["reason"]
    assert not (out / "brief.annotated.docx").exists()


# --- the product name in a comment (decisions 2026-12-06, "internal name in comments only") ---


def test_own_words_writes_the_product_name_and_nothing_else():
    assert AN.own_words("A Beacon result is consistent; Beacon's checks.") == \
        "A veriph.ai result is consistent; veriph.ai's checks."
    # only the whole word: a place or a name that merely starts with it is left alone
    assert AN.own_words("Beaconsfield and BeaconHill and beacon") == "Beaconsfield and BeaconHill and beacon"


def test_no_comment_carries_the_internal_name(isolated, tmp_path, monkeypatch):  # noqa: F811
    """No comment in the copy carries the internal name, even when a finding's text does.

    Finding text no longer says Beacon (the 1.2 rename), so the spy plants the name in every
    finding's summary: the guard below still has something to catch."""
    seen: list = []
    real = AN.plan

    def spy(verdict, *a, **k):
        planted = [f.model_copy(update={"summary": f.summary + " Beacon could not confirm it."})
                   for f in verdict.findings]
        verdict = verdict.model_copy(update={"findings": planted})
        seen.extend(verdict.findings)
        return real(verdict, *a, **k)

    monkeypatch.setattr(AN, "plan", spy)
    lines, _ = _all_lines(tmp_path, isolated)
    # positive control: this run's findings do carry the name, so the check below can fail
    assert any(AN.INTERNAL_NAME.search(t) for f in seen for t in (f.summary, f.basis or "")), \
        "no finding in this run says Beacon; the test would pass by abstention"
    assert [x for x in lines if AN.INTERNAL_NAME.search(x)] == []
    assert any(AN.PRODUCT_NAME in x for x in lines)


def test_a_comment_that_writes_the_raw_finding_text_fails_the_guard(isolated, tmp_path, monkeypatch):  # noqa: F811
    seen: list = []
    real = AN.plan

    def spy(verdict, *a, **k):
        seen.extend(verdict.findings)
        return real(verdict, *a, **k)

    monkeypatch.setattr(AN, "plan", spy)
    monkeypatch.setattr(AN, "statement", lambda f: f.summary)  # the writer as it was at 25547b0
    lines, _ = _all_lines(tmp_path, isolated)
    monkeypatch.undo()
    assert any(f.summary in lines for f in seen), "mutation did not land"
    assert _authored(lines, seen, []) != []


# --- a heading with no full stop is not part of the first sentence's comment ---------------

#: The shape of the 2026-12-06 Word check: a heading with no full stop, then one claim with two
#: quotations (curly quotes, as Word writes them), so its quotation findings go on the sentence.
HEADED = docx(
    P(R("MEMORANDUM IN SUPPORT OF THE MOTION"))
    + P(R("To prevail, a pleading must contain facts that, taken as true, \u201cstate a claim that is "
          "plausible on its face.\u201d Alder v. Birch, 512 F.3d 101, 104 (9th Cir. 2008). \u201cLabels "
          "and conclusions will not do.\u201d Cedar v. Dogwood, 513 F.3d 202, 205 (9th Cir. 2009)."))
)

#: HEADED with both quotations before the first citation: both are bound to Alder v. Birch, so
#: they share its quote findings, and those findings go on the sentence's comment. Since
#: quotations are bound to their own citation (decisions 2026-12-07), HEADED gives each
#: quotation its own item and has no sentence item.
HEADED_SHARED = docx(
    P(R("MEMORANDUM IN SUPPORT OF THE MOTION"))
    + P(R("To prevail, a pleading must contain facts that, taken as true, \u201cstate a claim that is "
          "plausible on its face,\u201d and \u201clabels and conclusions will not do.\u201d Alder v. Birch, "
          "512 F.3d 101, 104 (9th Cir. 2008); Cedar v. Dogwood, 513 F.3d 202, 205 (9th Cir. 2009)."))
)


def _paragraph_marks(path) -> list[dict]:
    """Per body paragraph: comment ids anchored, highlights written."""
    with zipfile.ZipFile(path) as z:
        d = z.read("word/document.xml").decode("utf-8")
    body = d[d.index("<w:body"):]
    return [{"starts": re.findall(r'<w:commentReference w:id="(\d+)"', p),
             "highlights": re.findall(r'<w:highlight w:val="([^"]+)"', p)}
            for p in re.findall(r"<w:p[ >].*?</w:p>", body, flags=re.S)]


def test_a_heading_with_no_full_stop_is_not_coloured_as_the_first_sentence(isolated, tmp_path, monkeypatch):  # noqa: F811
    kinds: list = []
    real = AN.plan

    def spy(verdict, text, **k):
        p = real(verdict, text, **k)
        kinds.extend((i.label, i.start, text) for i in p.items)
        return p

    monkeypatch.setattr(AN, "plan", spy)
    _, _, out, _ = _run(tmp_path, "--annotate", data=HEADED_SHARED)
    sentences = [(label, start, text) for label, start, text in kinds if label.endswith(": sentence")]
    # the Word check's shape: a sentence item exists, for a claim whose sentence begins on the heading
    assert sentences, "no sentence item: the test cannot see the heading case"
    heading_end = sentences[0][2].index("\n\n")
    marks = _paragraph_marks(out / "brief.annotated.docx")
    with zipfile.ZipFile(out / "brief.annotated.docx") as z:
        c = z.read("word/comments.xml").decode("utf-8")
    authors = dict(re.findall(r'<w:comment [^>]*?w:id="(\d+)"[^>]*?w:author="([^"]+)"', c)
                   + [(i, a) for a, i in re.findall(r'<w:comment [^>]*?w:author="([^"]+)"[^>]*?w:id="(\d+)"', c)])
    heading = marks[0]
    # the heading holds only the summary, with no colour
    assert [authors[i] for i in heading["starts"]] == [AN.SUMMARY_AUTHOR]
    assert heading["highlights"] == []
    # every sentence item starts after the heading
    assert all(start > heading_end for _, start, _ in sentences)


# --- a sentence with two quotations: each quotation takes the sentence's quote status ---------


def _plan_with_quotes(monkeypatch, tmp_path, determination):
    """Run HEADED with every quote-integrity finding set to `determination` before planning."""
    got: list = []
    real = AN.plan

    def spy(verdict, text, **k):
        fs = [f.model_copy(update={"determination": determination})
              if f.check is CheckClass.QUOTE_INTEGRITY else f for f in verdict.findings]
        p = real(verdict.model_copy(update={"findings": fs}), text, **k)
        got.extend((i.label, i.author) for i in p.items)
        return p

    monkeypatch.setattr(AN, "plan", spy)
    _run(tmp_path, "--annotate", data=HEADED_SHARED)
    return got


def test_shared_quotations_take_the_sentences_quote_status(isolated, tmp_path, monkeypatch):  # noqa: F811
    got = _plan_with_quotes(monkeypatch, tmp_path, Determination.VERIFIED)
    shared = [a for label, a in got if ": quotation " in label]
    assert len(shared) == 2, got  # the shape: one sentence, two quotations
    assert shared == [AN.AUTHOR.format(status=AN.VERIFIED)] * 2


def test_shared_quotations_take_the_most_serious_quote_status(isolated, tmp_path, monkeypatch):  # noqa: F811
    got = _plan_with_quotes(monkeypatch, tmp_path, Determination.UNVERIFIED)
    shared = [a for label, a in got if ": quotation " in label]
    assert shared == [AN.AUTHOR.format(status=AN.UNVERIFIED)] * 2


# --- finding 6: a quotation held back because it verified under another citation -----------------


def _plan_with_quote_findings(monkeypatch, tmp_path, rewrite):
    """Run HEADED with its quote-integrity findings replaced by `rewrite(findings)` before planning."""
    got: list = []
    real = AN.plan

    def spy(verdict, text, **k):
        qs = [f for f in verdict.findings if f.check is CheckClass.QUOTE_INTEGRITY]
        rest = [f for f in verdict.findings if f.check is not CheckClass.QUOTE_INTEGRITY]
        p = real(verdict.model_copy(update={"findings": rest + rewrite(qs)}), text, **k)
        got.extend((i.label, i.author) for i in p.items)
        return p

    monkeypatch.setattr(AN, "plan", spy)
    _run(tmp_path, "--annotate", data=HEADED_SHARED)
    return got


def _held_back(f):
    from beacon.checks.quote_integrity import AbstentionKind
    return f.model_copy(update={"determination": Determination.UNVERIFIED,
                                "summary": f"quotation [{AbstentionKind.SIBLING_VERIFIED_THIS_QUOTATION}]: x"})


def test_the_tag_is_the_one_quote_integrity_writes():
    from beacon.checks.quote_integrity import AbstentionKind
    assert f"[{AbstentionKind.SIBLING_VERIFIED_THIS_QUOTATION}]" == AN.SIBLING_VERIFIED_TAG


def test_a_quotation_held_back_under_a_neighbour_does_not_set_the_status(isolated, tmp_path, monkeypatch):  # noqa: F811
    def rewrite(qs):
        # The shape: a verified check and a held-back one on the same shared quotations. Both
        # quotations of HEADED_SHARED are bound to one citation, so one check stands for both.
        assert len(qs) >= 1, len(qs)
        return [qs[0].model_copy(update={"determination": Determination.VERIFIED}), _held_back(qs[0])]
    got = _plan_with_quote_findings(monkeypatch, tmp_path, rewrite)
    quoted = [a for label, a in got if ": quotation " in label or ": sentence" in label]
    assert quoted and set(quoted) == {AN.AUTHOR.format(status=AN.VERIFIED)}, got


def test_held_back_quotations_alone_never_read_verified(isolated, tmp_path, monkeypatch):  # noqa: F811
    got = _plan_with_quote_findings(monkeypatch, tmp_path, lambda qs: [_held_back(f) for f in qs])
    quoted = [a for label, a in got if ": quotation " in label or ": sentence" in label]
    assert quoted and AN.AUTHOR.format(status=AN.VERIFIED) not in quoted, got


def test_an_untagged_unverified_quotation_still_sets_the_status(isolated, tmp_path, monkeypatch):  # noqa: F811
    def rewrite(qs):
        return [qs[0].model_copy(update={"determination": Determination.VERIFIED}),
                qs[0].model_copy(update={"determination": Determination.UNVERIFIED, "summary": "quotation: x"})]
    got = _plan_with_quote_findings(monkeypatch, tmp_path, rewrite)
    quoted = [a for label, a in got if ": quotation " in label or ": sentence" in label]
    assert AN.AUTHOR.format(status=AN.UNVERIFIED) in quoted, got

