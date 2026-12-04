"""Pleading-paper intake: strip the furniture, and only when it is there.

Found 2026-08-10 processing a real filing. Raw `pdftotext` output for
*Gamez v. County of Fresno* ECF 12 is 51,258 characters, of which **more than
half is left-gutter and CM/ECF page stamps**. Without stripping, the text
mis-segments and half the document is effectively lost — silently. That is a
rule-1 failure with a client's brief on the line.

TWO PROPERTIES, AND THE SECOND IS THE DANGEROUS ONE.

**Detected, not assumed.** Ordinary documents have deep indents — block quotes,
tables, code. A transform that fires on any indented text would corrupt the
common case to fix the rare one. The first version of this detector did exactly
that: thirty uniformly-indented lines with no line numbers and no stamps were
"detected" as pleading paper and mangled. **Detection is therefore on the
NUMBERED gutter, which is unambiguous**; stripping still uses the broader pattern,
because continuation lines carry the indent without a number.

**Reported, not silent.** The function returns a record of what it removed, so a
caller can surface it. A transform that quietly discards half a document is the
same class of defect as a check that quietly does not run.
"""

from __future__ import annotations

import re

import pytest

from beacon.textutil import (
    _ECF_STAMP_RE,
    strip_court_filing_furniture,
    suspect_removals,
)

PLEADING = "\n".join(
    [
        " " * 69 + "Case 1:26-cv-00297-KES-EPG   Document 12   Filed 03/03/26   Page 1 of 10",
        "",
        " " * 65 + "1 Plaintiff opposes the motion for a more definite statement.",
        " " * 67 + "The complaint is intelligible on its face.",
        " " * 65 + "2 See Destfino v. Reiswig, 630 F.3d 952, 958 (9th Cir. 2011).",
        " " * 65 + "3 The County has identified no ambiguity whatsoever.",
    ]
)


class TestDetection:
    def test_pleading_paper_is_detected_and_stripped(self):
        out, report = strip_court_filing_furniture(PLEADING)

        assert report["detected"] is True
        assert report["ecf_stamps_removed"] == 1
        assert report["chars_after"] < report["chars_before"]
        # The substance survives; the furniture does not.
        assert "Destfino v. Reiswig, 630 F.3d 952, 958" in out
        assert "Case 1:26-cv-00297" not in out
        assert not any(ln.startswith("    ") for ln in out.splitlines())

    @pytest.mark.parametrize(
        "name,text",
        [
            ("plain prose", "The court held that the motion should be denied."),
            (
                "block quote",
                "The court reasoned:\n\n        A shotgun pleading deprives each\n"
                "        defendant of fair notice.\n\nSee 630 F.3d 952.",
            ),
            # The false positive the first version produced.
            (
                "deeply indented, unnumbered",
                "\n".join("            item %d follows" % i for i in range(30)),
            ),
            ("empty", ""),
        ],
    )
    def test_ordinary_documents_are_returned_byte_identical(self, name, text):
        out, report = strip_court_filing_furniture(text)

        assert report["detected"] is False, f"{name} was wrongly detected"
        assert out == text, f"{name} was modified"

    def test_a_stray_line_number_does_not_trigger_it(self):
        """One numbered line in a long document is not pleading paper."""
        text = "\n".join(
            ["Ordinary sentence number %d here." % i for i in range(40)]
            + [" " * 20 + "1 A single indented numbered line."]
        )
        out, report = strip_court_filing_furniture(text)
        assert report["detected"] is False
        assert out == text


class TestReporting:
    def test_report_states_what_was_removed(self):
        _, report = strip_court_filing_furniture(PLEADING)
        for field in (
            "detected",
            "numbered_gutter_share",
            "ecf_stamps_removed",
            "chars_before",
            "chars_after",
            "chars_removed",
        ):
            assert field in report, f"missing {field} — the caller cannot surface it"

    def test_untouched_documents_say_why(self):
        _, report = strip_court_filing_furniture("Plain text.")
        assert report["detected"] is False
        assert "reason" in report


