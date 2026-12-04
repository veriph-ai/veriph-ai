"""One entry point to eyecite, with the extraction order fixed by CONTENT.

🔴 THE DEFECT, found in the corpus on 2026-09-02 and traced here to eyecite's
own source:

    tokenizers.py  AhocorasickTokenizer.get_extractors() -> set[TokenExtractor]
    tokenizers.py  Tokenizer.extract_tokens():  for extractor in self.get_extractors(text)
    tokenizers.py  Tokenizer.tokenize():        sorted(..., key=lambda m: (m.start, -m.end))
    models.py      TokenExtractor.__hash__ = hash(repr(self))

`sorted` is STABLE and the key is (start, -end), so two extractors matching the
SAME SPAN tie — and their relative order is the set's iteration order, which is
`hash(repr(extractor))`, which is a STRING hash, which Python randomizes per
process. The loop then keeps whichever tied token came first (`merge`, else
`skip overlaps`). So the same brief, parsed twice, can yield different
citations, different names, and therefore different findings.

**Measured 2026-09-02** (`tests/test_extraction_is_deterministic.py` and a
separate harness): the extractor order differs across seeds and is
identical across processes at one seed; no memory address appears in any
extractor's repr, so `repr` is a stable key.

## Why sorting rather than pinning PYTHONHASHSEED

Pinning works — measured, two processes at seed 0 produce identical order — but
it is the weaker fix for a product whose claim is that a third party can
re-derive the result:

* the hash seed is fixed when the interpreter STARTS, so it cannot be set from
  inside the process; it needs a wrapper, and a wrapper is a thing a customer
  can omit;
* a record that reproduces only under an environment variable reproduces only
  for someone who was told the variable.

Sorting by `repr` removes the dependence entirely: the order is a property of
the extractor table, identical in every process, seeded or not.

⚠️ **What this does NOT decide.** It makes ONE ordering canonical; it does not
establish that ordering is the RIGHT one. Where two extractors match the same
span and do not merge, eyecite keeps the first, and which of them is the better
reading is an open question this module does not answer — it only stops the
answer changing between runs. Declared in `beacon.coverage`.
"""

from __future__ import annotations

import contextlib
import io
from functools import lru_cache
from typing import Any


@lru_cache(maxsize=1)
def deterministic_tokenizer():
    """An `AhocorasickTokenizer` whose extractor order is fixed by `repr`.

    Built once (the automaton build is the expensive part) and cached. Falls
    back to eyecite's own tokenizer if its internals move, so a version bump
    degrades to today's behavior rather than to an exception — the fallback is
    reported by `tokenizer_is_deterministic()` and asserted by a test.
    """
    try:
        from eyecite.tokenizers import AhocorasickTokenizer

        class _OrderedTokenizer(AhocorasickTokenizer):
            def get_extractors(self, text: str):  # type: ignore[override]
                return sorted(AhocorasickTokenizer.get_extractors(self, text), key=repr)

        return _OrderedTokenizer()
    except Exception:  # pragma: no cover - defensive; asserted against in tests
        from eyecite.tokenizers import default_tokenizer

        return default_tokenizer


def tokenizer_is_deterministic() -> bool:
    """Did the deterministic tokenizer actually get built? A test asserts this,
    so a silent fallback cannot be mistaken for a working control."""
    return type(deterministic_tokenizer()).__name__ == "_OrderedTokenizer"


def get_citations(text: str, **kwargs: Any) -> list:
    """`eyecite.get_citations` with the deterministic tokenizer.

    Every call site in Beacon goes through here — the extractor, and the store's
    two key canonicalisers, where a different reporter reading would send a
    lookup to a different cluster.
    """
    from eyecite import get_citations as _get_citations

    if "tokenizer" in kwargs:
        # Promised when this module was adopted: passing a tokenizer defeats the
        # whole point, and eyecite's own error for it is
        # "got multiple values for keyword argument 'tokenizer'", which tells a
        # caller nothing about why.
        raise TypeError(
            "deterministic_eyecite.get_citations supplies the tokenizer: passing "
            "one defeats the content-ordering that makes extraction reproducible. "
            "Call eyecite.get_citations directly if you truly want another."
        )
    with contextlib.redirect_stderr(io.StringIO()):
        return _get_citations(text, tokenizer=deterministic_tokenizer(), **kwargs)
