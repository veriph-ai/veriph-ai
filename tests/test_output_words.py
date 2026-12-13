"""What the output says, where it said too much or too little. Made-up cases only; no network."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from beacon import cli, intake as I, mcp_server
from beacon.checks import quote_integrity as Q
from beacon.checks.base import CheckContext
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.groundtruth.courtlistener import CourtListenerSource, Resolution
from beacon.groundtruth.local_store import _OPINION_TYPE_RANK
from beacon.verifier import choose
from beacon.schema import (
    Authority,
    CheckClass,
    Claim,
    Determination,
    Finding,
    FindingMode,
    GateStatus,
    MatterContext,
    Severity,
    VerificationVerdict,
)

from test_record_own_log import IDS, _no_source, ready  # noqa: F401  (fixture)
from test_store_build import isolated  # noqa: F401  (fixture)
from test_store_opens_read_only import wal_store  # noqa: F401  (fixture)

CITE = "912 F.2d 345"
NOT_COMPARED = "the case name was not compared"
INSIDE = "The page may be inside an opinion; the search cannot tell."

# --- 1. the name that was not compared -----------------------------------------------


def _exists(cited, resolved, candidates=(), **kw):
    claim = Claim(claim_id="c1", text=f"{cited or ''} {CITE}.", cited_authorities=[Authority(citation=CITE, case_name=cited)])
    a = lambda n: Authority(citation=CITE, case_name=n, retrieved_from="test")  # noqa: E731
    return CitationExistenceCheck()._verified_finding(
        claim, kw.pop("authority", claim.cited_authorities[0]), a(resolved),
        SimpleNamespace(ground_truth=SimpleNamespace(name="test")),
        page_candidates=[a(n) for n in candidates], page_count=len(candidates) or None, **kw,
    )


@pytest.mark.parametrize("cited,resolved", [(None, "Elm v. Fir"), ("Alder v. Birch", None), (None, None), ("Alder v. Birch", ""), ("Alder v. Birch", " "), ("  \t", "Elm v. Fir"), (" ", "\n")])
def test_a_missing_name_is_said_and_the_finding_stays_verified(cited, resolved):
    f = _exists(cited, resolved)
    assert f.determination is Determination.VERIFIED and f.severity is None and f.name_mismatch is None
    assert f.basis.endswith(" Note: the case name was not compared.") and f.basis.count("Note:") == 1
    assert f.basis.startswith(f"Citation {CITE} matched {(resolved or '').strip() or 'an opinion'} (")
    assert NOT_COMPARED not in f.summary and f.summary == f"{CITE} resolves to a real opinion"


def test_agreeing_names_carry_no_note():
    f = _exists("Alder v. Birch", "Alder v. Birch")
    assert f.determination is Determination.VERIFIED and "Note:" not in f.basis


def test_a_name_of_spaces_on_a_page_agrees_with_nothing():
    f = _exists("Alder v. Birch", "Elm v. Fir", [" ", "Gum v. Hazel"])
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH and "none of them is named that" in f.basis


def test_differing_names_are_still_a_mismatch():
    f = _exists("Alder v. Birch", "Elm v. Fir")
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH and NOT_COMPARED not in f.basis


def test_a_name_note_already_there_is_not_joined_by_a_second():
    page = _exists("Alder v. Birch", "Elm v. Fir", ["Elm v. Fir", "Alder v. Birch"])
    assert "carries 2 decisions" in page.basis and NOT_COMPARED not in page.basis
    suspect = Authority(citation=CITE, case_name="Alder v. Birch", extraction_suspect=True)
    f = _exists("Alder v. Birch", None, authority=suspect)
    assert f.basis.count("Note:") == 1 and "text layer" in f.basis


def test_a_page_of_several_decisions_and_no_name_says_so():
    f = _exists(None, "Elm v. Fir", ["Elm v. Fir", "Gum v. Hazel"])
    assert f.determination is Determination.VERIFIED and NOT_COMPARED in f.basis


# --- 2. which opinion the quotation is from -------------------------------------------

QUOTE = "the county's duty to inspect the granite bridge arises every year"
HOLDS = f"We begin with the record. {QUOTE}. Affirmed."
CURLY = HOLDS.replace("'", "’")
OTHER = "The court considered the pleading at length. " * 40
MISSES = HOLDS.replace("granite", "wooden")
EDGE = HOLDS.replace("the county's", "breathe county's").replace("every year", "every yearling")
WORDS = {
    "040dissent": "This quotation is from a dissent.",
    "030concurrence": "This quotation is from a concurrence.",
    "035concurrenceinpart": "This quotation is from a concurrence in part; such a writing may also dissent in part.",
    "010combined": "The part of the opinion it is from is not known.",
    "015unamimous": "Matched in the opinion of the court.",
    "020lead": "Matched in the opinion of the court.",
    "080onthemerits": "Matched in the opinion of the court.",
    "025plurality": "Matched in the plurality opinion.",
    "100trialcourt": "Matched in the trial court opinion.",
    **dict.fromkeys(
        ["050addendum", "060remittitur", "070rehearing", "090onmotiontostrike"],
        "This quotation is from another writing in this case, not known to be the opinion of the court.",
    ),
}
UNKNOWN = "The type of the opinion is not known."


class _Source:
    name = "test"

    def __init__(self, r):
        self._r = r

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return self._r

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _quote(subs, single=None, quote=QUOTE):
    r = Resolution(
        found=True, full_text=(single or subs[0])[0], opinion_type=(single or subs[0])[1],
        sub_opinions=list(subs), authority=Authority(citation=CITE, case_name="Alder v. Birch", retrieved_from="test"),
    )
    ctx = CheckContext(
        ground_truth=_Source(r),
        verifier=SimpleNamespace(identity=SimpleNamespace(attest=lambda: "none"), assert_independent=lambda: None),
        audit=SimpleNamespace(append=lambda *a, **k: "x"), correlation_id="t",
        context=MatterContext(jurisdiction="ca9"), content_digest="t",
    )
    claim = Claim(claim_id="c1", text=f'It said "{quote}".', cited_authorities=[Authority(citation=CITE)], quoted_texts=[quote])
    (f,) = asyncio.run(QuoteIntegrityCheck(accuse=True).run([claim], ctx)).findings
    return f


def test_the_words_cover_every_code_of_the_store():
    assert set(WORDS) == set(_OPINION_TYPE_RANK) == set(Q._OPINION_WORDS)


@pytest.mark.parametrize("code", sorted(WORDS))
@pytest.mark.parametrize("shape", ["single", "only sub", "spaced"])
def test_each_type_is_named_in_plain_words(code, shape):
    typed = f"  {code.upper()} " if shape == "spaced" else code
    f = _quote([], (HOLDS, typed)) if shape == "single" else _quote([(OTHER, "020lead"), (HOLDS, typed)])
    if code == "040dissent":
        # Scope 3, Rule C: found only in a dissent reads unverified.
        assert f.determination is Determination.UNVERIFIED and f.reached and f.severity is None
        assert f.summary == SCOPE3_C1 and f.basis.startswith(SCOPE3_C2)
        return
    assert f.determination is Determination.VERIFIED and f.basis.endswith(" " + WORDS[code])
    assert not any(c in f.basis.lower() for c in WORDS)
    assert sum(f.basis.count(w) for w in {*WORDS.values(), UNKNOWN}) == 1


@pytest.mark.parametrize("typed", [None, "", "  ", "999madeup", "dissent"])
def test_an_unknown_type_is_said_to_be_unknown(typed):
    for f in (_quote([], (HOLDS, typed)), _quote([(OTHER, "020lead"), (HOLDS, typed)])):
        assert f.determination is Determination.VERIFIED and f.basis.endswith(" " + UNKNOWN)


D, L, C = "040dissent", "020lead", "030concurrence"
#: Scope 3, Rule C (W-C1, W-C2), and the marker for a row that only a dissent holds.
SCOPE3_C1 = 'Quotation from 912 F.2d 345 not verified (found only in a dissent)'
SCOPE3_C2 = "The wording was found only in a dissent, not in the opinion of the court. A dissent is not the holding, so veriph.ai does not verify the quotation as the court's. This is NOT a finding that the quotation is inaccurate. If the brief quotes the dissent and says so, the wording matched."
SCOPE3_DISSENT_ONLY = "found only in a dissent"
#: Found by rule U only: an article more than the quotation, and a comma.
U_ONLY = HOLDS.replace("the granite bridge", "granite bridge,")
NOTE = " Not checked: the quotation matched only once quotation marks were set aside, but it could not be placed exactly in the source"
COURT_CLOSER = "Matched in the opinion of the court, with differences the check allows; a closer match is in another opinion in this case."
CLOSER = " A closer match is in another opinion in this case."


@pytest.mark.parametrize(
    "subs,named",
    [
        ([(CURLY, L), (HOLDS, D)], COURT_CLOSER),
        ([(HOLDS, D), (CURLY, L)], COURT_CLOSER),
        ([(HOLDS, D), (CURLY, "015unamimous")], COURT_CLOSER),
        ([(HOLDS, D), (CURLY, "080onthemerits")], COURT_CLOSER),
        ([(HOLDS, L), (HOLDS, D)], WORDS[L]),
        # Scope 3, Rule C: only the dissent holds it, so it reads unverified.
        ([(OTHER, L), (HOLDS, D)], SCOPE3_DISSENT_ONLY),
        ([(MISSES, L), (HOLDS, D)], SCOPE3_DISSENT_ONLY),
        ([(EDGE, L), (HOLDS, D)], SCOPE3_DISSENT_ONLY),
        ([(HOLDS, D), (HOLDS, "030concurrence")], WORDS[D]),
        ([(CURLY, C), (HOLDS, D)], WORDS[C] + CLOSER),
        ([(HOLDS, "030concurrence"), (CURLY, D)], WORDS["030concurrence"]),
        ([(HOLDS, D), (HOLDS, "025plurality")], WORDS[D]),
        ([(CURLY, "025plurality"), (HOLDS, D)], WORDS["025plurality"] + CLOSER),
        ([(HOLDS, D), (HOLDS, "010combined")], WORDS[D]),
        ([(HOLDS, D), (HOLDS, "100trialcourt")], WORDS[D]),
        ([(HOLDS, D), (CURLY, " 020LEAD ")], COURT_CLOSER),
        ([(OTHER, L), (CURLY, None), (HOLDS, D)], UNKNOWN + CLOSER),
        ([(CURLY, "010combined"), (HOLDS, D)], WORDS["010combined"] + CLOSER),
        # Equal tiers, and a named opinion that is the closer one: no such sentence.
        ([(CURLY, L), (CURLY, D)], WORDS[L]),
        ([(CURLY, D), (CURLY, L)], WORDS[L]),
        ([(HOLDS, L), (CURLY, D)], WORDS[L]),
        ([(HOLDS, C), (HOLDS, D)], WORDS[C]),
        # Rule U, against an exact match, a normalised match and another rule-U match.
        ([(U_ONLY, L), (HOLDS, D)], COURT_CLOSER),
        ([(U_ONLY, L), (CURLY, D)], COURT_CLOSER),
        ([(U_ONLY, D), (CURLY, C)], WORDS[D] + CLOSER),
        ([(U_ONLY, L), (U_ONLY, D)], WORDS[L]),
        # Several opinions of the court: the first returned.
        ([(CURLY, "080onthemerits"), (HOLDS, L)], COURT_CLOSER),
        ([(HOLDS, "080onthemerits"), (CURLY, L)], WORDS[L]),
    ],
)
def test_the_opinion_of_the_court_is_named_first_and_nothing_else_moves(subs, named, monkeypatch):
    f = _quote(subs)
    if named is SCOPE3_DISSENT_ONLY:
        assert f.determination is Determination.UNVERIFIED and f.severity is None
        assert f.summary == SCOPE3_C1 and f.basis.startswith(SCOPE3_C2)
        return
    # A note on omitted quotation marks may follow the words.
    before, _, after = f.basis.partition(" " + named)
    assert (" " + named) in f.basis and (not after or after.startswith(NOTE)) and f.basis.count(CLOSER[1:]) == (CLOSER in named)
    monkeypatch.setattr(Q, "_named_opinion", lambda quote, texts, best: (best[2], False))
    old = _quote(subs)
    assert f.determination is old.determination is Determination.VERIFIED and f.summary == old.summary
    assert f.summary.endswith("(exact)") == any(t == HOLDS for t, _ in subs)
    assert old.basis.startswith(before + " ") and old.basis.endswith(after)
    assert f.severity is old.severity is None and f.checked_against == old.checked_against


BQ = "the [town's] duty to inspect the granite bridge arises every year"


def test_a_bracketed_match_in_the_opinion_of_the_court_is_named():
    bracketed = (f"We begin. {QUOTE}. Affirmed.", L)
    exact = (f"We begin. {BQ}. Affirmed.", D)
    assert Q._best_match(BQ, [bracketed])[0] is Q.MatchTier.BRACKETED
    for subs in ([bracketed, exact], [exact, bracketed]):
        f = _quote(subs, quote=BQ)
        # Scope 3: Rule B leaves the lead's BRACKETED match unverified, so only the dissent
        # verifies it, and Rule C reads it unverified.
        assert f.determination is Determination.UNVERIFIED and f.summary == SCOPE3_C1


@pytest.mark.parametrize("subs,code", [
    ([(HOLDS, D), (HOLDS, "  040Dissent")], D),
    ([(CURLY, "  040Dissent"), (HOLDS, D)], "  040Dissent"),
    ([(OTHER, L), (HOLDS, "080onthemerits"), (HOLDS, "015unamimous")], "080onthemerits"),
    ([(HOLDS, D), (CURLY, "015unamimous"), (HOLDS, L)], "015unamimous"),
])
def test_the_first_returned_is_the_one_named(subs, code):
    assert Q._named_opinion(QUOTE, subs, Q._best_match(QUOTE, subs))[0] == code


@pytest.mark.parametrize("tier", list(Q.MatchTier))
def test_the_verified_tiers_are_the_ones_the_builder_reports_verified(tier):
    r = Resolution(found=True, full_text=HOLDS, authority=Authority(citation=CITE, retrieved_from="test"))
    claim = Claim(claim_id="c1", text="x", cited_authorities=[Authority(citation=CITE)], quoted_texts=[QUOTE])
    f = QuoteIntegrityCheck(accuse=True)._finding_for(tier, "made-up reason", claim, claim.cited_authorities[0], r, QUOTE)
    assert (f.determination is Determination.VERIFIED) == (tier in Q._VERIFIED_TIERS)
    if tier not in Q._VERIFIED_TIERS:
        g = QuoteIntegrityCheck(accuse=True)._finding_for(
            tier, "made-up reason", claim, claim.cited_authorities[0], r, QUOTE, matched_in=D, closer_elsewhere=True)
        assert g == f


def test_the_edge_text_is_not_a_verified_match():
    assert _quote([], (EDGE, L)).determination is Determination.UNVERIFIED


@pytest.mark.parametrize("subs", [[(OTHER, L), (OTHER, D)], [(MISSES, L), (MISSES, D)], [(EDGE, L), (EDGE, D)]])
def test_a_quotation_that_is_not_verified_names_no_opinion(subs):
    f = _quote(subs)
    assert f.determination is not Determination.VERIFIED
    assert not any(w in f.basis for w in {*WORDS.values(), UNKNOWN, CLOSER, COURT_CLOSER})
    assert not any(c in f.basis.lower() for c in WORDS)


def test_the_live_path_says_the_type_is_not_known():
    f = _quote([], (HOLDS, None))
    assert f.determination is Determination.VERIFIED and f.basis.endswith(UNKNOWN)


# --- 3. the mark of an adverse-authority search that found nothing --------------------


def _printed(findings, tmp_path, monkeypatch, capsys, verifier=lambda: None):
    v = VerificationVerdict(status=VerificationVerdict.status_for(findings), findings=findings, audit_event_id="e")

    class _Gate:
        def __init__(self, **_):
            pass

        async def verify(self, _request):
            return v

    monkeypatch.setattr(cli, "SubmissionGate", _Gate)
    monkeypatch.setattr(cli, "CourtListenerSource", lambda **_: None)
    monkeypatch.setattr(cli, "_verifier", verifier)
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    brief = tmp_path / "brief.txt"
    brief.write_text("Alder v. Birch, 912 F.2d 345.", encoding="utf-8")
    capsys.readouterr()
    code = asyncio.run(cli.check(brief, "wawd", None))
    assert code == cli.EXIT_CODES[v.status]
    o = capsys.readouterr()
    return o.out + o.err


def _f(check, mode, det, **kw):
    if det is Determination.UNVERIFIED:
        kw.setdefault("reached", False)
    else:
        kw.setdefault("checked_against", [Authority(citation=CITE, retrieved_from="test")])
    return Finding(check=check, mode=mode, determination=det, summary="SUMMARYLINE", basis="BASIS", **kw)


ADV, HOLD, EXIST = CheckClass.ADVERSE_AUTHORITY_OMISSION, CheckClass.HOLDING_MISREPRESENTATION, CheckClass.CITATION_EXISTENCE


@pytest.mark.parametrize(
    "check,mode,det,kw,mark",
    [
        (ADV, FindingMode.FLAG, Determination.VERIFIED, {"bounded_negative": True}, "NOT FLAGGED"),
        (ADV, FindingMode.FLAG, Determination.VERIFIED, {"bounded_negative": False}, "NOT FLAGGED"),
        (ADV, FindingMode.FLAG, Determination.FLAGGED, {"severity": Severity.BLOCKING}, "FLAGGED    "),
        (ADV, FindingMode.FLAG, Determination.FLAGGED, {"severity": Severity.ADVISORY}, "FOR REVIEW "),
        (ADV, FindingMode.FLAG, Determination.UNVERIFIED, {}, "unverified "),
        (ADV, FindingMode.DECIDE, Determination.VERIFIED, {"bounded_negative": True}, "verified   "),
        (HOLD, FindingMode.FLAG, Determination.VERIFIED, {}, "verified   "),
        (EXIST, FindingMode.DECIDE, Determination.VERIFIED, {}, "verified   "),
    ],
)
def test_the_mark(check, mode, det, kw, mark, tmp_path, monkeypatch, capsys):
    out = _printed([_f(check, mode, det, **kw)], tmp_path, monkeypatch, capsys)
    assert f"\n{mark} SUMMARYLINE\n            BASIS\n" in out
    assert len(mark) == 11 and cli.MARKS[Determination.VERIFIED] == "verified   "


def test_the_status_is_the_same():
    f = _f(ADV, FindingMode.FLAG, Determination.VERIFIED, bounded_negative=True)
    assert VerificationVerdict.status_for([f]) is GateStatus.NOT_FLAGGED and cli.EXIT_CODES[GateStatus.NOT_FLAGGED] == 5


def test_a_verified_finding_cannot_be_for_review():
    with pytest.raises(ValueError, match="severity is only meaningful"):
        _f(ADV, FindingMode.FLAG, Determination.VERIFIED, severity=Severity.ADVISORY)
    forced = _f(ADV, FindingMode.FLAG, Determination.VERIFIED).model_copy(update={"severity": Severity.ADVISORY})
    assert not forced.is_for_review


@pytest.mark.parametrize("where", ["local", "cloud"])
def test_the_mark_is_the_same_for_a_local_and_a_cloud_model(where, tmp_path, monkeypatch, capsys):
    for k in ("BEACON_LOCAL_VERIFIER_URL", "BEACON_LOCAL_VERIFIER_MODEL", "BEACON_CLOUD_MODEL"):
        monkeypatch.delenv(k, raising=False)
    if where == "local":
        monkeypatch.setenv("BEACON_LOCAL_VERIFIER_URL", "http://127.0.0.1:9/v1")
        monkeypatch.setenv("BEACON_LOCAL_VERIFIER_MODEL", "made-up")
    else:
        monkeypatch.setenv("BEACON_NETWORK", "on")
        monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
        monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "made-up")
    real = cli._verifier
    built = []

    def verifier():
        built.append(real())
        return built[-1]

    finding = _f(ADV, FindingMode.FLAG, Determination.VERIFIED, bounded_negative=True)
    out = _printed([finding], tmp_path, monkeypatch, capsys, verifier)
    assert "\nNOT FLAGGED SUMMARYLINE\n" in out
    assert choose.model_statement(built[0])["sends_to"] == {"local": "127.0.0.1", "cloud": "api.anthropic.com"}[where]


@pytest.mark.parametrize("bounded", [True, False])
def test_the_mcp_output_of_a_not_flagged_finding_is_unchanged(bounded):
    f = _f(ADV, FindingMode.FLAG, Determination.VERIFIED, bounded_negative=bounded)
    v = VerificationVerdict(status=VerificationVerdict.status_for([f]), findings=[f], audit_event_id="e")
    (view,) = mcp_server._render(v)["findings"]
    assert view["determination"] == "not_flagged" and view["schema_determination"] == "verified"
    assert (view["mode"], view["summary"], view["basis"]) == ("flag", "SUMMARYLINE", "BASIS")


# --- 4. a file that is not UTF-8 ------------------------------------------------------


@pytest.mark.parametrize("data", [b"Caf\xe9 v. Birch, 912 F.2d 345.", b"Alder v. Birch \xe2\x82"])
@pytest.mark.parametrize("record", [False, True])
def test_a_file_that_is_not_utf8_is_refused_in_one_line(ready, tmp_path, monkeypatch, capsys, data, record):  # noqa: F811
    _no_source(monkeypatch)
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "brief.txt"
    d.write_bytes(data)
    before = sorted(p.name for p in tmp_path.iterdir())
    assert cli.main(["check", str(d), *(["--record", str(tmp_path / "r.md"), *IDS] if record else [])]) == 2
    o = capsys.readouterr()
    assert o.out == "" and o.err == f"refusing to run: {d} is not UTF-8 text\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == before


@pytest.mark.parametrize("data", ["Café v. Birch.\n".encode(), b"\xef\xbb\xbfAlder v. Birch.\n"])
def test_utf8_text_still_reaches_the_source(ready, tmp_path, monkeypatch, data):  # noqa: F811
    _no_source(monkeypatch)
    d = tmp_path / "brief.txt"
    d.write_bytes(data)
    with pytest.raises(AssertionError, match="was reached"):
        cli.main(["check", str(d)])


@pytest.mark.parametrize("data,code,reason", [
    (b"Caf\xe9 v. Birch, 912 F.2d 345.", 7, "no intake is built for this file type"),
    (b"%PDF-1.7 made-up", 6, "converter output is not UTF-8"),
])
def test_intake_of_a_file_that_is_not_utf8_is_unchanged(ready, tmp_path, monkeypatch, capsys, data, code, reason):  # noqa: F811
    monkeypatch.setattr(I, "convert", lambda src: (b"Caf\xe9", {"pages": 1, "converter": "made-up"}))
    d = tmp_path / "brief.bin"
    d.write_bytes(data)
    out = tmp_path / "out"
    assert cli.main(["intake", str(d), "--out", str(out)]) == code
    o = capsys.readouterr()
    assert reason in o.out and "refusing to run" not in o.out + o.err and "is not UTF-8 text" not in o.out + o.err
    assert (out / I.RECORD_NAME).is_file() and not (out / I.TEXT_NAME).exists()


def test_another_value_error_is_not_reported_as_encoding(ready, tmp_path, monkeypatch):  # noqa: F811
    d = tmp_path / "brief.txt"
    d.write_text("x", encoding="utf-8")

    def boom(self, *a, **k):
        raise ValueError("other")

    monkeypatch.setattr(type(d), "read_text", boom)
    with pytest.raises(ValueError, match="other"):
        cli.main(["check", str(d)])


# --- 5. a live miss -------------------------------------------------------------------


class _Client:
    def __init__(self, results, fail=False):
        self.results, self.fail = results, fail

    async def request(self, method, url, **k):
        if self.fail:
            raise httpx.ConnectError("made-up outage")
        q = (k.get("params") or {}).get("q", "")
        hits = self.results if q.startswith("citation:") else []
        return SimpleNamespace(
            status_code=200, headers={}, raise_for_status=lambda: None,
            json=lambda: {"results": hits, "count": len(hits), "next": None},
        )

    async def aclose(self):
        pass


def _hit(cite, i=1):
    return {"caseName": "Alder v. Birch", "court": "Made-up Court", "dateFiled": "1990-01-01",
            "citation": [cite], "cluster_id": i, "opinions": [{"id": i}]}


def _live(results, cite=CITE, fail=False):
    src = CourtListenerSource(client=_Client(results, fail), min_interval=0.0)
    return asyncio.run(src.resolve(cite))


@pytest.fixture
def live(isolated, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_OPINION_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("COURTLISTENER_API_TOKEN", raising=False)


@pytest.mark.parametrize("results", [[], [_hit("912 F.2d 340")]])
def test_a_live_miss_still_blocks_and_says_what_the_search_cannot_tell(live, results):
    r = _live(results)
    assert not r.found and INSIDE in r.unavailable_reason
    assert "strong but not conclusive evidence" in r.unavailable_reason and "confirm before relying on it." in r.unavailable_reason


def _live_cli(results, tmp_path, monkeypatch, *args):
    def shipped(*a, **k):
        src = CourtListenerSource(client=_Client(results), min_interval=0.0)
        return src, {"store": None, "mode": "api", "statement": "store: none (stub)"}

    monkeypatch.setattr(cli, "shipped_source", shipped)
    monkeypatch.setenv("BEACON_AUDIT_LOG", "")
    monkeypatch.chdir(tmp_path)
    if "--record" not in args:
        monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    d = tmp_path / "brief.txt"
    d.write_text(f"See Alder v. Birch, {CITE} (9th Cir. 1990).\n", encoding="utf-8")
    return cli.main(["check", str(d), *args])


def test_a_live_miss_prints_flagged_and_exits_1(live, tmp_path, monkeypatch, capsys):
    assert _live_cli([], tmp_path, monkeypatch) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert f"FLAGGED {CITE} does not resolve" in out and INSIDE in out


def test_the_record_and_the_output_show_that_no_name_was_compared(live, tmp_path, monkeypatch, capsys):
    # A record names a store; this stub has no store, so it is given an identity.
    monkeypatch.setattr(
        CourtListenerSource, "corpus_version",
        lambda self: {"source": "test", "snapshot_id": "a" * 64, "snapshot_stale": False},
    )
    nameless = {**_hit(CITE), "caseName": ""}
    r = tmp_path / "r.md"
    _live_cli([nameless], tmp_path, monkeypatch, "--record", str(r), *IDS)
    out = " ".join(capsys.readouterr().out.split())
    assert f"verified {CITE} resolves to a real opinion" in out and "Note: " + NOT_COMPARED in out
    assert NOT_COMPARED in " ".join(r.read_text(encoding="utf-8").split())


def test_a_live_hit_a_westlaw_cite_and_an_outage_do_not_say_it(live):
    hit, wl, down = _live([_hit(CITE)]), _live([], "2019 WL 1234567"), _live([], fail=True)
    assert hit.found and not wl.found and not down.found
    assert "unreachable" in down.unavailable_reason and wl.coverage_gap
    for r in (hit, wl, down):
        assert INSIDE not in (r.unavailable_reason or "")


def test_a_local_miss_does_not_say_it(ready, tmp_path, monkeypatch, capsys):  # noqa: F811
    monkeypatch.chdir(tmp_path)  # `check` writes its audit log in the folder it runs in
    d = tmp_path / "brief.txt"
    d.write_text(f"See Alder v. Birch, {CITE} (9th Cir. 1990).\n", encoding="utf-8")
    cli.main(["check", str(d)])
    out = capsys.readouterr().out
    assert CITE in out and "inside an opinion" not in out