class TestGutterColumnAnchoring:
    """Strip line numbers, never substantive ones.

    The first version stripped any leading 1-29 after a wide indent. Measured on a
    real filing: `28 U.S.C. § 1927` became `U.S.C. § 1927`, and an indented
    `18 F.4th 1091` was removed so completely that citation extraction returned
    nothing at all — the citation did not become wrong, it ceased to exist, and
    downstream the sentence read as uncited. **Invisible loss, produced by the
    transform written to prevent invisible loss.**

    The fix anchors stripping to the modal gutter column. Real line numbers sit in
    a fixed column; body text sits further right.
    """

    def _pleading(self, *body: str, right_align: bool = False) -> str:
        lines = [
            " " * 69 + "Case 1:26-cv-00297-KES-EPG   Document 12   "
            "Filed 03/03/26   Page 1 of 10"
        ]
        for i in range(1, 25):
            indent = (65 if i < 10 else 64) if right_align else 65
            lines.append(" " * indent + f"{i} Argument line {i}.")
        lines.extend(" " * 67 + b for b in body)
        return "\n".join(lines)

    def test_substantive_leading_numbers_survive(self):
        from beacon.extract import extract_citations

        text = self._pleading(
            "28 U.S.C. § 1927 authorizes sanctions against counsel.",
            "18 F.4th 1091 (9th Cir. 2021) is instructive.",
        )
        out, report = strip_court_filing_furniture(text)

        assert report["gutter_stripped"] is True
        assert "28 U.S.C. § 1927" in out, "statute title was eaten as a line number"
        assert "18 F.4th 1091" in out, "reporter volume was eaten as a line number"
        # Rule 2: the consequence, not just the string. This returned [] before.
        assert "18 F.4th 1091" in [a.citation for a in extract_citations(out)]

    def test_right_aligned_gutters_are_still_stripped(self):
        """Real pleading paper right-aligns, so 1 and 10 sit in different columns.

        This is why the column match carries a tolerance rather than requiring
        equality — and the tolerance is what makes the test above non-trivial.
        """
        out, report = strip_court_filing_furniture(self._pleading(right_align=True))

        body = [ln for ln in out.splitlines() if ln.strip()]
        assert report["gutter_stripped"] is True
        assert body[0] == "Argument line 1."      # single digit
        assert body[14] == "Argument line 15."    # double digit


class TestStampsDoNotTriggerGutterStripping:
    """The two transforms are decided independently.

    Detection was `share < threshold and stamps == 0`, so a single CM/ECF stamp
    triggered the full destructive gutter strip on documents with no gutter at
    all — which is most federal e-filings outside numbered-pleading districts.
    """

    def test_stamp_alone_does_not_strip_the_gutter(self):
        text = (
            " " * 69 + "Case 1:26-cv-00297-KES-EPG   Document 12   "
            "Filed 03/03/26   Page 1 of 10\n\n"
            "The County moves for a more definite statement.\n"
            "            This paragraph is indented for emphasis only.\n"
            "See Destfino v. Reiswig, 630 F.3d 952 (9th Cir. 2011).\n"
        )
        out, report = strip_court_filing_furniture(text)

        assert report["ecf_stamps_removed"] == 1
        assert report["gutter_stripped"] is False, (
            "one stamp triggered the destructive gutter transform"
        )
        assert "Case 1:26-cv-00297" not in out
        assert "            This paragraph is indented" in out, (
            "indentation was destroyed on a document with no gutter"
        )


