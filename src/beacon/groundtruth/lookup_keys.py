"""The one key grammar D's lookup accepts, shared by the server and the client.

an internal record an internal record §1, accepted by
a project session 2026-10-16 17:53 EDT (an internal record).

🔑 WHY THE BOUNDS COME FROM THE EXTRACTOR, NOT FROM THE STORE. A key the client
builds honestly is `canonical_key(normalize_citation(text))`, and
`normalize_citation` only ever returns a base from three patterns in
`beacon.extract`. So the client can send exactly the keys those patterns allow,
and the server must accept all of them: a refused honest key reads "source
unavailable" where the local path reads the store. A cap set from the store's
largest page would refuse exactly the keys the store does not hold, the worst of
which is a fabricated citation with an impossible page.

⚠️ WHAT THIS LETS THROUGH. The neutral-cite form carries an optional parenthetical
of 1 to 12 characters (`2015 il app (4th) 130072`), and the extractor does not
restrict what is inside it. So **up to 12 characters of brief text, from
`[a-z0-9 ]`, can reach the server inside a matched neutral citation.** Accepted
and disclosed by a project session's ruling; never describe the remote lookup as sending
"no brief text". A parenthetical with any other character is outside the grammar,
is never sent, and reads unreachable.

🛑 `tests/test_lookup_endpoint.py` pins the extractor's three pattern strings. A
change there fails that test until this grammar is reviewed against it.
"""

from __future__ import annotations

import re
from functools import lru_cache

from beacon.groundtruth.local_store import normalise_key

MAX_KEY_CHARS = 40


@lru_cache(maxsize=1)
def reporter_editions() -> frozenset[str]:
    """Every reporter edition `reporters_db` knows, in key form.

    `canonical_key` writes the reporter `canonical_reporter` returns, which is a
    `reporters_db` edition name.
    """
    from reporters_db import REPORTERS

    out = set()
    for entries in REPORTERS.values():
        for entry in entries:
            for edition in entry["editions"]:
                out.add(normalise_key(edition))
    return frozenset(out)


@lru_cache(maxsize=1)
def neutral_states() -> tuple[str, ...]:
    """The extractor's neutral-cite states, in key form, read from the extractor."""
    from beacon.extract import _NEUTRAL_STATES

    return tuple(normalise_key(s.replace("\\", "")) for s in _NEUTRAL_STATES.split("|"))


#: (a) volume reporter page, as `CITATION_RE` allows: 1-4 and 1-5 digits.
_REPORTER_KEY_RE = re.compile(r"^(\d{1,4}) ([a-z0-9' &(),-]+?) (\d{1,5})$")
#: (b) Westlaw, as `WL_CITATION_RE` allows: a year and 4-10 digits.
_WL_KEY_RE = re.compile(r"^\d{4} wl \d{4,10}$")
#: (d) New Mexico and Ohio, as `NEUTRAL_CITE_RE` allows: hyphenated when
#: `canonical_key` leaves them unparsed ("2007-nmca-1"), spaced when eyecite parses
#: them ("2015 ohio 123456", a 6-digit page that (a) would refuse).
_HYPHEN_KEY_RE = re.compile(r"^\d{4}([- ])(?:nmsc|nmca|ohio)\1\d{1,6}$")


@lru_cache(maxsize=1)
def _neutral_key_re() -> re.Pattern[str]:
    """(c) year, state, optional court words, optional parenthetical, 1-6 digits.

    Court words are `NEUTRAL_CITE_RE`'s, after `normalise_key`: "Ct. App." and
    "Ct.App." become "ct app" and "ctapp". Illinois alone may end in `-letter`, as
    `NEUTRAL_CITE_RE`'s Illinois branch allows.
    """
    states = "|".join(re.escape(s) for s in neutral_states())
    court = r"(?: (?:ct ?app|civ app|app|cr))?(?: ?\([a-z0-9 ]{1,12}\))?"
    return re.compile(
        rf"^\d{{4}} (?:(?:{states}){court} \d{{1,6}}|il{court} \d{{1,6}}-[a-z])$"
    )


def key_problem(key: object) -> str | None:
    """None when `key` is in the grammar, else why not. The reason names no content."""
    if not isinstance(key, str):
        return "not a string"
    if not key.isascii():
        return "not ASCII"
    if len(key) > MAX_KEY_CHARS:
        return f"longer than {MAX_KEY_CHARS} characters"
    if normalise_key(key) != key:
        return "not a canonical key"
    if _WL_KEY_RE.match(key) or _HYPHEN_KEY_RE.match(key) or _neutral_key_re().match(key):
        return None
    m = _REPORTER_KEY_RE.match(key)
    if not m:
        return "not of the shape volume reporter page"
    if m.group(2) not in reporter_editions():
        return "unknown reporter"
    return None


def is_lookup_key(key: object) -> bool:
    return key_problem(key) is None


__all__ = ["MAX_KEY_CHARS", "is_lookup_key", "key_problem", "neutral_states", "reporter_editions"]
