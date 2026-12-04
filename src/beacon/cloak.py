"""Cloak: substitute a brief's private particulars before any text leaves the machine.

WHY THIS EXISTS
    Three of Beacon's checks make no model call. The two that do — holding
    misrepresentation and adverse authority — send the BRIEF's own sentences to a
    cloud REASONING model: the proposition, the citing sentence, the quotation.
    The opinion text beside them is public record; the brief is the client's.

    A generic PII cloak (names → realistic fakes, restored on the way back) is
    the wrong instrument for a legal document, because the names that matter
    most to a citation check are PUBLIC: *Destfino v. Reiswig* renamed to
    *Garcia v. Lund* breaks every check that reads it. So this cloak is
    DOCUMENT-AWARE: every party named in a cited authority or a caption is
    ALLOWLISTED and passes through byte-identical; everything else that is
    name-shaped, plus the structured classes (email, phone, SSN, account
    numbers), is replaced by a consistent synthetic value — the same real value
    maps to the same fake everywhere in the run, so the model's reasoning about
    "Mr. Vance" still lines up when Vance comes back.

WHAT IT PROMISES, AND HOW EACH PROMISE IS CHECKED
    1. Nothing on the substitution map leaves.   `assert_clean(outgoing)` runs on
       the exact bytes handed to the inner verifier and raises `CloakLeak`.
    2. Nothing synthetic survives on the way back. `assert_restored(incoming)`
       runs on the restored answer and reasoning and raises `CloakLeak`.
    3. Fail closed. A leak in either direction is an exception, never a warning
       and never a finding with a placeholder in it.

WHAT IT DOES NOT PROMISE (disclosed, not hidden)
    * Detection is DETERMINISTIC — no NER model is installed in this
      environment. A name that is not name-shaped (all lower case, a single
      unusual token) is not detected. `CloakReport` carries the counts so a run
      can say how much was cloaked; it cannot say how much was missed.
    * A party who shares a surname with a cited case is NOT cloaked: the
      allowlist wins, because renaming a reported case is the worse error.
    * Dollar amounts and dates pass through. Both are facts a holding check may
      legitimately need; generalising them is a design decision not taken here.
    * The cloak changes the text the model reads. Whether that changes the
      model's ANSWER is an empirical question — `evals/cloak_measure.py` runs
      the same claims cloaked and uncloaked and reports the delta. Do not wire
      this in front of a check without that number beside it.

WIRING
    `CloakedVerifier` wraps any `Verifier`. It cloaks the `claim` argument, leaves
    `question` alone (Beacon's own fixed prompt), and by default leaves
    `source_material` alone (public opinion text). It is registered nowhere and
    the gate does not construct it; `tests/test_cloak.py` pins that.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Iterable

from beacon.verifier.base import Adjudication, Verifier, VerifierIdentity


class CloakLeak(RuntimeError):
    """A real value was about to leave, or a synthetic one came back unrestored.

    The message names the KIND and the length of the offending value, never the
    value, so the exception itself cannot become the disclosure.
    """


class Kind(StrEnum):
    PERSON = "person"
    ORG = "org"
    EMAIL = "email"
    PHONE = "phone"
    SSN = "ssn"
    ACCOUNT = "account"


# --------------------------------------------------------------------- vocab

_FIRST = (
    "Julio Marisol Anders Priya Tomas Ingrid Kwame Beatriz Nikolai Farah Desmond "
    "Aurelio Hana Rasmus Leticia Bartholomew Yusra Callum Odalys Ephraim Sunniva "
    "Thaddeus Ximena Lorcan Amara Everett Rosalind Idris Petra Casimir Noor Wendell "
    "Lucinda Fitzgerald Marguerite Osvaldo Delphine Alistair Ines Cormac"
).split()
_LAST = (
    "Schmidt Okafor Lindqvist Abernathy Castellanos Vandermeer Brightwater Okonkwo "
    "Halvorsen Petrakis Wainwright Delacroix Ferreira Thackeray Villanueva Ostrowski "
    "Brannigan Kowalczyk Montgomery Nakashima Pellegrino Whitcombe Espinoza Radcliffe "
    "Szymanski Beaumont Gallagher Hidalgo Stroud Tremblay Ashworth Quintero Fairbanks "
    "Marchetti Lindgren Oyelaran Bergstrom Coventry Draper Ellsworth"
).split()
_ORG_STEM = (
    "Meridian Halcyon Northwind Larkspur Copperfield Tidewater Ironbridge Silverpine "
    "Bluestem Redfern Greystone Kestrel Wildermere Stonehaven Brookline Ashgrove"
).split()

# Capitalised words that are name-shaped and are NOT private in a brief.
_LEGAL_VOCAB = set(
    """
    United States America Supreme Court Appeals Appeal District Circuit Cir Federal
    State States County City Township Commonwealth Plaintiff Plaintiffs Defendant
    Defendants Appellant Appellants Appellee Appellees Petitioner Petitioners
    Respondent Respondents Movant Debtor Creditor Trustee Relator Intervenor
    Judge Justice Chief Honorable Magistrate Clerk Counsel Attorney General
    Congress Legislature Senate House Governor President Secretary Department
    Agency Board Commission Bureau Office Administration Authority Service
    Act Rule Rules Section Title Chapter Article Amendment Constitution Code
    Statute Regulation Order Opinion Judgment Decree Motion Brief Complaint
    Answer Reply Memorandum Exhibit Appendix Record Transcript Docket Case No
    First Second Third Fourth Fifth Sixth Seventh Eighth Ninth Tenth Eleventh
    Twelfth Thirteenth Fourteenth Fifteenth
    January February March April May June July August September October
    November December Monday Tuesday Wednesday Thursday Friday Saturday Sunday
    See Cf Accord Contra But Compare Id Ibid Supra Infra Et Al In Re Ex Parte
    The This That These Those Here There However Moreover Further Furthermore
    Accordingly Therefore Thus Indeed Finally Because Although Even If When
    Where While Under Because Rather Instead Nor Yet So As At By For From Of On
    To With Within Without Whether Which Who Whom Whose What Why How
    North South East West Northern Southern Eastern Western Central Middle
    Company Corporation Incorporated Limited Partnership Association Trust Bank
    Insurance Hospital University College School Church Union Fund Group
    Alabama Alaska Arizona Arkansas California Colorado Connecticut Delaware
    Florida Georgia Hawaii Idaho Illinois Indiana Iowa Kansas Kentucky Louisiana
    Maine Maryland Massachusetts Michigan Minnesota Mississippi Missouri Montana
    Nebraska Nevada Hampshire Jersey Mexico York Carolina Dakota Ohio Oklahoma
    Oregon Pennsylvania Rhode Island Tennessee Texas Utah Vermont Virginia
    Washington Wisconsin Wyoming Columbia Puerto Rico Guam
    Angeles Francisco Diego Chicago Houston Boston Philadelphia Atlanta Miami
    Denver Seattle Dallas Detroit Phoenix Baltimore Richmond Cleveland Pittsburgh
    Internal Revenue Social Security Medicare Medicaid Veterans Affairs Labor
    Treasury Justice Defense Homeland Education Energy Interior Commerce
    Fed Supp Ct App App'x App’x Div Dist Ed So Cal Ill Mass Tex Wash Pa Ga Fla Mich Minn
    Ala Ariz Ark Colo Conn Del Haw Ind Kan Ky La Md Me Miss Mo Mont Neb Nev Okla Or
    Tenn Va Vt Wis Wyo Cir Cirs Bankr Ch Comm Ct Cl Ann Stat Rev Reg Jan Feb Mar Apr
    Civ Crim Evid Proc Admin Juv Fam Prob Sup Super Mun Cnty Twp Bd Ins Sec Serv Sys Mgmt
    Jun Jul Aug Sept Sep Oct Nov Dec Id Ibid Passim Ry Rr Bros Assocs Mfg Indus Int
    Mr Mrs Ms Dr Hon Esq Jr Sr II III IV
    Government Court Courts Board Committee Council Division Petition Report Policy
    Program Project Agreement Contract Plan Notice Letter Interest Compelling Trial Tr
    Op Hr'g Dkt Doc ECF Ex Br Reply Resp Pet Mot Opp Decl Aff Dep Summary Argument
    Analysis Standard Test Factor Part Point Issue Question Claim Claims Count Counts
    Cause Action Party Parties Person People Public Private Individual Statement Facts
    Background Introduction Conclusion Discussion Procedural History Legal Jurisdiction
    Venue Standing Relief Remedy Damages Liability Negligence Fraud Breach Duty Right
    Rights Due Process Equal Protection Free Speech Establishment Clause Commerce
    Contracts Property Tort Torts Criminal Civil Procedure Evidence Appellate Review
    Abuse Discretion Novo Plain Error Harmless Reasonable Doubt Probable Cause Search
    Seizure Warrant Arrest Counsel Effective Assistance Sentencing Guidelines Plea
    Verdict Jury Bench Hearing Oral Reargument Rehearing Banc Certiorari Mandamus
    Habeas Corpus Injunction Restraining Declaratory Preliminary Permanent Final
    """.split()
)

_ORG_SUFFIX = r"(?:Inc|Incorporated|LLC|L\.L\.C|LLP|L\.L\.P|Ltd|Corp|Corporation|Co|Company|PLC|Trust|Bank|Holdings|Partners|Group)\.?"
_TOKEN = r"(?:[A-Z][a-z]+(?:['’](?:[A-Z]?[a-z]+))?(?:-[A-Z][a-z]+)?|[A-Z]\.|Mc[A-Z][a-z]+|O'[A-Z][a-z]+)"
_NAME_RUN = re.compile(rf"\b{_TOKEN}(?: {_TOKEN}){{1,4}}(?:,? {_ORG_SUFFIX})?")
# A caption token may be an abbreviation ("Ry.", "Co.", "N.") or an ampersand; the
# plain name token above deliberately is not, so captions get their own shape.
_CAP_TOKEN = r"(?:[A-Z][A-Za-z'’.-]*\.?|&|of|the|and|de|la|du|von|van)"
_CAPTION = re.compile(rf"((?:{_CAP_TOKEN} ){{1,8}})v\. ((?:{_CAP_TOKEN})(?: {_CAP_TOKEN}){{0,7}})")
# A capitalised run ENDING in one of these is a statute, rule or doctrine, never a person.
_TITLE_TAIL = set(
    "Act Code Rule Rules Amendment Clause Clauses Statute Regulation Regulations Section "
    "Title Chapter Article Constitution Order Doctrine Test Standard Policy Program "
    "Agreement Contract Plan Fund Provision Provisions Guidelines Manual Report".split()
)
_ROLE_BEFORE = re.compile(
    r"(?:plaintiff|defendant|appellant|appellee|petitioner|respondent|debtor|claimant|"
    r"movant|relator|intervenor|witness|officer|deputy|detective|agent|employee|client|"
    r"decedent|victim|minor|guardian|trustee|executor|administrator|inmate|patient|"
    r"tenant|landlord|buyer|seller|borrower|lender|insured|driver|passenger)s?,?\s+$",
    re.IGNORECASE,
)
_HONORIFIC_BEFORE = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Hon|Judge|Justice|Chief|Professor|Officer|Agent|Detective|Sergeant|Captain)\.?\s+$")
_HONORIFIC = re.compile(r"^(?:Mr|Mrs|Ms|Dr|Hon|Judge|Justice|Chief|Professor|Officer|Agent|Detective|Sergeant|Captain)\.? ")

_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)")
_SSN = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
# Digit runs long enough to be an account, card or policy number; citations and
# years are shorter, and reporter pages never reach eight digits.
_ACCOUNT = re.compile(r"(?<![\d-])(?<!WL )(?<!LEXIS )(?<!Lexis )\d{8,19}(?![\d-])")


def _citation_spans(text: str) -> list[tuple[int, int]]:
    try:
        from eyecite import get_citations
    except ImportError:  # pragma: no cover
        return []
    spans = []
    for c in get_citations(text):
        try:
            a, b = c.full_span()
        except Exception:  # noqa: BLE001 — eyecite's full_span is best effort
            a, b = c.span()
        # the court/date parenthetical follows the core span
        spans.append((a, min(len(text), b + 60)))
    return spans


def _tokens(s: str) -> list[str]:
    return re.findall(r"[A-Za-z][A-Za-z'’-]*", s)


def _h(salt: str, real: str, n: int) -> int:
    return int.from_bytes(hashlib.sha256(f"{salt}\0{real}".encode()).digest()[:4], "big") % n


# ---------------------------------------------------------------------- core


@dataclass
class CloakReport:
    """Counts only. Never values."""

    allowlisted_tokens: int = 0
    substitutions: dict[str, int] = field(default_factory=dict)
    calls: int = 0
    outgoing_chars_cloaked: int = 0

    def as_dict(self) -> dict:
        return {
            "allowlisted_tokens": self.allowlisted_tokens,
            "substitutions": dict(self.substitutions),
            "calls": self.calls,
            "outgoing_chars_cloaked": self.outgoing_chars_cloaked,
        }


class Cloak:
    """A per-document substitution map with fail-closed assertions.

    Build it with :func:`build_cloak`; construct directly only in tests.
    """

    def __init__(self, mapping: dict[str, tuple[str, Kind]], allowlisted: int = 0) -> None:
        # Longest first, so "John Q. Public" is replaced before "Public".
        self._items = sorted(mapping.items(), key=lambda kv: -len(kv[0]))
        self._fake_to_real = {fake: real for real, (fake, _k) in mapping.items()}
        self._real_patterns = [(re.compile(rf"(?<!\w){re.escape(r)}(?!\w)"), f, k) for r, (f, k) in self._items]
        self._fake_patterns = sorted(
            ((re.compile(rf"(?<!\w){re.escape(f)}(?!\w)", re.IGNORECASE), r) for f, r in self._fake_to_real.items()),
            key=lambda pr: -len(pr[1]),
        )
        self.report = CloakReport(allowlisted_tokens=allowlisted)
        for _real, (_fake, kind) in self._items:
            self.report.substitutions[str(kind)] = self.report.substitutions.get(str(kind), 0) + 1

    # -- the two directions --------------------------------------------------

    def cloak(self, text: str) -> str:
        for pat, fake, _k in self._real_patterns:
            text = pat.sub(fake, text)
        return text

    def uncloak(self, text: str) -> str:
        for pat, real in self._fake_patterns:
            text = pat.sub(real, text)
        return text

    # -- the two assertions --------------------------------------------------

    def assert_clean(self, outgoing: str) -> None:
        """Every real value must be absent from the bytes that leave."""
        leaks = [(k, len(real)) for (real, (_f, k)), (pat, _f2, _k2) in zip(self._items, self._real_patterns) if pat.search(outgoing)]
        if leaks:
            raise CloakLeak(
                "REFUSED to send: "
                + ", ".join(f"{k} value ({n} chars) present in outgoing text" for k, n in leaks)
            )

    def assert_restored(self, incoming: str) -> None:
        """No synthetic value may survive restoration."""
        left = [1 for pat, _r in self._fake_patterns if pat.search(incoming)]
        if left:
            raise CloakLeak(
                f"REFUSED to return: {len(left)} synthetic value(s) survived restoration"
            )

    @property
    def size(self) -> int:
        return len(self._items)


def build_cloak(
    document_text: str,
    authorities: Iterable = (),
    *,
    salt: str | None = None,
    mode: str = "strict",
) -> Cloak:
    """Detect the document's private particulars and fix their substitutes.

    `authorities` are the document's cited authorities (anything with a
    `case_name` attribute, or plain strings); every token of every case name is
    allowlisted. Captions found in the text itself (`X v. Y`) are allowlisted
    too, whether or not extraction caught them.

    `mode` is "strict" (default; a name must be marked as one by an honorific, a
    party role or a corporate suffix) or "broad" (every capitalised run — the
    stress arm, see the comment at the detection loop).
    """
    if mode not in ("strict", "broad"):
        raise ValueError(f"mode must be 'strict' or 'broad', got {mode!r}")
    salt = salt if salt is not None else hashlib.sha256(document_text.encode()).hexdigest()[:16]

    allow: set[str] = set(_LEGAL_VOCAB)
    for a in authorities:
        name = getattr(a, "case_name", None) if not isinstance(a, str) else a
        if name:
            allow.update(_tokens(name))
    caption_spans: list[tuple[int, int]] = []
    for m in _CAPTION.finditer(document_text):
        allow.update(_tokens(m.group(1)))
        allow.update(_tokens(m.group(2)))
        caption_spans.append((m.start(), m.end()))
    # Everything inside a citation — case name, reporter, court and date parenthetical —
    # is public record and is protected as a SPAN, not token by token: "M.D. La." and
    # "F. App'x" are name-shaped to a regex and are nobody's name.
    caption_spans.extend(_citation_spans(document_text))
    allowlisted = len(allow) - len(_LEGAL_VOCAB)

    mapping: dict[str, tuple[str, Kind]] = {}
    used_fakes: set[str] = set()

    def fresh(make, real: str) -> str:
        for bump in range(64):
            fake = make(_h(salt, f"{real}#{bump}", 1 << 30))
            if fake not in used_fakes and fake not in document_text:
                used_fakes.add(fake)
                return fake
        raise RuntimeError("could not find a collision-free substitute")  # pragma: no cover

    # structured classes first — they are unambiguous
    for m in _EMAIL.finditer(document_text):
        real = m.group(0)
        if real not in mapping:
            mapping[real] = (fresh(lambda i: f"user{i % 9000 + 1000}@example.invalid", real), Kind.EMAIL)
    for m in _SSN.finditer(document_text):
        real = m.group(0)
        if real not in mapping:
            mapping[real] = (fresh(lambda i: f"900-{i % 90 + 10:02d}-{i % 9000 + 1000:04d}", real), Kind.SSN)
    for m in _PHONE.finditer(document_text):
        real = m.group(0)
        if real not in mapping:
            def _phone(i: int, real: str = real) -> str:
                digits = iter(f"1555010{i % 10000:04d}"[-10:])
                return re.sub(r"\d", lambda _m: next(digits), real)
            mapping[real] = (fresh(_phone, real), Kind.PHONE)
    for m in _ACCOUNT.finditer(document_text):
        real = m.group(0)
        if real not in mapping:
            n = len(real)
            mapping[real] = (fresh(lambda i, n=n: str(i).rjust(n, "7")[-n:], real), Kind.ACCOUNT)

    # name-shaped runs.
    #   STRICT — a run counts only when the document itself marks it as a person or a
    #            company: an honorific ("Mr. Vance"), a party role ("Plaintiff Vance",
    #            "witness Rutherford"), or a corporate suffix ("Halberd Logistics, Inc.").
    #   BROAD  — every run of two or more capitalised tokens not otherwise excluded.
    #            Measured on 390 filed briefs: roughly two thirds of what it catches is
    #            legal Title Case — "Clean Air Act", "Fed. R. Civ. P.", section headings —
    #            and nobody's name. It exists as a STRESS ARM for the measurement, not
    #            as a shipping mode.
    persons: list[str] = []
    for m in _NAME_RUN.finditer(document_text):
        run = m.group(0)
        if " v. " in run or _CAPTION.search(run):
            continue
        if any(a <= m.start() < b for a, b in caption_spans):
            continue
        if document_text[max(0, m.start() - 2): m.start()] == "**":
            continue  # a bold markdown heading, not a party
        run = re.sub(r"['’]s$", "", run)
        before = document_text[max(0, m.start() - 24): m.start()]
        # "Ms. Elena Rutherford": the period ends the run's token pattern, so the
        # honorific sits just BEFORE the run rather than inside it.
        marked = bool(_HONORIFIC.match(run)) or bool(_ROLE_BEFORE.search(before)) or bool(_HONORIFIC_BEFORE.search(before))
        core = _HONORIFIC.sub("", run)
        words = list(re.finditer(r"[A-Za-z][A-Za-z'’.-]*", core))
        # strip leading/trailing allowlisted tokens ("The Court held", "Judge Smith")
        while words and words[0].group(0).rstrip(".") in allow:
            if _ROLE_BEFORE.search(words[0].group(0) + " "):
                marked = True  # "Plaintiff Marcus Vance" — the role is inside the run
            words = words[1:]
        while words and words[-1].group(0).rstrip(".") in allow and not re.match(_ORG_SUFFIX + "$", words[-1].group(0)):
            if words[-1].group(0).rstrip(".") in _TITLE_TAIL:
                words = []  # "Clean Air Act", "Religion Clauses": a title, not a person
                break
            words = words[:-1]
        if len(words) < 2:
            continue
        if any(w.group(0).rstrip(".") in allow for w in words):
            # a run mixing an allowlisted party with a private token: leave it.
            continue
        if any(re.search(r"['’](?:l|n|t)$", w.group(0)) for w in words):
            continue  # Nat'l, Ass'n, Gov't, Dep't — abbreviations, not names
        real = core[words[0].start(): words[-1].end()]
        if real in mapping or real not in document_text:
            continue
        is_org = bool(re.search(_ORG_SUFFIX + r"$", real))
        if mode == "strict" and not (marked or is_org):
            continue
        if is_org:
            fake = fresh(lambda i: f"{_ORG_STEM[i % len(_ORG_STEM)]} {_LAST[(i >> 4) % len(_LAST)]} LLC", real)
            mapping[real] = (fake, Kind.ORG)
            # "Halberd Logistics, Inc." and a later bare "Halberd Logistics" are one
            # entity and must share one substitute, or the model reads two parties.
            stem = re.sub(r",?\s+" + _ORG_SUFFIX + r"$", "", real)
            if stem != real and stem not in mapping and len(_tokens(stem)) >= 2:
                mapping[stem] = (fake.rsplit(" ", 1)[0], Kind.ORG)
        else:
            mapping[real] = (fresh(lambda i: f"{_FIRST[i % len(_FIRST)]} {_LAST[(i >> 6) % len(_LAST)]}", real), Kind.PERSON)
            persons.append(real)

    # surnames that recur alone ("Vance later testified") inherit the person's fake surname
    for real in persons:
        toks = _tokens(real)
        surname = toks[-1]
        if len(surname) < 4 or surname in allow or surname in mapping:
            continue
        alone = len(re.findall(rf"(?<!\w){re.escape(surname)}(?!\w)", document_text)) - document_text.count(real)
        if alone > 0:
            fake_surname = mapping[real][0].split()[-1]
            mapping[surname] = (fake_surname, Kind.PERSON)

    return Cloak(mapping, allowlisted=allowlisted)


# ------------------------------------------------------------------- wrapper


class CloakedVerifier(Verifier):
    """Cloaks `claim` on the way to the inner verifier and restores the answer.

    `question` is never cloaked: it is Beacon's own fixed prompt.
    `source_material` is cloaked only when `cloak_source=True`; the default is
    off because the opinion text is public record and cloaking it can only
    damage the check.
    """

    def __init__(self, inner: Verifier, cloak: Cloak, *, cloak_source: bool = False) -> None:
        self._inner = inner
        self._cloak = cloak
        self._cloak_source = cloak_source

    def credential_missing(self) -> str | None:
        return self._inner.credential_missing()

    @property
    def identity(self) -> VerifierIdentity:
        return self._inner.identity

    @property
    def cloak_report(self) -> CloakReport:
        return self._cloak.report

    async def adjudicate(
        self,
        *,
        question: str,
        source_material: str,
        claim: str,
        max_tokens: int = 1024,
    ) -> Adjudication:
        c_claim = self._cloak.cloak(claim)
        c_source = self._cloak.cloak(source_material) if self._cloak_source else source_material
        # Assertion on the EXACT bytes that leave, not on the inputs.
        self._cloak.assert_clean(c_claim)
        if self._cloak_source:
            self._cloak.assert_clean(c_source)
        self._cloak.report.calls += 1
        self._cloak.report.outgoing_chars_cloaked += len(c_claim)

        adj = await self._inner.adjudicate(
            question=question, source_material=c_source, claim=c_claim, max_tokens=max_tokens
        )
        answer = self._cloak.uncloak(adj.answer)
        reasoning = self._cloak.uncloak(adj.reasoning)
        self._cloak.assert_restored(answer)
        self._cloak.assert_restored(reasoning)
        return Adjudication(answer=answer, reasoning=reasoning, confidence=adj.confidence)