class TestSequenceDiscriminatesLineNumbersFromBodyText:
    """The column check alone held on the sample by luck.

    Measured on the real filing: **179 numbered lines at column 64
    and 11 continuation lines at exactly that same column.** Those 11 happen not
    to begin with a number 1-29, so the column fix survived `gamez-ecf12.txt` on
    content, not on geometry. A continuation line reading `28 U.S.C. § 1927` — the
    sanctions statute these briefs cite — sat one word away from being destroyed.

    Sequence is the discriminator the column ignores: gutter numbers ascend and
    reset per page; a statute title does not.
    """

    def _filing(self, interlopers: list[str], col: int = 64) -> str:
        lines = [" " * 69 + "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10"]
        lines += [" " * col + f"{i} Argument line {i}." for i in range(1, 15)]
        lines += [" " * col + x for x in interlopers]
        lines += [" " * col + f"{i} Further argument {i}." for i in range(15, 25)]
        return "\n".join(lines)

    def test_out_of_sequence_numbers_at_the_gutter_column_survive(self):
        from beacon.extract import extract_citations

        text = self._filing([
            "28 U.S.C. § 1927 authorizes sanctions against counsel.",
            "18 F.4th 1091 (9th Cir. 2021) is instructive.",
        ])
        out, report = strip_court_filing_furniture(text)

        assert report["off_sequence_kept"] == 2, "the report must surface what it kept"
        assert "28 U.S.C. § 1927" in out
        # `18` fell inside a naive tolerance window opened for line 15; only the
        # next-candidate check rejects it. Assert the consequence, not the string.
        assert "18 F.4th 1091" in [a.citation for a in extract_citations(out)]

    def test_real_line_numbers_are_still_stripped_around_them(self):
        out, _ = strip_court_filing_furniture(self._filing(["28 U.S.C. § 1927 applies."]))
        body = [ln for ln in out.splitlines() if ln.strip()]
        assert body[0] == "Argument line 1."
        assert "Further argument 24." in body[-1]

    def test_double_spaced_gutters_are_fully_stripped(self):
        """Real pleadings skip numbers; the stride must be learned, not assumed.

        Without stride tracking the final number in the run has no following
        candidate to confirm it and is left behind — an under-strip, harmless but
        sloppy, and it would appear on every double-spaced filing.
        """
        text = "\n".join(
            [" " * 69 + "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10"]
            + [" " * 64 + f"{i} Argument line {i}." for i in range(1, 28, 2)]
        )
        out, report = strip_court_filing_furniture(text)

        body = [ln for ln in out.splitlines() if ln.strip()]
        assert report["off_sequence_kept"] == 0
        assert body[0] == "Argument line 1."
        assert body[-1] == "Argument line 27."


class TestGutterColumnIsLeftmostNotModal:
    """A second break: modal inversion.

    A short filing quoting a long numbered statute has more quoted numbered lines
    than gutter lines. Taking the modal column then selects the *quote* column:
    quoted subsection numbers are eaten as line numbers and the real gutter
    numbers are left glued to the prose — both errors at once.

    The gutter sits at the left edge of the text block; quoted material is always
    indented further right.
    """

    def test_quoted_statute_does_not_capture_the_gutter(self):
        lines = [" " * 69 + "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10"]
        lines += [" " * 20 + f"{i} The statute provides as follows:" for i in range(1, 4)]
        lines += [" " * 30 + f"{j} subsection {j} text of the statute." for j in range(1, 11)]
        lines += [" " * 20 + f"{i} See 18 F.4th 1091 for application." for i in range(4, 7)]

        out, report = strip_court_filing_furniture("\n".join(lines))
        body = [ln for ln in out.splitlines() if ln.strip()]

        assert report["gutter_column"] == 20, "the quote column outvoted the gutter"
        assert body[0] == "The statute provides as follows:"      # gutter stripped
        assert body[3] == "1 subsection 1 text of the statute."   # quote intact

    def test_right_aligned_cluster_is_treated_as_one_gutter(self):
        """64 and 65 in the real filing are one gutter, not two columns."""
        lines = [" " * 69 + "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10"]
        lines += [
            " " * (65 if i < 10 else 64) + f"{i} Argument line {i}." for i in range(1, 25)
        ]
        out, report = strip_court_filing_furniture("\n".join(lines))
        body = [ln for ln in out.splitlines() if ln.strip()]

        assert report["gutter_column"] in (64, 65)
        assert body[0] == "Argument line 1."
        assert body[14] == "Argument line 15."


