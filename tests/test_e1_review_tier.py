"""E1 holding flags render as "review this passage", with the type and its measured rate.

Shipped flags carry the Opus 4.8 row's per-type rates, and an earlier rule is reversed, so
the type shows on each flag in neutral wording. No E1 flag says the brief is wrong, and no
figure states how often a flag is right (the test set's 94:584 balance is artificial).

A rate prints only when the running verifier's model and the live `_QUESTION` match the
measured row. Every other case prints the mismatch sentence.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import re
from pathlib import Path

import pytest

from beacon.checks import holding
from beacon.checks.base import CheckContext
from beacon.checks.holding import HoldingMisrepresentationCheck
from beacon.datapaths import data_root_if_set
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.verifier.base import ModelTier, VerifierIdentity

REPO = Path(__file__).resolve().parent.parent
_DATA_ROOT = data_root_if_set()
PER_TYPE = (_DATA_ROOT / "e1-per-type-2026-10-22/per-type.json"
            if _DATA_ROOT is not None else None)

#: Any of these in an E1 flag's summary or basis reads as an accusation, or as a
#: statement of how often a flag is right. `is right` is refused except in the approved
#: REVIEW_BASIS sentence, which says Beacon has NOT decided whether the brief is right.
ACCUSING = re.compile(
    r"wrong|incorrect|mischaracteri|misstat|\bfalse\b|error|fabricat|not support|unsupport"
    r"|misrepresent|misquot|hallucinat|erroneous|mistake|flawed|invalid|bad law"
    r"|precision|accura|reliab|% of flags|of (these|the) flags|flags? (were|was|are)\b"
    r"|(?<!whether the brief )is right",
    re.I,
)

_TEXT = (
    "We hold that the statute requires notice because the purpose of the provision is "
    "to ensure that affected parties can respond. The reasoning in Mathews controls: "
    "where the private interest is substantial, additional process is due. We therefore "
    "conclude that the district court read the requirement narrowly, and we explain why. "
) * 12


def _rates() -> dict:
    return json.loads(holding.E1_RATES_PATH.read_bytes())


def _findings(answer: str, model: str = "claude-opus-4-8"):
    class _Adj:
        def __init__(self) -> None:
            self.answer, self.reasoning, self.confidence = answer, "model reasoning", 0.9

    class _V:
        identity = VerifierIdentity(provider="anthropic", model=model, tier=ModelTier.REASONING)

        def assert_independent(self):
            return None

        async def adjudicate(self, *a, **k):
            return _Adj()

    class _A:
        def append(self, *a, **k):
            return "x"

    class _S:
        name = "test"

        def corpus_version(self):
            return {"snapshot": "t"}

        async def resolve(self, citation, *, need_text=False, asserted_name=None):
            r = Resolution(
                found=True,
                full_text=_TEXT,
                opinion_type="020lead",
                authority=Authority(citation="347 U.S. 483", retrieved_from="test"),
            )
            r.name_confirmed = True
            return r

        async def search(self, q, **k):
            return []

    ctx = CheckContext(
        ground_truth=_S(), verifier=_V(), audit=_A(), correlation_id="t",
        context=MatterContext(jurisdiction="ca9"), content_digest="t",
    )
    claim = Claim(
        claim_id="c1",
        text="X is always required.",
        cited_authorities=[Authority(citation="347 U.S. 483", case_name="Brown v. Board")],
    )
    return asyncio.run(HoldingMisrepresentationCheck().run([claim], ctx)).findings


REVIEW_TYPES = ("CONTRADICTED", "OVERSTATED", "NOT_ADDRESSED")
NO_ANSWER = "PERHAPS"  # not a verdict token: reaches the NON_VERDICT branch


def _rendered(answer: str, model: str = "claude-opus-4-8") -> str:
    [f] = _findings(answer, model)
    return f"{f.summary}\n{f.basis}"


class TestPins:
    def test_rates_file_is_the_pinned_sha(self):
        assert hashlib.sha256(holding.E1_RATES_PATH.read_bytes()).hexdigest() == holding.E1_RATES_SHA256

    def test_live_prompt_is_the_measured_prompt(self):
        """A prompt change without a re-measure fails here, before any user sees a
        rate that describes a different prompt."""
        live = hashlib.sha256(holding._QUESTION.encode()).hexdigest()
        assert _rates()["question_sha256"] == live

    def test_rates_describe_the_shipped_verifier(self):
        from beacon.verifier.base import AnthropicVerifier

        assert _rates()["verifier_model"] == AnthropicVerifier.DEFAULT_MODELS[ModelTier.REASONING]

    def test_extract_reproduces_the_file(self):
        if PER_TYPE is None:
            pytest.skip("$BEACON_DATA_ROOT is not set; NOT RUN")
        if not PER_TYPE.exists():
            pytest.skip(f"NOT RUN: {PER_TYPE} is not on this machine")
        spec = importlib.util.spec_from_file_location("x", REPO / "evals" / "e1_per_type_extract.py")
        x = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(x)
        base = x.subprocess.run(
            ["git", "-C", str(REPO), "show", f"{x.ROW_BASE_COMMIT}:src/beacon/checks/holding.py"],
            capture_output=True, text=True, check=True,
        ).stdout
        assert x.build(PER_TYPE.read_bytes(), base) == holding.E1_RATES_PATH.read_bytes()


class TestEveryE1FlagIsAReviewPrompt:
    @pytest.mark.parametrize("verdict", REVIEW_TYPES)
    def test_type_shows_in_neutral_wording(self, verdict):
        [f] = _findings(verdict)
        assert f.determination is Determination.FLAGGED and f.is_for_review
        assert f.summary.startswith("Worth a second look: 347 U.S. 483 (automated reading: ")
        assert holding.REVIEW_READINGS[verdict] in f.summary

    @pytest.mark.parametrize("model", ["claude-opus-4-8", "claude-opus-5-5"])
    @pytest.mark.parametrize("answer", [*REVIEW_TYPES, NO_ANSWER])
    def test_no_e1_flag_renders_accusing_wording(self, answer, model):
        text = _rendered(answer, model)
        assert not ACCUSING.search(text), ACCUSING.search(text)

    @pytest.mark.parametrize(
        "planted",
        [
            "the brief is wrong", "This citation is unsupported.", "misrepresents the holding",
            "a hallucinated case", "80% of flags are real", "of these flags, 3 were right",
            "the flag is right", "bad law",
        ],
    )
    def test_positive_control_the_regex_fires(self, planted):
        assert ACCUSING.search(planted)

    def test_positive_control_the_approved_basis_alone_passes(self):
        assert not ACCUSING.search(holding.REVIEW_BASIS)


class TestRatesPrintOnlyOnAMatch:
    @pytest.mark.parametrize("verdict", REVIEW_TYPES)
    def test_rate_sentence_carries_the_pinned_counts(self, verdict):
        r = _rates()
        t = r["types"][verdict]
        expected = (
            f"In testing, this reading was given to {t['e1']} of {r['n_clean']} citations "
            f"labeled correct, and to {t['e2']} of {r['n_pos']} labeled problems."
        )
        assert expected in _rendered(verdict)

    def test_the_figures_are_the_opus_4_8_row(self):
        """The ruling names these numbers; a re-measure changes this test too."""
        r = _rates()
        assert (r["n_clean"], r["n_pos"]) == (584, 94)
        assert {k: (v["e1"], v["e2"]) for k, v in r["types"].items()} == {
            "CONTRADICTED": (23, 8), "OVERSTATED": (113, 6), "NOT_ADDRESSED": (94, 75),
        }
        assert r["no_answer_clean"] == 3

    def test_no_answer_carries_its_count_and_stays_unverified(self):
        [f] = _findings(NO_ANSWER)
        assert f.determination is Determination.UNVERIFIED
        assert f.basis.startswith(holding.NON_VERDICT_BASIS)
        r = _rates()
        assert f"no answer on {r['no_answer_clean']} of {r['n_clean']} citations labeled correct" in f.basis

    @pytest.mark.parametrize("answer", [*REVIEW_TYPES, NO_ANSWER])
    def test_another_verifier_gets_no_rate(self, answer):
        text = _rendered(answer, "claude-opus-5-5")
        assert holding.RATE_MISMATCH in text and "In testing" not in text

    def test_a_changed_prompt_gets_no_rate(self, monkeypatch):
        monkeypatch.setattr(holding, "_QUESTION", holding._QUESTION + " ")
        text = _rendered("OVERSTATED")
        assert holding.RATE_MISMATCH in text and "In testing" not in text

    def test_a_tampered_rates_file_gets_no_rate(self, monkeypatch, tmp_path):
        bad = tmp_path / "e1_per_type.json"
        bad.write_bytes(holding.E1_RATES_PATH.read_bytes().replace(b'"e1": 23', b'"e1": 2'))
        monkeypatch.setattr(holding, "E1_RATES_PATH", bad)
        text = _rendered("CONTRADICTED")
        assert holding.RATE_MISMATCH in text and "In testing" not in text

    def test_positive_control_the_matched_case_does_print_a_rate(self):
        """Without this, the three mismatch tests pass on a renderer that never
        prints a rate at all."""
        assert "In testing" in _rendered("CONTRADICTED")
