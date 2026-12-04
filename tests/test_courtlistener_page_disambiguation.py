"""The API path's name check reads EVERY decision on the search page, not the first.

For 439 U.S. 1046 the index returned 10 decisions and the brief's *Matthews v. United
States* was 7th, so comparing the first (*Millar v. Commissioner*) accused a real
citation. The cases were pre-registered, including one for a cut-off page. Driven end
to end through the source and the check, with the real comparator.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.groundtruth.courtlistener import CourtListenerSource
from beacon.schema import Authority, Claim, Determination


@pytest.fixture(autouse=True)
def _beacon_network_on(monkeypatch):
    """This file drives the gated CourtListener client; keep its earlier behaviour."""
    monkeypatch.setenv("BEACON_NETWORK", "on")


CITE = "439 U.S. 1046"

#: The page the index returned for 439 U.S. 1046:
#: count 10, `next` null, every result bearing the cite, in the order returned.
SEQ_344 = [
    "Millar v. Commissioner",
    "Scott v. United States",
    "Brown v. United States",
    "Public Service Co. of New Hampshire v. Nuclear Regulatory Commission",
    "Fisher v. Board of Education",
    "North Carolina v. Butler",
    "Matthews v. United States",
    "Parker v. United States",
    "Pavlecka v. Banner",
    "Mapes v. United States",
]


def _page(names: list[str], *, count: int | None = None, truncated: bool = False) -> dict:
    return {
        "count": count if count is not None else len(names),
        "next": "https://www.courtlistener.com/api/rest/v4/search/?page=2" if truncated else None,
        "results": [
            {"caseName": n, "citation": [CITE], "dateFiled": "1979-01-08",
             "absolute_url": f"/opinion/{i}/x/", "opinions": [{"id": i}]}
            for i, n in enumerate(names, start=1)
        ],
    }


def _finding(page: dict, brief_name: str):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("q", "").startswith("citation:("):
            return httpx.Response(200, json=page)
        return httpx.Response(200, json={"count": 0, "results": []})

    source = CourtListenerSource(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
                                 min_interval=0.0)
    ctx = SimpleNamespace(ground_truth=source, record_ground_truth=lambda *a, **k: None)
    claim = Claim(claim_id="c1", text=f"{brief_name}, {CITE}.",
                  cited_authorities=[Authority(citation=CITE, case_name=brief_name)])
    findings = asyncio.run(CitationExistenceCheck().run([claim], ctx)).findings
    assert len(findings) == 1, findings
    return findings[0]


def test_row_126_the_real_page_is_withheld_not_accused() -> None:
    """The brief's name is 7th of 10. Ten is past the cap, so the agreeing
    caption may be a coincidence: neither a mismatch nor a confirmation."""
    f = _finding(_page(SEQ_344), "Matthews v. United States")
    assert f.determination is Determination.VERIFIED
    assert f.name_mismatch is None
    assert "was NOT confirmed" in f.basis and "10 decisions" in f.basis


def test_r1_the_brief_names_a_later_decision_on_a_small_page() -> None:
    f = _finding(_page(["Smith v. Jones", "Doe v. Roe"]), "Doe v. Roe")
    assert f.determination is Determination.VERIFIED
    assert f.name_mismatch is None
    assert [a.case_name for a in f.checked_against] == ["Doe v. Roe"]


def test_r1_holds_at_the_cap_of_nine() -> None:
    """The boundary: nine decisions is still a small page. Without this, `n < 9` in place
    of `n <= 9` passed every other test and the replay check."""
    names = [f"Party{i} v. Other{i}" for i in range(1, 9)] + ["Doe v. Roe"]
    f = _finding(_page(names), "Doe v. Roe")
    assert f.determination is Determination.VERIFIED
    assert f.name_mismatch is None
    assert [a.case_name for a in f.checked_against] == ["Doe v. Roe"]


def test_r2_two_agreeing_decisions_are_one_case() -> None:
    f = _finding(_page(["Smith v. Jones", "Hill v. United States", "Basil Hill v. United States"]),
                 "Hill v. United States")
    assert f.determination is Determination.VERIFIED
    assert [a.case_name for a in f.checked_against] == ["Hill v. United States"]


def test_r3_an_agreeing_name_on_a_cut_off_page_is_withheld() -> None:
    f = _finding(_page(["Smith v. Jones", "Doe v. Roe", "Able v. Baker"], count=25, truncated=True),
                 "Doe v. Roe")
    assert f.determination is Determination.VERIFIED
    assert f.name_mismatch is None
    assert "was NOT confirmed" in f.basis and "25 decisions, of which 3 were returned" in f.basis


def test_r4_no_decision_on_a_complete_page_carries_the_name() -> None:
    f = _finding(_page(["Smith v. Jones", "Able v. Baker", "Carter v. Dunn"]), "Doe v. Roe")
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert "carries 3 decisions and none of them is named that" in f.basis


def test_r5_t3_a_cut_off_page_accuses_and_says_how_much_was_read() -> None:
    f = _finding(_page(["Smith v. Jones", "Able v. Baker", "Carter v. Dunn"], count=25, truncated=True),
                 "Doe v. Roe")
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert "none of the first 3 of the 25 is named that, and the rest were not read" in f.basis


def test_control_the_first_decision_agrees() -> None:
    """Passes on both trees: the rule does not touch a page whose first result agrees."""
    f = _finding(_page(["Doe v. Roe", "Smith v. Jones"]), "Doe v. Roe")
    assert f.determination is Determination.VERIFIED
    assert "decisions" not in f.basis


def test_control_a_single_decision_page_is_unchanged() -> None:
    """Passes on both trees: one decision, and it is not the brief's."""
    f = _finding(_page(["Smith v. Jones"]), "Doe v. Roe")
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert "decisions" not in f.basis