class TestEveryRemovalIsLogged:
    """Rule 3, applied to a destructive transform.

    **This is the entire mitigation for the residual** — the defect that was
    found and left in place: a continuation line at the gutter column whose
    leading number *continues* the sequence is stripped silently, and no counter
    can show it.

    The log cannot prevent that. It makes it **detectable after the fact**, which
    is the difference between a limitation that is documented and one that can
    actually be audited. A silent filter is indistinguishable from a broken one.

    ⚠️ Do not relax these assertions to make output smaller. The size *is* the
    point: a removal that is not recorded is a removal nobody can find.
    """

    def _pleading(self, extra: list[str] | None = None) -> str:
        lines = [" " * 69 + "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10"]
        lines += [" " * 64 + f"{i} Argument line {i}." for i in range(1, 20)]
        lines += [" " * 64 + x for x in (extra or [])]
        return "\n".join(lines)

    def test_every_stripped_number_is_recorded_with_its_following_text(self):
        _, report = strip_court_filing_furniture(self._pleading())

        logged = report["numbers_stripped"]
        assert len(logged) == 19, "a removal happened that nothing recorded"
        assert logged[0][0] == 1
        assert logged[0][1].startswith("Argument line 1."), (
            "the number was logged without the text it preceded, so a diff "
            "cannot tell what the removal cost"
        )
        assert [n for n, _ in logged] == list(range(1, 20))

    def test_the_n1_case_is_invisible_to_counters_but_present_in_the_log(self):
        """The residual, pinned as it actually behaves — not as we wish it did.

        `18 F.4th 1091` after gutter line 17 IS destroyed. That is the documented
        limitation. What must hold is that the log still shows the removal, so the
        loss is recoverable by inspection.
        """
        from beacon.extract import extract_citations

        # Exactly in sequence: gutter runs 1..19, so 20 continues it. Placing it
        # anywhere else makes it out-of-sequence, which is already caught.
        out, report = strip_court_filing_furniture(
            self._pleading(["20 F.4th 1091 (9th Cir. 2021) is instructive."])
        )

        # The known limitation: no counter fires.
        assert report["off_sequence_kept"] == 0
        assert "20 F.4th 1091" not in [a.citation for a in extract_citations(out)]

        # The mitigation: the removal is in the log, with the damage visible.
        hit = [entry for entry in report["numbers_stripped"] if entry[0] == 20]
        assert hit, "N1 fired and left no trace at all — the log is the only guard"
        assert hit[0][1].startswith("F.4th 1091"), (
            "the logged text must show the orphaned reporter token, which is what "
            "makes this recoverable by a downstream diff"
        )

    def test_untouched_documents_log_nothing(self):
        """The control: the log is not just always non-empty."""
        _, report = strip_court_filing_furniture("Plain prose with no gutter.")
        assert report["detected"] is False
        assert "numbers_stripped" not in report


class TestSuspectRemovalsAuditsTheLog:
    """The audit half of the residual — the reverted regex, pointed the other way.

    As a strip-time guard `_ORPHANED_CITATION_RE` invented citations. Reading the
    removal log afterwards it is exactly right, because **a flagged entry makes no
    claim** — it queues a human. This is what lets the audit state that the
    residual did not fire on a document instead of assuming it.
    """

    def test_flags_a_removal_that_orphaned_a_citation(self):
        text = "\n".join(
            [" " * 69 + "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10"]
            + [" " * 64 + f"{i} Argument line {i}." for i in range(1, 20)]
            + [" " * 64 + "20 F.4th 1091 (9th Cir. 2021) is instructive."]
        )
        _, report = strip_court_filing_furniture(text)

        flagged = suspect_removals(report)
        assert [n for n, _ in flagged] == [20], (
            "the N1 removal was not flagged, so nothing would surface it"
        )
        assert flagged[0][1].startswith("F.4th 1091")

    def test_ordinary_removals_are_not_flagged(self):
        """The control. A scanner that flags everything queues nothing useful."""
        text = "\n".join(
            [" " * 69 + "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10"]
            + [" " * 64 + f"{i} Argument line {i}." for i in range(1, 20)]
        )
        _, report = strip_court_filing_furniture(text)

        assert len(report["numbers_stripped"]) == 19
        assert suspect_removals(report) == []

    def test_an_undetected_document_yields_nothing(self):
        _, report = strip_court_filing_furniture("Plain prose, no gutter.")
        assert suspect_removals(report) == []


