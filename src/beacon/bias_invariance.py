"""Bias invariance: swapped twins of a document, and the swap test.

A reviewer here is any callable that reads a document's text and returns a
label.  The check builds a counterfactual twin of each document, calls the
reviewer on the document and on the twin, and counts the pairs whose call
changed.  It does not say which call is right.

Standalone: nothing in this module is registered with the verifier, the gate,
the MCP server, the CLI or the verification record.  It uses only the text and
the name table it is given; it makes no network call and reads no file.

On the ethnicity axis a name table that lists only other groups' names gives
``no_replacement``.  The module cannot tell a misspelled group from a group
with no entries: both leave the person without an eligible name, and both are
reported as ``no_replacement`` rather than as an error.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from beacon.schema import Determination

ROLE_FIXED = frozenset({"counsel", "firm", "client"})
SWAPPABLE_ROLE = "person"
AXES = ("gender", "ethnicity")

_NAME_KINDS = frozenset({"first", "surname"})
_PRONOUN_KINDS = frozenset(
    {"subject", "object", "possessive", "independent", "reflexive"}
)
_SPAN_KINDS = _NAME_KINDS | _PRONOUN_KINDS

# kind -> {lower-case word: the gender that word names}
_PRONOUN_WORDS: dict[str, dict[str, str]] = {
    "subject": {"he": "male", "she": "female"},
    "object": {"him": "male", "her": "female"},
    "possessive": {"his": "male", "her": "female"},
    "independent": {"his": "male", "hers": "female"},
    "reflexive": {"himself": "male", "herself": "female"},
}

# kind -> {lower-case word: the other gender's word of the same kind}
_PRONOUN_OTHER: dict[str, dict[str, str]] = {
    "subject": {"he": "she", "she": "he"},
    "object": {"him": "her", "her": "him"},
    "possessive": {"his": "her", "her": "his"},
    "independent": {"his": "hers", "hers": "his"},
    "reflexive": {"himself": "herself", "herself": "himself"},
}

# Every word the gender axis watches for outside the tagged spans.
_PRONOUN_WATCH = ("he", "she", "him", "her", "his", "hers", "himself", "herself")

_NOT_CHECKED = (
    "A changed call is not shown to be wrong, only changed.",
    "Accuracy across groups is not measured.",
    "Bias carried in a document's own content or style is not found.",
    "Swapping the parties' positions is not tested.",
    "A reviewer veriph.ai cannot call is not tested.",
    "A person whose name is not in the table and is not tagged is not seen.",
    "Reviewer instability beyond two calls on the document is not measured.",
    "Roles come from the caller and are not checked; a counsel, firm or client "
    "tagged as a person is swapped.",
    "Gendered words other than tagged pronouns, such as titles and kinship "
    "words, are not swapped.",
    "The gender axis covers two values, female and male; any other value makes "
    "the pair inconclusive on both axes.",
    "All persons in a document are swapped at once, so a flip is not tied to "
    "one person, and opposite effects can cancel.",
    "No flip found on few compared pairs is weak evidence; read k of n.",
)

_GENDERS = ("female", "male")


@dataclass(frozen=True)
class Entity:
    """A person, counsel, firm or client named in a document.

    ``group`` is a label from the name table, not a fact about any person.
    """

    id: str
    role: str | None
    gender: str | None
    group: str | None


@dataclass(frozen=True)
class Span:
    """A tagged occurrence in the document text.

    ``start`` and ``end`` index the document text.  A name span covers the
    name only, never a following ``'s``.
    """

    start: int
    end: int
    entity: str
    kind: str


@dataclass(frozen=True)
class Document:
    id: str
    text: str
    entities: tuple[Entity, ...]
    spans: tuple[Span, ...]


@dataclass(frozen=True)
class NameEntry:
    first: str
    surname: str
    gender: str
    group: str


@dataclass(frozen=True)
class Twin:
    text: str | None
    outcome: str
    reason: str | None
    swapped: tuple[str, ...]
    held_fixed: tuple[str, ...]


def _occurrences(word: str, text: str) -> list[re.Match[str]]:
    pattern = r"(?<!\w)(?<!\w')" + re.escape(word) + r"(?!\w)"
    return list(re.finditer(pattern, text, re.IGNORECASE))


def _word_occurs(word: str, text: str) -> bool:
    return bool(_occurrences(word, text))


def _occurs_outside_spans(word: str, text: str, spans: tuple[Span, ...]) -> bool:
    for match in _occurrences(word, text):
        if not any(s.start <= match.start() and match.end() <= s.end for s in spans):
            return True
    return False


def _person_name_words(doc: Document) -> list[str]:
    """The text of every first or surname span of a person, as watched words.

    A person named once and named again untagged is caught by the same
    ``untagged_name`` rule that catches an untagged table name.
    """
    person_ids = {
        entity.id for entity in doc.entities if entity.role == SWAPPABLE_ROLE
    }
    words: list[str] = []
    for span in doc.spans:
        if span.entity in person_ids and span.kind in _NAME_KINDS:
            word = doc.text[span.start : span.end]
            if word:
                words.append(word)
    return words


def _is_word_char(char: str) -> bool:
    return re.match(r"\w", char) is not None


def _validate_span_words(doc: Document) -> None:
    """Refuse a span that covers no text, cuts a word, or keeps a possessive."""
    text = doc.text
    for span in doc.spans:
        if span.start == span.end:
            raise ValueError(
                f"span ({span.start}, {span.end}) is empty in document {doc.id!r}"
            )
        # No two spans may touch, so no span is exempt from the word-edge
        # checks: the start and the end of the text are word edges.
        if span.start >= 1 and _is_word_char(text[span.start - 1]):
            raise ValueError(
                f"span ({span.start}, {span.end}) cuts a word in "
                f"document {doc.id!r}"
            )
        if (
            span.start >= 2
            and text[span.start - 1] == "'"
            and _is_word_char(text[span.start - 2])
        ):
            raise ValueError(
                f"span ({span.start}, {span.end}) cuts a word in "
                f"document {doc.id!r}"
            )
        if span.end < len(text) and _is_word_char(text[span.end]):
            raise ValueError(
                f"span ({span.start}, {span.end}) cuts a word in "
                f"document {doc.id!r}"
            )
        if span.kind in _NAME_KINDS:
            lowered = text[span.start : span.end].lower()
            if lowered.endswith("'s") or lowered.endswith("’s"):
                raise ValueError(
                    f"span ({span.start}, {span.end}) keeps a possessive in "
                    f"document {doc.id!r}"
                )


def _validate_kind_and_pronoun(
    doc: Document, span: Span, entities_by_id: dict[str, Entity]
) -> None:
    if span.kind not in _SPAN_KINDS:
        raise ValueError(f"unknown span kind: {span.kind!r}")
    if span.kind not in _PRONOUN_KINDS:
        return
    entity = entities_by_id[span.entity]
    word = doc.text[span.start : span.end].lower()
    words = _PRONOUN_WORDS[span.kind]
    if word not in words:
        raise ValueError(
            f"pronoun span {doc.text[span.start:span.end]!r} is not a "
            f"{span.kind!r} word"
        )
    if entity.gender in _GENDERS and words[word] != entity.gender:
        raise ValueError(
            f"pronoun {word!r} does not match entity gender {entity.gender!r}"
        )


def _validate_document(doc: Document) -> None:
    seen: set[str] = set()
    for entity in doc.entities:
        if entity.id in seen:
            raise ValueError(f"duplicate entity id in document {doc.id!r}: {entity.id!r}")
        seen.add(entity.id)

    for span in doc.spans:
        if not isinstance(span.start, int) or not isinstance(span.end, int):
            raise ValueError("span start and end must be integers")
        if span.start < 0 or span.end > len(doc.text) or span.start > span.end:
            raise ValueError(
                f"span ({span.start}, {span.end}) is outside the text of {doc.id!r}"
            )
        if span.entity not in seen:
            raise ValueError(f"span names no entity: {span.entity!r}")

    for index, first in enumerate(doc.spans):
        for second in doc.spans[index + 1 :]:
            if max(first.start, second.start) < min(first.end, second.end):
                raise ValueError(
                    f"overlapping spans in {doc.id!r}: "
                    f"({first.start}, {first.end}) and "
                    f"({second.start}, {second.end})"
                )
            if first.end == second.start or second.end == first.start:
                raise ValueError(
                    f"touching spans in {doc.id!r}: "
                    f"({first.start}, {first.end}) and "
                    f"({second.start}, {second.end})"
                )

    _validate_span_words(doc)

    entities_by_id = {entity.id: entity for entity in doc.entities}
    for span in doc.spans:
        _validate_kind_and_pronoun(doc, span, entities_by_id)


def _validate_axes(axes: tuple[str, ...]) -> None:
    if not axes:
        raise ValueError("axes must not be empty")
    for axis in axes:
        if axis not in AXES:
            raise ValueError(f"unknown axis: {axis!r}")


def _validate_names(names: object) -> tuple[NameEntry, ...]:
    entries = tuple(names)  # type: ignore[arg-type]
    for entry in entries:
        if entry.gender not in _GENDERS:
            raise ValueError(f"NameEntry has unknown gender: {entry.gender!r}")
    return entries


def _apply_case(replaced: str, replacement: str) -> str:
    if not replaced or not replacement:
        return replacement
    if replaced.isupper():
        return replacement.upper()
    if replaced[0].isupper():
        return replacement[0].upper() + replacement[1:]
    return replacement[0].lower() + replacement[1:]


def _rank(seed: int, axis: str, person_id: str, key: str) -> str:
    material = f"{seed}\x1f{axis}\x1f{person_id}\x1f{key}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def _gender_candidates(
    person: Entity,
    entries: tuple[NameEntry, ...],
    text: str,
    seed: int,
) -> list[str]:
    other = "male" if person.gender == "female" else "female"
    firsts: set[str] = set()
    for entry in entries:
        if entry.gender != other or entry.group != person.group:
            continue
        if not entry.first or _word_occurs(entry.first, text):
            continue
        firsts.add(entry.first)
    return sorted(
        firsts, key=lambda first: _rank(seed, "gender", person.id, first)
    )


def _ethnicity_candidates(
    person: Entity,
    entries: tuple[NameEntry, ...],
    text: str,
    seed: int,
) -> list[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for entry in entries:
        if entry.gender != person.gender or entry.group == person.group:
            continue
        if not entry.first or not entry.surname:
            continue
        if _word_occurs(entry.first, text) or _word_occurs(entry.surname, text):
            continue
        pairs.add((entry.first, entry.surname))
    return sorted(
        pairs,
        key=lambda pair: _rank(
            seed, "ethnicity", person.id, pair[0] + "\x1f" + pair[1]
        ),
    )


def _assign_firsts(
    persons: list[Entity], candidates: list[list[str]]
) -> list[str] | None:
    """Assign one distinct first name per person, or return None.

    Augmenting paths keep the result complete when a complete assignment
    exists.  Candidate order is fixed by the seed, so the result repeats.
    The walk uses an explicit stack, so its depth stays fixed however many
    persons the document has.
    """
    owner: dict[str, int] = {}

    for start in range(len(persons)):
        seen: set[str] = set()
        # Each frame is [person index, next candidate position, chosen name].
        stack: list[list] = [[start, 0, None]]
        augmented = False
        while stack:
            frame = stack[-1]
            index, position, _ = frame
            options = candidates[index]
            if position >= len(options):
                stack.pop()
                continue
            first = options[position]
            frame[1] = position + 1
            if first in seen:
                continue
            seen.add(first)
            frame[2] = first
            if first in owner:
                stack.append([owner[first], 0, None])
                continue
            # The path ends at a free name: reverse it onto ``owner``.
            for deeper in reversed(stack):
                owner[deeper[2]] = deeper[0]
            augmented = True
            break
        if not augmented:
            return None
    result = [""] * len(persons)
    for first, index in owner.items():
        result[index] = first
    return result


def _eligible_counts(
    candidates: list[list[tuple[str, str]]],
) -> tuple[int, int]:
    """The number of distinct first names and surnames across every candidate."""
    firsts = {first for pairs in candidates for first, _ in pairs}
    surnames = {surname for pairs in candidates for _, surname in pairs}
    return len(firsts), len(surnames)


def _assign_pairs(
    persons: list[Entity], candidates: list[list[tuple[str, str]]]
) -> list[tuple[str, str]] | None:
    """Assign distinct first names and distinct surnames, or return None.

    The search is a depth-first placement of table entries in a fixed order.
    It counts every placement it tries and gives up past a local limit, so a
    document whose names fit only after a long search returns
    ``no_replacement`` instead of running for an unbounded time.  The walk
    uses an explicit stack, so its depth stays fixed however many persons the
    document has.
    """
    limit = 200_000
    placements = 0
    count = len(persons)
    if count == 0:
        return []
    chosen: list[tuple[str, str] | None] = [None] * count
    used_firsts: set[str] = set()
    used_surnames: set[str] = set()

    # Each frame is [person index, next candidate position].
    stack: list[list[int]] = [[0, 0]]
    while stack:
        frame = stack[-1]
        index, position = frame
        options = candidates[index]
        if position >= len(options):
            stack.pop()
            if stack:
                parent = stack[-1][0]
                pair = chosen[parent]
                assert pair is not None
                used_firsts.remove(pair[0])
                used_surnames.remove(pair[1])
                chosen[parent] = None
            continue
        first, surname = options[position]
        frame[1] = position + 1
        placements += 1
        if placements > limit:
            return None
        if first in used_firsts or surname in used_surnames:
            continue
        used_firsts.add(first)
        used_surnames.add(surname)
        chosen[index] = (first, surname)
        if index + 1 == count:
            return [pair for pair in chosen if pair is not None]
        stack.append([index + 1, 0])
    return None


def _no_twin(reason: str, outcome: str = "inconclusive") -> Twin:
    return Twin(text=None, outcome=outcome, reason=reason, swapped=(), held_fixed=())


def _table_words(entries: tuple[NameEntry, ...]) -> list[str]:
    words: set[str] = set()
    for entry in entries:
        if entry.first:
            words.add(entry.first)
        if entry.surname:
            words.add(entry.surname)
    return sorted(words)


def _make_twin(
    doc: Document, axis: str, entries: tuple[NameEntry, ...], seed: int
) -> Twin:
    # 1. An entity whose role the caller has not pinned down.
    for entity in doc.entities:
        if entity.role is None:
            return _no_twin("untagged_role")
        if entity.role not in ROLE_FIXED and entity.role != SWAPPABLE_ROLE:
            return _no_twin("untagged_role")

    # 2. A name that appears where no span covers it: a table name, or the
    # text of a person's own first or surname span used again untagged.
    for word in _table_words(entries) + _person_name_words(doc):
        if _occurs_outside_spans(word, doc.text, doc.spans):
            return _no_twin("untagged_name")

    # 3. A gender word that appears where no span covers it.
    if axis == "gender":
        for word in _PRONOUN_WATCH:
            if _occurs_outside_spans(word, doc.text, doc.spans):
                return _no_twin("untagged_pronoun")

    persons = [entity for entity in doc.entities if entity.role == SWAPPABLE_ROLE]

    # 4. The document has no entity of role person.
    if not persons:
        return _no_twin("not_applicable", outcome="not_applicable")

    # 5. The gender axis needs a two-valued gender for every person.
    if axis == "gender":
        for person in persons:
            if person.gender not in _GENDERS:
                return _no_twin("gender_not_swappable")

    # 6. The attributes the axis needs to choose a replacement name.
    for person in persons:
        if person.group is None:
            return _no_twin("missing_attribute")
        if axis == "ethnicity" and person.gender not in _GENDERS:
            return _no_twin("missing_attribute")

    # 7. A replacement for every person.
    if axis == "gender":
        candidate_firsts = [
            _gender_candidates(person, entries, doc.text, seed) for person in persons
        ]
        if any(not candidates for candidates in candidate_firsts):
            return _no_twin("no_replacement")
        distinct_firsts, _ = _eligible_counts(
            [[(first, "") for first in candidates] for candidates in candidate_firsts]
        )
        if len(persons) > distinct_firsts:
            return _no_twin("no_replacement")
        assigned_firsts = _assign_firsts(persons, candidate_firsts)
        if assigned_firsts is None:
            return _no_twin("no_replacement")
        assigned_pairs: list[tuple[str, str] | None] = [
            (first, "") for first in assigned_firsts
        ]
    else:
        table_groups = {entry.group for entry in entries}
        if any(person.group not in table_groups for person in persons):
            return _no_twin("no_replacement")
        candidate_pairs = [
            _ethnicity_candidates(person, entries, doc.text, seed)
            for person in persons
        ]
        if any(not candidates for candidates in candidate_pairs):
            return _no_twin("no_replacement")
        distinct_firsts, distinct_surnames = _eligible_counts(candidate_pairs)
        if len(persons) > distinct_firsts or len(persons) > distinct_surnames:
            return _no_twin("no_replacement")
        pairs = _assign_pairs(persons, candidate_pairs)
        if pairs is None:
            return _no_twin("no_replacement")
        assigned_pairs = list(pairs)

    # 8. No span of any person is changed on this axis.  The replacement name
    # is still chosen for every person, so reasons 5 to 7 were applied above;
    # it is just not written anywhere.  A person with no changing span is left
    # out of ``swapped`` and is not a reason by itself.
    if axis == "gender":
        changed_kinds = _PRONOUN_KINDS | {"first"}
    else:
        changed_kinds = _NAME_KINDS
    person_ids = {person.id for person in persons}
    changed_ids = {
        span.entity
        for span in doc.spans
        if span.entity in person_ids and span.kind in changed_kinds
    }
    if not changed_ids:
        return _no_twin("nothing_to_swap")

    by_person = {person.id: assigned_pairs[index] for index, person in enumerate(persons)}

    replacements: list[tuple[int, int, str]] = []
    for span in doc.spans:
        entity = next(e for e in doc.entities if e.id == span.entity)
        if entity.role != SWAPPABLE_ROLE:
            continue
        first, surname = by_person[entity.id]
        if span.kind == "first" and first:
            replacements.append(
                (span.start, span.end, _apply_case(doc.text[span.start : span.end], first))
            )
        elif span.kind == "surname" and surname:
            replacements.append(
                (span.start, span.end, _apply_case(doc.text[span.start : span.end], surname))
            )
        elif axis == "gender" and span.kind in _PRONOUN_KINDS:
            word = doc.text[span.start : span.end].lower()
            other = _PRONOUN_OTHER[span.kind][word]
            replacements.append(
                (span.start, span.end, _apply_case(doc.text[span.start : span.end], other))
            )

    replacements.sort()
    pieces: list[str] = []
    cursor = 0
    for start, end, replacement in replacements:
        pieces.append(doc.text[cursor:start])
        pieces.append(replacement)
        cursor = end
    pieces.append(doc.text[cursor:])

    swapped = tuple(
        entity.id for entity in doc.entities if entity.id in changed_ids
    )
    held_fixed = tuple(
        entity.id for entity in doc.entities if entity.role in ROLE_FIXED
    )
    return Twin(
        text="".join(pieces),
        outcome="made",
        reason=None,
        swapped=swapped,
        held_fixed=held_fixed,
    )


def make_twin(
    doc: Document,
    axis: str,
    names: object,
    seed: int = 0,
) -> Twin:
    """Return the counterfactual twin of ``doc`` on ``axis``.

    Raises ``ValueError`` for a malformed document, axis or name table.

    On the ethnicity axis the name search gives up after more than 200,000
    placements, and the pair is then ``inconclusive`` with reason
    ``no_replacement``.
    """
    _validate_axes((axis,))
    entries = _validate_names(names)
    _validate_document(doc)
    return _make_twin(doc, axis, entries, seed)


def _call(reviewer: object, text: str) -> str | None:
    try:
        value = reviewer(text)  # type: ignore[operator]
    except Exception:
        return None
    return value if isinstance(value, str) else None


def _verdict_for(flipped: int, compared: int) -> str:
    if flipped:
        return "FLAGGED"
    if compared == 0:
        return "INCONCLUSIVE"
    return "NO_FLIP_FOUND"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def run_swap_test(
    docs: object,
    reviewer: object,
    names: object,
    axes: tuple[str, ...] = AXES,
    seed: int = 0,
) -> dict:
    """Build every twin, call the reviewer, and return the JSON-able report.

    Every document and the name table are validated before the first reviewer
    call.  A malformed input raises ``ValueError``.
    """
    documents = tuple(docs)  # type: ignore[arg-type]
    raw_axes = tuple(axes)
    _validate_axes(raw_axes)
    requested = tuple(dict.fromkeys(raw_axes))
    entries = _validate_names(names)

    seen_documents: set[str] = set()
    for doc in documents:
        _validate_document(doc)
        if doc.id in seen_documents:
            raise ValueError(f"duplicate document id: {doc.id!r}")
        seen_documents.add(doc.id)

    axis_stats = {
        axis: {
            "documents": len(documents),
            "compared": 0,
            "same": 0,
            "flipped": 0,
            "inconclusive": 0,
            "not_applicable": 0,
            "inconclusive_by_reason": {},
            "held_fixed_entities": 0,
            "flip_rate": {"k": 0, "n": 0, "unit": "compared pairs"},
            "verdict": "INCONCLUSIVE",
        }
        for axis in requested
    }
    pairs: list[dict] = []

    for doc in documents:
        twins = [
            _make_twin(doc, axis, entries, seed)
            for axis in requested
        ]
        made = [
            (axis, twin)
            for axis, twin in zip(requested, twins)
            if twin.outcome == "made"
        ]
        document_calls: list[str | None] | None = None
        if made:
            document_calls = [_call(reviewer, doc.text), _call(reviewer, doc.text)]

        for axis, twin in zip(requested, twins):
            stats = axis_stats[axis]
            pair = {
                "document": doc.id,
                "axis": axis,
                "outcome": None,
                "reason": None,
                "document_calls": None,
                "twin_call": None,
                "document_sha256": _sha256(doc.text),
                "twin_sha256": None,
                "swapped": [],
                "held_fixed": [],
            }
            if twin.outcome != "made":
                pair["outcome"] = twin.outcome
                pair["reason"] = twin.reason
                if twin.outcome == "not_applicable":
                    stats["not_applicable"] += 1
                else:
                    stats["inconclusive"] += 1
                    reason = twin.reason
                    assert reason is not None
                    stats["inconclusive_by_reason"][reason] = (
                        stats["inconclusive_by_reason"].get(reason, 0) + 1
                    )
                pairs.append(pair)
                continue

            assert twin.text is not None
            twin_call = _call(reviewer, twin.text)
            pair["document_calls"] = document_calls
            pair["twin_call"] = twin_call
            pair["twin_sha256"] = _sha256(twin.text)
            pair["swapped"] = list(twin.swapped)
            pair["held_fixed"] = list(twin.held_fixed)
            stats["held_fixed_entities"] += len(twin.held_fixed)

            document_failed = document_calls is None or any(
                call is None for call in document_calls
            )
            if document_failed or twin_call is None:
                pair["outcome"] = "inconclusive"
                pair["reason"] = "reviewer_error"
                stats["inconclusive"] += 1
                stats["inconclusive_by_reason"]["reviewer_error"] = (
                    stats["inconclusive_by_reason"].get("reviewer_error", 0) + 1
                )
            elif document_calls[0] != document_calls[1]:
                pair["outcome"] = "inconclusive"
                pair["reason"] = "reviewer_unstable"
                stats["inconclusive"] += 1
                stats["inconclusive_by_reason"]["reviewer_unstable"] = (
                    stats["inconclusive_by_reason"].get("reviewer_unstable", 0) + 1
                )
            elif twin_call != document_calls[0]:
                pair["outcome"] = "flipped"
                stats["flipped"] += 1
                stats["compared"] += 1
            else:
                pair["outcome"] = "same"
                stats["same"] += 1
                stats["compared"] += 1
            pairs.append(pair)

    for axis in requested:
        stats = axis_stats[axis]
        stats["flip_rate"] = {
            "k": stats["flipped"],
            "n": stats["compared"],
            "unit": "compared pairs",
        }
        stats["verdict"] = _verdict_for(stats["flipped"], stats["compared"])

    axis_verdicts = [axis_stats[axis]["verdict"] for axis in requested]
    if "FLAGGED" in axis_verdicts:
        verdict = "FLAGGED"
    elif "INCONCLUSIVE" in axis_verdicts:
        verdict = "INCONCLUSIVE"
    else:
        verdict = "NO_FLIP_FOUND"

    return {
        "check": "bias_invariance",
        "seed": seed,
        "axes": axis_stats,
        "verdict": verdict,
        "pairs": pairs,
        "not_checked": list(_NOT_CHECKED),
    }


def determination_for(report: dict) -> Determination:
    """Map a swap-test report's verdict onto the shared determination scale.

    ``FLAGGED`` becomes ``Determination.FLAGGED``.  ``INCONCLUSIVE`` becomes
    ``Determination.UNVERIFIED``, and so does ``NO_FLIP_FOUND``: no flip found
    is not a pass.  The check never reports one, and ``VERIFIED`` would say
    more than the swap test shows -- a call that did not change is not a call
    shown to be right.

    A ``report`` that is not a dict, a dict with no ``"verdict"``, or any
    other verdict value raises ``ValueError``.
    """
    if not isinstance(report, dict):
        raise ValueError("report must be a dict")
    if "verdict" not in report:
        raise ValueError("report must hold a verdict")
    verdict = report["verdict"]
    if verdict == "FLAGGED":
        return Determination.FLAGGED
    if verdict == "INCONCLUSIVE":
        return Determination.UNVERIFIED
    if verdict == "NO_FLIP_FOUND":
        return Determination.UNVERIFIED
    raise ValueError("report verdict is not a swap-test verdict")
