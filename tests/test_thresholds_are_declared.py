"""Every module-level numeric constant in `src/beacon` is DECLARED here, with what set it:
a commit id, a date or a named basis. The ids name commits in the development repository;
this release may not carry that history.

The coverage.py pattern applied to thresholds. A CoverageClaim names the test that fails
when the claim stops holding; `tests/test_coverage_claims.py` fails the suite if a pin
disappears. Here the declaration is the pin, and two tests enforce it:

  test_every_declared_value_is_the_value_in_src    a move fails until this table is edited,
                                                   and the edit must restate `set_by`
  test_no_threshold_is_undeclared                  a NEW constant fails until it is declared,
                                                   as a claim or as operational

⚠️ WHAT THIS DOES NOT DO, stated so it is not over-read. A value pin makes a move VISIBLE in
review; it does not make a move WRONG. `test_bounds_are_the_shared_ones` was exactly this,
and a floor move with its pin updated passed the whole suite while the checker's path
stayed at the old value. For a `claim` whose EFFECT matters, the value pin is the floor,
not the ceiling: it needs a boundary test stated relative to the constant, as
`test_quote_bounds_govern_the_claims_path.py` does for MIN/MAX_QUOTE_CHARS.

Also not covered: numbers inside container constants (e.g. courtlistener_quota.TIER1 /
FREE, the shared rate rules) and inline literals in comparisons (32 in 10 files).

Rows that say "pre-registered" refer to records in the development history, which this
release may not carry.
"""
import ast
import importlib
import pathlib

import pytest

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "beacon"

#: The two parts release 1 leaves out (the owner's ruling, 2026-11-27). Their rows are in
#: tests/test_left_out_declarations.py, which runs on the development tree only; this
#: file walks everything else, so it passes on a release tree that does not hold them.
LEFT_OUT = ("beacon.filings", "beacon.production")


def _left_out(mod: str) -> bool:
    return any(mod == name or mod.startswith(name + ".") for name in LEFT_OUT)