class TestPageFootersAreRemoved:
    """A page footer inside a quotation is a false-accusation vector.

    ⚠️ Measured on the Gamez brief: `pdftotext` spliced
    `"repleading is not / -4- / PLAINTIFF ELIO GAMEZ'S OPPOSITION TO…"` into a
    captured quotation. A **faithful** quotation carrying that footer returns
    `not_found` against its source — a BLOCKING finding against correctly quoted
    text. It did not fire on this brief only because those quotations happened to
    carry no case citation, which is luck of attribution rather than safety.

    False accusations are the metric that stops an engagement, so this direction
    matters more than a miss.

    **Not the gutter geometry**: this is repetition, not
    position. A caption line appearing identically beneath a page marker on three
    or more pages is furniture by frequency, and the repetition is the evidence.
    """

    def _filing(self, pages: int = 4) -> str:
        out = [" " * 69 + "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10"]
        n = 1
        for page in range(1, pages + 1):
            for _ in range(6):
                out.append(" " * 64 + f"{n} Argument line {n} of the brief.")
                n += 1
            out.append(f"                    -{page}-")
            out.append("PLAINTIFF'S OPPOSITION TO DEFENDANT'S MOTION FOR A MORE DEFINITE STATEMENT")
        return "\n".join(out)

    def test_markers_and_repeated_captions_are_removed(self):
        out, report = strip_court_filing_furniture(self._filing())

        assert len(report["footers_removed"]) == 8  # 4 markers + 4 caption lines
        assert "-1-" not in out
        assert "PLAINTIFF'S OPPOSITION" not in out
        assert "Argument line 1 of the brief." in out

    def test_a_quotation_split_by_a_footer_survives(self):
        """The failure this exists to prevent, asserted end to end."""
        from beacon.extract import extract_claims

        text = self._filing()
        text = text.replace(
            " " * 64 + "7 Argument line 7 of the brief.",
            " " * 64 + '7 The rule provides that "repleading is not',
        ).replace(
            " " * 64 + "8 Argument line 8 of the brief.",
            " " * 64 + '8 required unless the court orders it." See 630 F.3d 952.',
        )
        out, _ = strip_court_filing_furniture(text)

        quotes = [q for c in extract_claims(out) for q in c.quoted_texts]
        joined = " ".join(quotes)
        assert "repleading is not required unless the court orders it" in " ".join(
            joined.split()
        ), quotes
        assert "PLAINTIFF" not in joined, "a footer is still inside a quotation"

    def test_a_document_without_page_markers_is_untouched(self):
        """The control: repetition alone must not trigger removal."""
        text = "\n".join(
            [" " * 69 + "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10"]
            + [" " * 64 + f"{i} The same sentence repeated verbatim here." for i in range(1, 12)]
        )
        out, report = strip_court_filing_furniture(text)
        assert report["footers_removed"] == []
        assert "The same sentence repeated verbatim here." in out


# --------------------------------------------------------------------------
# The stamp pattern itself, rebuilt 2026-09-15.
# --------------------------------------------------------------------------

#: The pattern as it shipped from 2026-08-10 to 2026-09-15, kept ONLY so each
#: case below can assert WHY it passes. A regression fixture that would also
#: have passed against the defect is vacuous, and a vacuous case is
#: indistinguishable from a satisfied one in a green suite.
_SUPERSEDED_STAMP_RE = re.compile(
    r"^.*?Case\s+\d+:\d+-[a-z]{2,3}-\d+.*?Page\s+\d+\s+of\s+\d+.*$",
    re.M | re.I,
)


