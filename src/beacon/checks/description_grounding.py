"""Is a privilege-log description CONTRADICTED by the document it describes?

🔑 WHY THIS CHECK EXISTS. Relativity's aiR for Privilege grounds the excerpt it
QUOTES and does not verify the sentence it WRITES. From its own documentation:

    "When aiR for Privilege receives the analysis results from the LLM it checks
     all citations against the document's extracted text to search for
     Ungrounded Citations."

and, of the description, only:

    "Each document's Draft Log Description will be based on the extracted text
     within the four corners of the document."

The first is a check. The second is an intent. **The sentence it writes is the
one that goes on the log and gets served.**

🔴 WHO CAN RUN THIS. A privilege log describes WITHHELD documents, which are by
definition not in the production — so the receiving party cannot run it at all.
This is a PRE-SERVICE QC pass the producing party runs on its own log, before it
is served and while a defect is still free to fix. That is a different product
from a log-only audit of a log you received.

⭐ THE GOVERNING RULE: CONTRADICTION FLAGS, ABSENCE ABSTAINS.

Absence of support over an incomplete extraction is indistinguishable from a
description that is genuinely unsupported. A check that flags on absence
concentrates its false accusations on documents that OCR'd badly — a bias with a
direction, and the worst one to explain to a court.

⚠️ And the cost is asymmetric in a way cite-check's is not: telling a lawyer
their log entry misdescribes a document is an assertion about their professional
conduct that opposing counsel would be glad to have. Output says "not supported
by the text we could read" and NEVER "misdescribes" — the first is a statement
about our search, the second about their conduct.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class AbstainCode(str, Enum):
    """Every reason this check declines, enumerated BEFORE the flag logic.

    🔑 A refusal enumerated in advance is a control. A refusal discovered later
    is a patch — and it arrives after the wrong answer has already shipped.
    """

    EXTRACTION_EMPTY = "A1"          # nothing readable at all
    EXTRACTION_PARTIAL = "A2"        # truncated; support may lie past the window
    REDACTED_REGION = "A3"           # support may sit under a redaction
    AMBIGUOUS_REFERENT = "A4"        # "counsel", "the client" — no name to bind
    METADATA_ASSERTION = "A5"        # lives in the load file, not the body
    LEGAL_CONCLUSION = "A6"          # no fact in the four corners can contradict
    CATEGORICAL_ENTRY = "A7"         # one description, many documents
    DOCUMENT_UNAVAILABLE = "A8"      # the runner was not given the document
    NEGATIVE_ASSERTION = "A9"        # "does not discuss X" — unfalsifiable here
    FAMILY_REFERENT = "A10"          # grounded in the attachment, not the parent


#: 🔑 A1, A2 and A3 are the same failure in three costumes — we could not read
#: the place the answer would be. They stay separate because the OPERATOR'S
#: REMEDY differs (re-OCR, raise the cap, consult the unredacted copy), and a
#: single "could not verify" hides which one applies.
_UNREADABLE = frozenset(
    {AbstainCode.EXTRACTION_EMPTY, AbstainCode.EXTRACTION_PARTIAL,
     AbstainCode.REDACTED_REGION}
)

ABSTAIN_REASONS: dict[AbstainCode, str] = {
    AbstainCode.EXTRACTION_EMPTY:
        "no readable text was extracted from the document, so the description "
        "could not be compared against it. This is not a finding that the "
        "description is unsupported",
    AbstainCode.EXTRACTION_PARTIAL:
        "the document text was truncated before the region this assertion "
        "concerns, so support may exist outside the window that was read",
    AbstainCode.REDACTED_REGION:
        "the assertion concerns a region that is redacted in the text available "
        "here, where absence of support is guaranteed rather than evidential",
    AbstainCode.AMBIGUOUS_REFERENT:
        "the description refers to a participant by role rather than by name, "
        "and binding an unnamed role to a person would accuse a description "
        "that may be correct",
    AbstainCode.METADATA_ASSERTION:
        "this assertion is drawn from load-file metadata rather than from the "
        "document body, so the document text is the wrong source to check it "
        "against",
    AbstainCode.LEGAL_CONCLUSION:
        "this assertion is a legal characterization, which no fact within the "
        "four corners of the document can contradict",
    AbstainCode.CATEGORICAL_ENTRY:
        "this log entry describes a group of documents, so there is no single "
        "source to ground it against; testing one member would invent a "
        "denominator",
    AbstainCode.DOCUMENT_UNAVAILABLE:
        "the document this entry describes was not supplied to the check. The "
        "log is not treated as wrong because our input set is incomplete",
    AbstainCode.NEGATIVE_ASSERTION:
        "the description asserts an absence, which the presence of text cannot "
        "confirm and an incomplete extraction cannot refute",
    AbstainCode.FAMILY_REFERENT:
        "the assertion appears to concern an attachment rather than this "
        "document, and grounding it against the parent alone would accuse a "
        "correct description",
}


class AssertionClass(str, Enum):
    """Where an assertion's truth actually lives.

    🔴 Grounding all three against document text false-accuses on two of them.
    A description saying "Email from J. Smith, 3 March 2021" states facts drawn
    from the LOAD FILE; checking them against body text would flag every
    correctly-logged email in the production.
    """

    TEXTUAL = "textual"                    # groundable here
    METADATA = "metadata"                  # groundable, but against the load file
    LEGAL_CONCLUSION = "legal_conclusion"  # groundable nowhere


#: Participants, dates and transmission facts come from the load file. Deliberately
#: broad: a false METADATA classification costs an abstention, a false TEXTUAL one
#: costs a possible accusation, and the asymmetry decides which way to lean.
_METADATA_MARKERS = re.compile(
    r"\b(?:email|e-mail|letter|memorandum|memo|fax|text message)\s+(?:from|to|dated)\b"
    # 🔴 NARROWED. This read r"\b(?:from|to|cc|...)\b", and \bto\b matches
    # ordinary English: "the decision TO terminate" was classified METADATA and
    # abstained. A short candidate meeting a pattern written for a long one --
    # the same defect that captured a description column via a two-character
    # heading match. Transmission words now require a following name-ish token.
    r"|\b(?:from|to|cc|bcc)\s*:\s*\S"
    r"|\bcopied to\b|\bsent (?:to|by)\b|\bdated\b|\bdate\s*:"
    r"|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b"
    r"|\b(?:january|february|march|april|may|june|july|august|september|october"
    r"|november|december)\s+\d{1,2},?\s+\d{4}\b",
    re.I,
)

#: The vocabulary of a privilege claim. These are conclusions ABOUT a document,
#: not statements OF its contents, and nothing in the four corners refutes them.
_LEGAL_CONCLUSION_MARKERS = re.compile(
    r"\b(?:reflect(?:ing|s)?|seek(?:ing|s)?|provid(?:ing|es)|render(?:ing|s)?|"
    r"contain(?:ing|s)?|convey(?:ing|s)?)\s+legal\s+(?:advice|analysis|opinion)\b"
    r"|\bprepared\s+in\s+anticipation\s+of\s+litigation\b"
    r"|\battorney[- ]client\s+(?:privilege|communication)\b"
    r"|\bwork[- ]product\b"
    r"|\bat\s+the\s+(?:request|direction)\s+of\s+counsel\b"
    r"|\bfor\s+the\s+purpose\s+of\s+(?:obtaining|providing)\s+legal\b",
    re.I,
)

#: Role words with no name attached. "counsel", "the client", "outside advisors".
_AMBIGUOUS_REFERENT = re.compile(
    r"\b(?:in[- ]house\s+)?counsel\b|\bthe\s+client\b|\battorney(?:s)?\b"
    r"|\boutside\s+(?:counsel|advisors?)\b|\blegal\s+(?:team|department)\b",
    re.I,
)

_NEGATIVE_ASSERTION = re.compile(
    r"\b(?:does\s+not|do\s+not|did\s+not|no\s+longer|without\s+any|"
    r"contains?\s+no|makes?\s+no)\b",
    re.I,
)

_FAMILY_REFERENT = re.compile(
    r"\b(?:attach(?:ing|ed|ment)|enclos(?:ing|ed|ure)|forwarding)\b", re.I
)


@dataclass(frozen=True)
class Assertion:
    """One factual claim pulled out of a log description."""

    text: str
    assertion_class: AssertionClass


def classify_assertion(text: str) -> AssertionClass:
    """Where does this assertion's truth live?

    ⭐ Runs BEFORE any grounding. Order matters: a legal conclusion that also
    names a date is still a legal conclusion, because the conclusion is the part
    a document cannot contradict.
    """
    if _LEGAL_CONCLUSION_MARKERS.search(text):
        return AssertionClass.LEGAL_CONCLUSION
    if _METADATA_MARKERS.search(text):
        return AssertionClass.METADATA
    return AssertionClass.TEXTUAL


@dataclass(frozen=True)
class GroundingInput:
    """One log entry paired with the document it claims to describe."""

    control_number: str
    description: str
    document_text: str | None          # None = the runner was not given it
    text_truncated: bool = False
    redaction_markers: int = 0
    is_categorical: bool = False       # one entry covering many documents


@dataclass(frozen=True)
class Refusal:
    code: AbstainCode
    reason: str

    @property
    def unreadable(self) -> bool:
        """Did we fail to READ, as opposed to failing to apply?

        ⭐ The operator's remedy differs by group — re-OCR or widen the window
        versus 'this assertion was never checkable here' — and a report that
        collapses them tells nobody what to do next.
        """
        return self.code in _UNREADABLE


def refuse(item: GroundingInput, assertion: Assertion) -> Refusal | None:
    """Every reason to decline, checked BEFORE any contradiction logic.

    🔑 Returns None only when all four flag preconditions can still be met.
    Nothing downstream may flag without this returning None first.

    ⚠️ Order is deliberate and load-bearing. Availability precedes readability
    precedes applicability: a document we were never given cannot be described
    as badly extracted, and an assertion that is a legal conclusion was never
    checkable no matter how clean the text.
    """
    # --- availability -----------------------------------------------------
    if item.is_categorical:
        return Refusal(AbstainCode.CATEGORICAL_ENTRY,
                       ABSTAIN_REASONS[AbstainCode.CATEGORICAL_ENTRY])
    if item.document_text is None:
        return Refusal(AbstainCode.DOCUMENT_UNAVAILABLE,
                       ABSTAIN_REASONS[AbstainCode.DOCUMENT_UNAVAILABLE])

    # --- applicability, before readability --------------------------------
    # 🔑 Checked ahead of extraction quality on purpose: an assertion that is a
    # legal conclusion is not checkable against ANY text, so reporting it as an
    # extraction problem would send the operator to re-OCR a document that would
    # not have answered the question however well it scanned.
    if assertion.assertion_class is AssertionClass.LEGAL_CONCLUSION:
        return Refusal(AbstainCode.LEGAL_CONCLUSION,
                       ABSTAIN_REASONS[AbstainCode.LEGAL_CONCLUSION])
    if assertion.assertion_class is AssertionClass.METADATA:
        return Refusal(AbstainCode.METADATA_ASSERTION,
                       ABSTAIN_REASONS[AbstainCode.METADATA_ASSERTION])
    if _NEGATIVE_ASSERTION.search(assertion.text):
        return Refusal(AbstainCode.NEGATIVE_ASSERTION,
                       ABSTAIN_REASONS[AbstainCode.NEGATIVE_ASSERTION])
    if _FAMILY_REFERENT.search(assertion.text):
        return Refusal(AbstainCode.FAMILY_REFERENT,
                       ABSTAIN_REASONS[AbstainCode.FAMILY_REFERENT])
    if _AMBIGUOUS_REFERENT.search(assertion.text):
        return Refusal(AbstainCode.AMBIGUOUS_REFERENT,
                       ABSTAIN_REASONS[AbstainCode.AMBIGUOUS_REFERENT])

    # --- readability ------------------------------------------------------
    if not item.document_text.strip():
        return Refusal(AbstainCode.EXTRACTION_EMPTY,
                       ABSTAIN_REASONS[AbstainCode.EXTRACTION_EMPTY])
    if item.text_truncated:
        return Refusal(AbstainCode.EXTRACTION_PARTIAL,
                       ABSTAIN_REASONS[AbstainCode.EXTRACTION_PARTIAL])
    if item.redaction_markers:
        return Refusal(AbstainCode.REDACTED_REGION,
                       ABSTAIN_REASONS[AbstainCode.REDACTED_REGION])
    return None


#: 🔴 THE PROMPT IS THE SAFETY CONTROL, not the code around it. The model is the
#: only thing that can flag, so "absence abstains" has to be true of the QUESTION
#: it is asked — a prompt asking "is this supported?" invites a flag on silence,
#: which is the bias this whole design forbids.
#:
#: ⚠️ Note the response template is REASONING-then-ANSWER (verifier/base.py), so
#: the verdict is written after the analysis rather than committed before it.
_CONTRADICTION_PROMPT = (
    "Does the DOCUMENT positively state something INCOMPATIBLE with the "
    "ASSERTION?\n\n"
    "You are NOT being asked whether the document supports the assertion. "
    "Silence is not incompatibility. If the document simply does not address "
    "the assertion, the answer is NOT_CONTRADICTED — that is the correct answer "
    "for the great majority of documents and you should give it freely.\n\n"
    "Answer CONTRADICTED only if the document affirmatively says something that "
    "cannot both be true alongside the assertion, and only if you can quote the "
    "sentence that does so.\n\n"
    "Begin REASONING by quoting the incompatible sentence if there is one.\n"
    "Begin ANSWER with exactly one of: CONTRADICTED, NOT_CONTRADICTED."
)

_VERDICT_TOKENS = ("NOT_CONTRADICTED", "CONTRADICTED")


@dataclass(frozen=True)
class Grounding:
    """The outcome for one assertion. Three states, never two.

    🔑 `refusal` and `contradicted` are not complements. An assertion may be
    declined (refusal set), contradicted (True), or examined and found not
    contradicted (False) — and collapsing the first into either of the others is
    the defect this module was designed backwards from.
    """

    control_number: str
    assertion: str
    refusal: Refusal | None = None
    contradicted: bool | None = None
    quote: str = ""
    reasoning: str = ""

    def __bool__(self) -> bool:  # pragma: no cover - guard, not convenience
        raise TypeError(
            "Grounding has no truth value: a refusal is not a pass and not a "
            "flag. Test .refusal / .contradicted explicitly."
        )


async def adjudicate(item: GroundingInput, assertion: Assertion, verifier) -> Grounding:
    """Ask whether the document CONTRADICTS the assertion. Refusals first.

    🛑 Fails closed on an unparseable verdict. A verdict we could not read is not
    a clearance — and on this check a wrong clearance is cheap while a wrong flag
    accuses a lawyer of misdescribing a document.
    """
    refusal = refuse(item, assertion)
    if refusal is not None:
        return Grounding(item.control_number, assertion.text, refusal=refusal)

    adj = await verifier.adjudicate(
        question=_CONTRADICTION_PROMPT,
        source_material=f"DOCUMENT\n{item.document_text}",
        claim=f"ASSERTION FROM THE PRIVILEGE LOG\n{assertion.text}",
        max_tokens=1536,
    )
    answer = (adj.answer or "").strip().upper()
    # Longest-first: NOT_CONTRADICTED must never be read as CONTRADICTED.
    present = [t for t in _VERDICT_TOKENS if answer.startswith(t)]
    if not present:
        return Grounding(
            item.control_number, assertion.text,
            refusal=Refusal(
                AbstainCode.EXTRACTION_EMPTY,
                "the verifier did not return a recognized verdict, so no "
                "determination was made. This is not a finding that the "
                "description is supported",
            ),
            reasoning=adj.reasoning or "",
        )
    return Grounding(
        item.control_number, assertion.text,
        contradicted=(present[0] == "CONTRADICTED"),
        reasoning=adj.reasoning or "",
    )


def finding_text(g: Grounding) -> str:
    """User-facing wording. Binding, and narrower than the evidence permits.

    ⭐ "not supported by the text we could read" is a statement about OUR SEARCH.
    "misdescribes" is a statement about a lawyer's professional conduct, and it
    is the sentence opposing counsel would most like to quote. The check never
    produces the second one.
    """
    if g.refusal is not None:
        return (
            f"{g.control_number}: not checked — {g.refusal.reason} "
            f"[{g.refusal.code.value}]"
        )
    if g.contradicted:
        return (
            f"{g.control_number}: the description states {g.assertion!r}, and "
            f"the document text we could read states something incompatible "
            f"with it. This is a discrepancy to resolve before service, not a "
            f"finding about the accuracy of the privilege claim"
        )
    return f"{g.control_number}: no contradiction found in the text we could read"