#: module:NAME -> (value, kind, set_by)
#: kind is "claim" (a move changes what Beacon says about a filing) or "operational".
DECLARED: dict[str, tuple[float, str, str]] = {
    "beacon.attribution:ANCHOR_WINDOW_CHARS": (200, "claim", "db35154 2026-07-28"),
    "beacon.attribution:MAX_EXCERPT_CHARS": (300, "operational", "db35154 2026-07-28"),  # display length of the attribution inventory
    "beacon.attribution:MAX_NAME_TOKENS": (7, "claim", "title-word fix 2026-11-27"),  # words a credit may hold; a longer one is left unresolved, never cut
    "beacon.attribution:MAX_ATTRIBUTED_QUOTE_CHARS": (3000, "claim", "title-word fix 2026-11-27"),  # longest curly quotation a credit anchors to; quote integrity keeps 600
    "beacon.attribution_reported:MAX_WINDOWS": (8, "operational", "attribution tier 2"),  # windows sent to the verifier for one reported claim
    "beacon.attribution_reported:MAX_WINDOW_CHARS": (6000, "operational", "attribution tier 2"),  # characters across the windows sent for one reported claim
    "beacon.attribution_reported:OWN_TEXT_MIN_WORD_CHARS": (4, "claim", "M10 C1 brief f12929d1 2026-11-27"),  # own-text rule: a content word has at least this many characters; frozen for arm C
    "beacon.attribution_reported:OWN_TEXT_MIN_SHARED_WORDS": (2, "claim", "M10 C1 brief f12929d1 2026-11-27"),  # own-text rule: a sentence is sent only when it shares this many content words with the claim
    "beacon.gate:REPORTED_SPEECH_MAX_CALLS_CLI": (50, "operational", "M10 C2 brief 5c11762a 2026-11-27"),  # tier 2 verifier calls per CLI run
    "beacon.gate:REPORTED_SPEECH_MAX_CALLS_MCP": (10, "operational", "M10 C2 brief 5c11762a 2026-11-27"),  # smaller than the CLI's: a server call can outlast a client's timeout
    "beacon.bias_names:MAX_TABLE_BYTES": (5000000, "operational", "2026-11-17"),
    "beacon.bias_names:MAX_TABLE_ROWS": (100000, "operational", "2026-11-17"),
    "beacon.bias_names:MAX_FIELD_CHARS": (1000, "operational", "2026-11-17"),
    "beacon.bias_reviewer:MAX_BODY_BYTES": (1000000, "operational", "2026-11-17"),
    "beacon.bias_reviewer:DEFAULT_TIMEOUT_S": (60.0, "operational", "2026-11-17"),
    "beacon.caption_grade:UBIQUITOUS_AT": (10000, "claim", "801f170 2026-09-01"),
    "beacon.caption_grade:DISCRIMINATING_BELOW": (100, "claim", "801f170 2026-09-01"),
    "beacon.caption_grade:NEAR_IDENTICAL_AT": (0.9, "claim", "801f170 2026-09-01"),
    "beacon.checks.citation_date:YEAR_SLACK": (1, "claim", "2f3130f 2026-09-03"),
    "beacon.checks.citation_date:UNCOVERED_SERIES_BASELINE": (0.489, "claim", "2c213a4 2026-09-03"),
    "beacon.checks.citation_date:UNCOVERED_SERIES_DRIFT": (0.05, "claim", "2c213a4 2026-09-03"),
    "beacon.checks.citation_existence:CAPTION_CORROBORATION_FLOOR": (1000, "claim", "765e976 2026-09-03"),
    "beacon.checks.quote_integrity:MIN_FRAGMENT_CHARS": (24, "claim", "20f3a12 2026-07-23"),
    "beacon.checks.quote_integrity:NEAR_MISS_RATIO": (0.85, "claim", "6f6cce0 2026-07-23"),
    "beacon.checks.quote_integrity:MIN_ANCHOR_CHARS": (20, "claim", "6f6cce0 2026-07-23"),
    "beacon.checks.quote_integrity:MIN_QUOTATION_CHARS": (40, "claim", "ad6de35 2026-09-21"),
    "beacon.checks.quote_integrity:BRACKET_GAP_MAX_CHARS": (40, "claim", "pre-registered 2026-09-24"),
    "beacon.checks.quote_integrity:MIN_UNBRACKETED_WORDS": (6, "claim", "pre-registered 2026-09-24"),
    "beacon.checks.quote_integrity:MIN_ENDING_STEM": (3, "claim", "pre-registered 2026-09-24"),
    "beacon.checks.quote_integrity:_U_MIN_ANCHOR": (4, "claim", "pre-registered 2026-10-02"),  # words a fragment must anchor on
    "beacon.checks.quote_integrity:_U_SPAN_PAD": (10, "claim", "pre-registered 2026-10-02"),
    "beacon.checks.quote_integrity:_U_LEFT_PAD": (10, "claim", "amendment 2026-10-02"),
    "beacon.checks.quote_integrity:_U_CAP": (5, "claim", "amendment 2026-10-02"),  # anchor occurrences tried
    "beacon.checks.quote_integrity:_C4_PAD": (3, "claim", "pre-registered 2026-10-03"),  # source words padded each side of the condition-4 window
    "beacon.checks.quote_integrity:_END_MIN_WORDS": (3, "claim", "end-mark fix 2026-12-12"),  # words a quotation must end on before its closing mark is compared with the source
    "beacon.decided_line:_HEAD": (4000, "claim", "3df382e 2026-09-02"),
    "beacon.declared_sources:MAX_SOURCE_BYTES": (5_000_000, "operational", "9884102 2026-11-18"),
    "beacon.declared_sources:MAX_WIKILINK_WALK_ENTRIES": (20_000, "operational", "2026-11-18, chosen not measured"),  # files and folders one wikilink entry's walk may visit; past it, not searched in full
    "beacon.lookup_service:CAPTION_SIDE_CHARS": (199, "claim", "pre-registered 2026-10-16"),  # caption side cap; a longer side loses its rescue
    "beacon.lookup_service:MAX_CLAIMANTS": (500, "claim", "pre-registered 2026-10-16"),  # above it a key reads unreachable
    "beacon.groundtruth.lookup_keys:MAX_KEY_CHARS": (40, "claim", "pre-registered 2026-10-16; the grammar's longest key is 39"),  # a longer key is refused, so reads unreachable
    "beacon.lookup_service:MAX_KEYS": (500, "operational", "pre-registered 2026-10-16"),
    "beacon.lookup_service:KEY_LOG_DAYS": (7, "operational", "2026-10-13; pre-registered 2026-10-16"),
    "beacon.lookup_service:COUNT_LOG_DAYS": (30, "operational", "2026-10-13; pre-registered 2026-10-16"),
    "beacon.lookup_service:DEFAULT_DAILY_KEY_CAP": (20000, "operational", "pre-registered 2026-10-16"),
    "beacon.mcp_auth:MAX_LEEWAY": (60, "claim", "build 2026-11-10"),  # token clock-skew grace; beyond it an expired token is refused
    "beacon.mcp_server:MAX_SOURCE_REF_CHARS": (2048, "operational", "c990eb9 2026-11-18"),  # a declared source's ref; over it, the call is refused
    "beacon.mcp_server:MAX_SOURCE_TEXT_CHARS": (5_000_000, "operational", "c990eb9 2026-11-18"),  # one declared source's text; over it, the call is refused
    # one call's text for the three verify tools; over it, refused
    "beacon.mcp_server:MAX_TEXT_CHARS": (
        5_000_000, "operational", "MCP tidy 4b 2026-11-25"
    ),
    # mode of a file Beacon creates for what it keeps (POSIX)
    "beacon.private_files:FILE_MODE": (0o600, "operational", "MCP tidy 4b 2026-11-25"),
    # mode of a folder Beacon creates for them (POSIX)
    "beacon.private_files:DIR_MODE": (0o700, "operational", "MCP tidy 4b 2026-11-25"),
    "beacon.file_lock:LOCK_WAIT_SECONDS": (30.0, "operational", "native Windows brief v2 85d05032 2026-12-01"),  # a Windows lock waits this long, then FileLockTimeout
    "beacon.file_lock:LOCK_POLL_SECONDS": (0.05, "operational", "native Windows brief v2 85d05032 2026-12-01"),  # Windows lock retry interval
    "beacon.file_lock:REPLACE_WAIT_SECONDS": (10.0, "operational", "native Windows brief v2 85d05032 2026-12-01"),  # a Windows replace retries this long, then ReplaceBlocked
    "beacon.file_lock:REPLACE_POLL_SECONDS": (0.05, "operational", "native Windows brief v2 85d05032 2026-12-01"),  # Windows replace retry interval
    "beacon.mcp_server:MAX_SOURCES_TOTAL_CHARS": (20_000_000, "operational", "c990eb9 2026-11-18"),  # all declared text in one call; over it, the call is refused
    "beacon.entities:MIN_OCCURRENCES": (2, "claim", "f7e2a6c 2026-08-31"),
    "beacon.extract:_PAGE_DIGITS_MAX": (5, "claim", "1e93d19 2026-09-07"),
    "beacon.extract:_PARALLEL_GAP_MAX": (40, "claim", "1.0.2 year fix 2026-12-04"),  # longest gap read as parallel cites
    "beacon.extract:_MAX_WALK": (10, "claim", "pre-registered 2026-10-03"),  # the widened party walk-back
    "beacon.extract:_BIND_LOOKBACK": (2, "claim", "65c8b89 2026-08-24"),
    "beacon.extract:_CAPTION_UPPERCASE_RATIO": (0.6, "claim", "83625af 2026-07-28"),
    "beacon.extract:_CAPTION_MIN_CHARS": (20, "claim", "83625af 2026-07-28"),
    "beacon.extraction_artefacts:DOMINANT_WORDS": (6, "claim", "331c983 2026-09-03"),
    "beacon.extraction_artefacts:_MIN_HEAD": (2, "claim", "331c983 2026-09-03"),
    "beacon.groundtruth.citation_keys:YEAR_SLACK": (1, "claim", "6ba7e6c 2026-09-02"),
    "beacon.groundtruth.local_store:_NS_PER_SECOND": (1_000_000_000, "operational", "1.0.2 store copy rule 2026-12-04"),  # a unit, not a tuned value
    "beacon.groundtruth.citation_keys:FIRST_YEAR_VOLUME_CAP": (60, "claim", "6ba7e6c 2026-09-02"),
    "beacon.groundtruth.courtlistener:MIN_TEXT_FOR_ABSENCE_CLAIM": (1000, "claim", "8c56b2e 2026-08-20"),
    "beacon.groundtruth.courtlistener:MIN_TEXT_FOR_HOLDING_CLAIM": (2000, "claim", "7cea734 2026-08-21"),
    "beacon.groundtruth.courtlistener:MAX_CLAIMANTS_FOR_DISAMBIGUATION": (9, "claim", "d82cc19 2026-09-03"),
    "beacon.groundtruth.courtlistener:DEFAULT_READ_TIMEOUT_S": (60.0, "operational", "timeout ruling 2026-12-06"),  # CourtListener reply wait, from 20 s
    "beacon.groundtruth.courtlistener:MIN_READ_TIMEOUT_S": (5.0, "operational", "timeout ruling 2026-12-06"),  # lowest BEACON_COURTLISTENER_TIMEOUT used
    "beacon.groundtruth.courtlistener:MAX_READ_TIMEOUT_S": (300.0, "operational", "timeout ruling 2026-12-06"),  # highest BEACON_COURTLISTENER_TIMEOUT used
    "beacon.groundtruth.courtlistener:CONNECT_TIMEOUT_S": (10.0, "operational", "timeout ruling 2026-12-06"),  # connect wait, kept short
    "beacon.annotate:MAX_ITEM_LINES": (3, "operational", "comment ruling 2026-12-06"),  # a long Word comment risks being ignored
    "beacon.groundtruth.courtlistener:MAX_OPINIONS_READ": (6, "claim", "API sub-opinion pick 2026-12-05"),  # how many listed opinions API mode reads for the court's own
    "beacon.groundtruth.courtlistener_quota:BOUNDARY_RETRY_AFTER": (5.0, "operational", "b2a89bd 2026-09-02"),  # transport: classifies a Retry-After, changes no verdict
    "beacon.groundtruth.courtlistener_quota:RESUME_SLOTS": (10, "operational", "35b6bed 2026-09-02"),  # transport: quota pacing
    "beacon.groundtruth.local_store:PRINTED_CAPTION_CHARS": (4000, "claim", "pre-registered 2026-10-01"),  # the head a printed-caption check reads from
    "beacon.checks.citation_existence:PRINTED_CAPTION_V_WINDOW": (150, "claim", "pre-registered 2026-10-01"),  # N2: non-space chars from the first designation to the caption's v.
    "beacon.groundtruth.local_store:UNKNOWN_OPINION_RANK": (5, "claim", "0626faa 2026-07-28"),
    "beacon.groundtruth.local_search:RANK_DEPTH": (5000, "claim", "a13af62 2026-10-16"),  # clusters read before the court filter; a shallower depth can crowd a court out
    "beacon.groundtruth.local_search:POOL_PER_CLUSTER": (4, "claim", "a13af62 2026-10-16"),  # rows ranked per cluster kept; rows past the pool are never seen
    "beacon.groundtruth.local_search:MAX_TOKENS": (32, "claim", "a13af62 2026-10-16"),  # query terms kept; later terms are dropped
    "beacon.groundtruth.local_search:RANK_CACHE": (8, "operational", "wiring design"),  # ranked lists memoised per instance; output-neutral, a miss only re-ranks
    "beacon.groundtruth.local_store:_FINGERPRINT_SCHEMA": (2, "operational", "c010b86 2026-09-04"),  # a schema VERSION, not a threshold
    "beacon.impossible_cite_lane:_PARENTHETICAL_WINDOW": (60, "claim", "0d38fbf 2026-08-31"),
    "beacon.schema:MIN_PROPOSITION_CHARS": (15, "claim", "83625af 2026-07-28"),
    "beacon.schema:MAX_DECLARED_SOURCES": (50, "operational", "9884102 2026-11-18"),
    "beacon.textutil:MIN_QUOTE_CHARS": (20, "claim", "c4f4b94 2026-09-22"),
    "beacon.textutil:MAX_QUOTE_CHARS": (600, "claim", "7dfa8c6 2026-09-14"),
    "beacon.textutil:_CURLY_SPAN_MAX": (600, "claim", "long-span guard 2026-12-07"),  # longest curly quotation quote integrity and attachment read; attribution reads up to MAX_ATTRIBUTED_QUOTE_CHARS
    "beacon.textutil:_FOOTER_REPEAT_MIN": (3, "claim", "8cedb50 2026-08-10"),
    "beacon.textutil:_PLEADING_THRESHOLD": (0.25, "claim", "5256d11 2026-08-10"),
    "beacon.textutil:_COLUMN_SUPPORT": (0.15, "claim", "7d36ea8 2026-08-10"),
    "beacon.textutil:_SEQUENCE_LOOKAHEAD": (4, "claim", "7d36ea8 2026-08-10"),
    "beacon.verifier.claim_ranker:MEASURED_THRESHOLD": (0.945, "claim", "16d35a0 2026-09-18"),
    "beacon.verifier.triage:DRIFT_BAND": (0.04, "claim", "c158e14 2026-09-18"),
    "beacon.verifier.typesafe:STATE_TOKEN_BUDGET": (32000, "operational", "884ce80 2026-09-18"),  # request budget; exceeding it REFUSES, never alters a verdict
    "beacon.verifier.typesafe:_CHARS_PER_TOKEN": (3, "operational", "884ce80 2026-09-18"),  # estimate feeding the refusal budget above
    "beacon.verifier.local:LOCAL_MIN_REPLY_TOKENS": (4096, "claim", "F-len 2026-11-27"),  # floor on the local reply budget; 8 of 64 tuning items stopped at the query call's old, smaller budget
    "beacon.hidden_text:T": (24, "claim", "2026-10-05 (ported by intake 2026-10-12)"),  # registered; never re-tuned after a result
    "beacon.hidden_text:P": (3, "claim", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.hidden_text:K": (3, "claim", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.hidden_text:DPI": (150, "claim", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.hidden_text:FRAME_TOL": (1.0, "claim", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.hidden_text:HTML_TOL": (2.0, "claim", "2026-10-05 (ported by intake 2026-10-12)"),  # notice row 1
    "beacon.hidden_text:CHUNK": (20, "operational", "2026-10-05 (ported by intake 2026-10-12)"),  # pages per render call
    "beacon.pdf_sandbox:TIMEOUT_S": (120, "operational", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.pdf_sandbox:CPU_S": (120, "operational", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.pdf_sandbox:FSIZE_B": (268435456, "operational", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.pdf_sandbox:NOFILE": (256, "operational", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.pdf_sandbox:MAX_PAGE_PX": (40000000, "operational", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.pdf_sandbox:MAX_DOC_PX": (2000000000, "operational", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.pdf_sandbox:MAX_PAGES": (5000, "operational", "2026-10-05 (ported by intake 2026-10-12)"),
    "beacon.intake:SCAN_MIN_CHARS": (20, "claim", "intake 2026-10-12"),
    "beacon.intake:MAX_INPUT_B": (536870912, "operational", "intake 2026-10-12"),
    "beacon.text_layer:SAMPLE": (12, "claim", "scan_detect.py, re-implemented 2026-10-12"),
    "beacon.text_layer:IMAGE_AREA": (0.5, "claim", "scan_detect.py, re-implemented 2026-10-12"),
    "beacon.text_layer:FORM_DEPTH": (8, "operational", "2026-10-12 (pre-registered): Form XObject nesting read before not_checked"),
    "beacon.text_layer:MAX_STREAMS": (4000, "operational", "2026-10-12: content and form streams fetched per PDF before not_checked"),
    "beacon.intake:EXIT_REFUSED": (6, "operational", "intake 2026-10-12"),
    "beacon.intake:EXIT_NO_INTAKE": (7, "operational", "intake 2026-10-12"),
    "beacon.docx_text:MAX_PART_B": (67108864, "operational", "Word intake 2026-12-05"),
    "beacon.docx_text:MAX_MEMBERS": (10000, "operational", "Word intake 2026-12-05"),
    "beacon.verifier.openai_cloud:OPENAI_MIN_REPLY_TOKENS": (4096, "operational", "OpenAI verifier 2026-12-05"),
    "beacon.docx_text:MAX_DEPTH": (256, "operational", "Word intake review fix 2026-12-05"),
    "beacon.docx_text:_STEP": (1048576, "operational", "Word intake review fix 2026-12-05"),
    "beacon.cli:EXIT_RECORD_NOT_WRITTEN": (8, "operational", "record 2026-10-12"),
    "beacon.store_build:REPORT_EVERY": (100_000, "operational", "store_build 2026-10-15"),  # progress-print cadence only
}


def _numeric_constants(left_out: bool = False) -> dict[str, float]:
    """The constants of every module outside LEFT_OUT, or with `left_out`, of those inside it."""
    found: dict[str, float] = {}
    for p in sorted(SRC.rglob("*.py")):
        mod = "beacon." + ".".join(p.relative_to(SRC).with_suffix("").parts)
        if _left_out(mod) != left_out:
            continue
        for n in ast.parse(p.read_text(encoding="utf-8")).body:
            if not isinstance(n, (ast.Assign, ast.AnnAssign)) or n.value is None:
                continue
            t = n.targets[0] if isinstance(n, ast.Assign) else n.target
            if not isinstance(t, ast.Name) or not t.id.lstrip("_").isupper():
                continue
            v = n.value.operand if isinstance(n.value, ast.UnaryOp) else n.value
            if isinstance(v, ast.Constant) and isinstance(v.value, (int, float)) \
                    and not isinstance(v.value, bool):
                found[f"{mod}:{t.id}"] = ast.literal_eval(n.value)
    return found


def test_the_scan_can_see_a_constant() -> None:
    """Positive control: an empty scan would make both tests below pass vacuously."""
    assert "beacon.textutil:MIN_QUOTE_CHARS" in _numeric_constants()


def test_the_left_out_names_are_frozen() -> None:
    assert LEFT_OUT == ("beacon.filings", "beacon.production")
    filings, production = LEFT_OUT
    assert _left_out(production + ".store") and _left_out(filings)
    assert not _left_out(production + "s") and not _left_out(filings + "_x")


def test_no_threshold_is_undeclared() -> None:
    missing = sorted(set(_numeric_constants()) - set(DECLARED))
    assert not missing, (
        f"undeclared numeric constant(s): {missing}. Declare each in DECLARED with its "
        "value, kind and the commit that set it. A threshold nobody declared is one "
        "nobody will notice moving.")


def test_no_declaration_is_stale() -> None:
    stale = sorted(set(DECLARED) - set(_numeric_constants()))
    assert not stale, f"declared but gone from src: {stale}. Remove the row in the same commit."


@pytest.mark.parametrize("key", sorted(DECLARED))
def test_every_declared_value_is_the_value_in_src(key: str) -> None:
    mod, name = key.split(":")
    live = getattr(importlib.import_module(mod), name)
    value, kind, set_by = DECLARED[key]
    assert kind in ("claim", "operational"), f"{key}: unknown kind {kind!r}"
    assert live == value, (
        f"{key} is {live!r} in src but declared {value!r} (set by {set_by}). If the move is "
        "intended, edit DECLARED in the same commit and restate set_by. That is the point.")