class TestStampShapes:
    """The stamp shapes a federal filing actually carries, and the prose it must not eat.

    🔴 THE DEFECT THIS CLASS EXISTS FOR. Measured 2026-09-15 across the 759
    documents contributing eligible spans to the quote population:
    **426 carry at least one CM/ECF stamp, and the shipped strip reported
    `detected: False` on 415 of them**, leaving 1,015,787 stamp characters in
    the text the checker reads. It did not report uncertainty — it returned the
    reason string `"no CM/ECF stamp and no numbered gutter; returned
    unchanged"`, which is an affirmative clean bill.

    Two independent causes, and the second is the larger:

    1. `re.M` with `^…$` and no `re.S` cannot match a stamp shredded across
       blank lines, which is how `pdftotext` renders a multi-column stamp.
    2. The pattern demanded BOTH a district docket AND `Page N of M`. An
       appellate stamp has neither, so it was missed **even intact on one line**.

    ⚠️ And the `.*?` joining those two anchors ran the other way as well: it
    matched a line of running prose that happened to contain a docket number
    and a later `Page N of M`, and deleted the sentence. That direction —
    destroying substantive text — is the expensive one, and it has its own
    fixtures below.
    """

    # (label, text) — every one observed in the corpus or in the suite above.
    CORPUS_STAMPS = [
        ("district, intact on one line",
         "Case 1:26-cv-00297-KES-EPG   Document 12   Filed 03/03/26   Page 1 of 10"),
        ("district, bare 'Doc N' spelling",
         "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10"),
        ("district, shredded across blank lines",
         "Case 2:26-cv-01952-JNW\n\nDocument 19\n\nFiled 07/16/26\n\nPage 18 of 29"),
        ("appellate, intact on one line",
         "Case: 25-70015   Document: 23   Page: 47   Date Filed: 01/02/2026"),
        ("appellate, shredded across blank lines",
         "Case: 25-13005\n\nDocument: 57\n\nDate Filed: 04/21/2026\n\nPage: 25 of 48"),
        ("appellate with the USCA11 prefix",
         "USCA11 Case: 25-13913\n\nDocument: 16\n\nDate Filed: 12/16/2025\n\nPage: 45 of 62"),
        ("D.C. Circuit hash spelling",
         "USCA Case #23-5123   Document #1234567   Filed: 01/02/2026   Page 1 of 30"),
        ("sixth circuit PageID spelling",
         "Case: 1:20-cv-00123  Doc #: 45  Filed: 03/04/21  Page 7 of 22  PageID #: 981"),
    ]

    # (label, text) — substantive text a false positive would destroy.
    MUST_SURVIVE = [
        ("prose naming a docket number",
         "The district court in Case 1:23-cv-00456 held that the statute applies."),
        ("prose: a docket, a sentence, then a page reference",
         "Case 1:23-cv-00456 was consolidated. The court explained at length that "
         "the parties had agreed. Page 3 of 10 of the appendix is reproduced below."),
        ("a reporter citation",
         "See Smith v. Jones, 833 So. 2d 1348, 1351 (Fla. 2002)."),
        ("a statute carrying a number",
         "28 U.S.C. § 1927 authorizes sanctions."),
        ("a bare docket with no stamp fields after it",
         "Case No. 25-70015 (9th Cir.)"),
        ("a docket and a later page reference, both in prose",
         "Case: 25-70015 presented the question. The record at Page: 47 shows nothing."),
        ("a record cite and a docket in one sentence",
         "Plaintiff relies on Doc 12 at 4, but Case 1:23-cv-00456 says otherwise."),
    ]

    @pytest.mark.parametrize("label,text", CORPUS_STAMPS, ids=[c[0] for c in CORPUS_STAMPS])
    def test_every_stamp_shape_is_matched(self, label, text):
        assert _ECF_STAMP_RE.search(text), f"stamp not matched: {label}"

    @pytest.mark.parametrize("label,text", MUST_SURVIVE, ids=[c[0] for c in MUST_SURVIVE])
    def test_substantive_text_is_never_matched(self, label, text):
        m = _ECF_STAMP_RE.search(text)
        assert m is None, f"would delete {m.group(0)!r} from: {label}"

    def test_the_superseded_pattern_missed_six_of_these_eight(self):
        """WHY the cases above pass — without this the suite could be vacuous.

        Six of the eight shapes were invisible to the pattern that shipped, so
        six of those cases are testing the fix rather than restating a property
        the code already had. The other two passed before and still pass: they
        are the regression half, and they are the reason this is a rebuild
        rather than a replacement.
        """
        missed = [l for l, t in self.CORPUS_STAMPS if not _SUPERSEDED_STAMP_RE.search(t)]
        assert len(missed) == 6, missed

    def test_the_superseded_pattern_deleted_a_sentence_of_prose(self):
        """The false-positive direction, which nothing previously asserted."""
        label, text = self.MUST_SURVIVE[1]
        assert _SUPERSEDED_STAMP_RE.search(text), (
            "the superseded pattern no longer false-positives here, so this "
            "fixture has stopped testing anything — re-derive it before deleting"
        )
        assert _ECF_STAMP_RE.search(text) is None

    def test_a_shredded_stamp_is_removed_end_to_end(self):
        """Through the real function, not the pattern in isolation."""
        text = (
            "lower federal courts are precluded from\n\n"
            "Case: 25-13005\n\nDocument: 57\n\nDate Filed: 04/21/2026\n\nPage: 25 of 48\n\n"
            "revisiting the question once it is settled."
        )
        out, report = strip_court_filing_furniture(text)
        assert report["detected"] is True
        assert report["ecf_stamps_removed"] == 1
        assert "25-13005" not in out
        assert "lower federal courts are precluded from" in out
        assert "revisiting the question once it is settled." in out
