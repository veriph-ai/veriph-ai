"""Command line interface.

    veriph-ai doctor          check credentials and report what can run
    veriph-ai check FILE      verify a document

`beacon-verify` is the earlier name of the same command and still works.

`doctor` exists because Beacon's capability is credential-dependent in a way that
is easy to misread. Without a CourtListener token, citation existence still
resolves — but opinion text does not, so holding-misrepresentation returns
UNVERIFIED for every claim. That is correct fail-closed behavior and it is also
invisible: the run completes, findings appear, and nothing obviously announces
that the check which matters most never actually ran. `doctor` says so plainly.
"""

from __future__ import annotations

import argparse
import asyncio
import contextvars
import functools
import hashlib
import os
import sys
from pathlib import Path

from beacon import __version__, legacy_names, netpolicy, token_command, user_settings
from beacon.declared_sources import read_declared_sources
from beacon.statutes import load_default as load_statute_index
from beacon.gate import (
    REPORTED_SPEECH_MAX_CALLS_CLI,
    SubmissionGate,
    default_registry,
    reported_speech_line,
)
from beacon.groundtruth.courtlistener import (
    CourtListenerSource,
    Resolution,
    close_shipped_source,
    shipped_source,
)
from beacon.groundtruth import courtlistener_quota
from beacon.groundtruth.local_store import STORE_VALIDATED, StoreInvalid, resolve_store_path
from beacon.provenance import AuditLog
from beacon.record_log import RecordLogRefused, check_chain, check_log, choose_log
from beacon.verification_record import (
    for_review_line, status_line, status_reason, zero_citations_line,
)
from beacon.schema import (
    CheckClass,
    Determination,
    FindingMode,
    GateStatus,
    MatterContext,
    QuoteNote,
    VerificationRequest,
)

TOKEN_ENV = "COURTLISTENER_API_TOKEN"
VERIFIER_ENV = "BEACON_VERIFIER_API_KEY"
TOKEN_URL = "https://www.courtlistener.com/profile/api-token/"

OK = "  ok  "
WARN = " warn "
FAIL = " fail "


def _line(status: str, message: str) -> None:
    print(f"[{status}] {message}")


async def _probe_courtlistener(token: str | None) -> tuple[bool, str]:
    """Confirm the token is accepted, using an endpoint that requires auth."""
    import httpx

    if not netpolicy.lookups_enabled():
        return False, "not checked: BEACON_NETWORK is off"
    if not token:
        return False, "not set"
    from beacon.groundtruth.courtlistener import (
        GroundTruthUnavailable,
        _LedgerTransport,
        courtlistener_timeout,
    )

    # A real request against the same allowance as lookups, so it takes a ledger slot through
    # the same counted transport. A full window sends nothing, and the line says why.
    async with httpx.AsyncClient(timeout=courtlistener_timeout(),
                                 transport=_LedgerTransport()) as client:
        try:
            response = await client.get(
                "https://www.courtlistener.com/api/rest/v4/opinions/",
                params={"page_size": "1"},
                headers={
                    "Authorization": f"Token {token}",
                    "User-Agent": netpolicy.user_agent(),
                },
            )
        except GroundTruthUnavailable as exc:
            return False, f"not checked: {exc}"
        except httpx.HTTPError as exc:
            detail = str(exc) or type(exc).__name__
            return False, f"could not reach CourtListener: {detail}"
    if response.status_code == 200:
        return True, "accepted"
    if response.status_code in (401, 403):
        return False, "rejected — check the token was copied whole"
    return False, f"unexpected HTTP {response.status_code}"


def ledger_sentence() -> str:
    """doctor's CourtListener ledger line. Reading the ledger takes no slot and creates no file;
    the token probe before it is a real request and takes one, so the counts include it."""
    s = courtlistener_quota.status()
    lim = s["limits"]
    where = "from BEACON_CL_LEDGER" if s["source"] == "environment" else "the default"
    tier = (f"{s['tier']} (from BEACON_CL_TIER)" if s["tier_source"] == "environment"
            else f"{s['tier']} (the default; BEACON_CL_TIER=free lowers it)")
    fallback = "; fallen back to free after three short waits from CourtListener in an hour" if s["fallback"] else ""
    return (f"CourtListener ledger: {s['path']} ({where}); limit {tier}{fallback}: "
            f"{lim['daily']} a day, {lim['hourly']} an hour, one every {lim['spacing']:g} s; "
            f"requests: {s['day']} in the last 24 hours, {s['hour']} in the last hour")


async def doctor() -> int:
    from beacon.groundtruth.courtlistener import read_timeout_setting, timeout_sentence
    from beacon.verifier.choose import default_verifier, model_statement

    # Read the settings first, then choose the verifier. An invalid value
    # of any, or an address the local rule refuses, stops the run before any
    # probe is made, with the CLI's usage-error code.
    try:
        netpolicy.network_enabled()
        read_timeout_setting()
        courtlistener_quota.tier_setting()
        courtlistener_quota.ledger_setting()
        verifier = default_verifier()
    except ValueError as e:
        print(f"refusing to run: {e}", file=sys.stderr)
        return 2

    print("veriph.ai — credential check\n")

    # W-TOKEN K3/K4: one resolver each for the token and lookups; the environment
    # wins, and each line names its source, never the value.
    for note in user_settings.tighten_existing():
        _line(WARN, f"settings: {note}")
    found = user_settings.resolve_token()
    token = found.value
    verifier_key = os.environ.get(VERIFIER_ENV)
    missing_key = verifier.credential_missing()

    # --- ground truth ---
    token_ok, detail = await _probe_courtlistener(token)
    if token_ok:
        _line(OK, f"{TOKEN_ENV}: {detail} {user_settings.token_sentence(found)}")
    elif token:
        _line(FAIL, f"{TOKEN_ENV}: {detail} {user_settings.token_sentence(found)}")
    else:
        _line(WARN, f"{TOKEN_ENV}: {user_settings.token_sentence(found)}")
    print(f"[{OK if user_settings.resolve_lookups()[0] else WARN}] {user_settings.lookups_sentence()}")
    _line(OK, timeout_sentence())
    _line(OK, ledger_sentence())
    _line(OK if netpolicy.network_enabled() else WARN, user_settings.model_sending_sentence())
    # K7a: both audit-log paths, each with its source. Nothing is created to print them.
    for label, path, source in _audit_paths():
        _line(OK, f"audit log ({label}): {path} ({source})")
    for sentence in legacy_names.fallbacks():
        _line(WARN, sentence)

    # Existence is probed through the source `check` uses (`shipped_source`): the
    # local store when one is set, otherwise the CourtListener API. A bare API
    # source here reported FAIL with a valid store and the network off while
    # `check` resolved citations from that store.
    try:
        probe_source, _ = shipped_source(api_token=token)
    except StoreInvalid as e:
        probe = Resolution(found=False, unavailable_reason=f"local store refused: {e}")
    else:
        try:
            probe = await probe_source.resolve("347 U.S. 483")
        finally:
            await close_shipped_source(probe_source)
    if probe.found:
        _line(OK, "citation existence: reachable (Brown v. Board resolved)")
    else:
        _line(FAIL, f"citation existence: {probe.unavailable_reason}")

    # --- local store: which store `check` would use. No network. ---
    store_ok = True
    try:
        store = resolve_store_path()
    except StoreInvalid as e:
        store_ok = False
        _line(FAIL, f"local store: {e} — `check` will refuse to run until this is fixed or unset")
    else:
        if store is None and not user_settings.resolve_lookups()[0]:
            # Lookups off: `check` sends nothing, so the API is not its source.
            _line(WARN, "local store: none found — lookups are off, so `check` uses no "
                        "lookup source and does not check citations against case law")
        elif store is None:
            _line(WARN, "local store: none found — `check` resolves citations through the "
                        "CourtListener API; accuracy figures measured with a local store do "
                        "not describe this mode")
        else:
            _line(OK, f"local store: {store} (authoritative); validated: {STORE_VALIDATED}")

    # --- verifier ---
    # One line, the same statement `check` and the MCP server give: which model
    # was chosen and what it sends. OK only when nothing is missing.
    _line(OK if missing_key is None else WARN, model_statement(verifier)["statement"])

    # --- what this means, which is the point of the command ---
    print("\nChecks available with the current configuration:\n")
    rows = [
        ("citation existence", probe.found, "needs CourtListener reachable"),
        (
            "adverse-authority omission",
            probe.found and missing_key is None,
            "needs CourtListener + a model (local, or BEACON_CLOUD_MODEL=anthropic or openai)",
        ),
        # Launch scope: not run in this release, whatever is set.
        ("holding misrepresentation", False, "NOT CHECKED in this release"),
    ]
    for name, available, requirement in rows:
        mark = "yes" if available else "no "
        print(f"  {mark}  {name:<28} {'' if available else requirement}")

    print(
        "\nThis release does not check how a brief states a cited case's holding.\n"
        "holding-misrepresentation returns one NOT CHECKED row on every run, with\n"
        "or without a token or key. No model is asked."
    )
    if not token_ok:
        print(
            f"\nWithout a token, a check that needs opinion text from the\n"
            f"CourtListener API cannot read it, and will not guess.\n"
            f"\nGet a free token:\n"
            f"  1. Create an account at https://www.courtlistener.com/register/\n"
            f"  2. Open {TOKEN_URL}\n"
            f"  3. Run veriph-ai token in a terminal window of your own, and paste it there\n"
        )
    from beacon.verifier import openai_cloud

    if missing_key in (openai_cloud.KEY_ENV, openai_cloud.MODEL_ENV):
        # The OpenAI verifier was chosen and its own key or model is unset.
        print(
            f"\n{openai_cloud.KEY_ENV} is your OpenAI API key, from your own OpenAI account.\n"
            f"It is kept separate from any key the calling application uses, and from OPENAI_API_KEY.\n"
            f"{openai_cloud.MODEL_ENV} names the model; it has no default.\n"
            f"  export {openai_cloud.KEY_ENV}='sk-...'\n"
            f"  export {openai_cloud.MODEL_ENV}='<model name>'\n"
            f"Until a measurement lists that model, its adverse-authority findings read UNVERIFIED.\n"
        )
    elif (
        missing_key is not None
        and missing_key != netpolicy.NETWORK_ENV
        and not verifier_key
    ):
        # Only when the absent key is what stops the model checks. With the
        # network off it is not, so only the network-off statement is printed;
        # and with a key set but no opt-in, the statement says what is missing.
        print(
            f"\n{VERIFIER_ENV} is veriph.ai's own Anthropic key, deliberately separate\n"
            f"from any key the calling application uses — the verifier must not run on\n"
            f"the caller's inference path.\n"
            f"  export {VERIFIER_ENV}='sk-ant-...'\n"
            f"  export BEACON_CLOUD_MODEL=anthropic   # a key alone sends nothing\n"
        )

    return 0 if (token_ok and missing_key is None and store_ok) else 1


def _audit_paths() -> list[tuple[str, str, str]]:
    """(label, absolute path, source) for the CLI's and the MCP server's audit logs (K7a)."""
    env = os.environ.get("BEACON_AUDIT_LOG")
    if env:
        p = os.path.abspath(env)
        return [("veriph-ai check, run here", p, "from BEACON_AUDIT_LOG"),
                ("MCP server", p, "from BEACON_AUDIT_LOG")]
    return [("veriph-ai check, run here", os.path.abspath(legacy_names.audit_log()), "the default"),
            ("MCP server", str(user_settings.mcp_audit_default()), "the default")]


#: A requested --record could not be written. Distinct from every verdict code. A run
#: that is BLOCKED exits 1 instead, with RECORD NOT WRITTEN still on stderr; a record's
#: audit log that is refused before any verdict exits 8.
EXIT_RECORD_NOT_WRITTEN = 8


def _refused_log(record: Path | None) -> int | None:
    """EXIT_RECORD_NOT_WRITTEN when the log this record would use is refused, else None.
    Nothing is created: the log is made by the run's first append."""
    if record is None:
        return None
    env = os.environ.get("BEACON_AUDIT_LOG")
    log = choose_log(record, env)
    # The nearest thing that exists above the log must be a folder: a dangling
    # symlink there passes `check_log` and then fails where the log is made.
    above = next((p for p in log.parents if os.path.lexists(p)), None)
    try:
        check_log(log, default=not env)
        if above is not None and not above.is_dir():
            raise RecordLogRefused(f"the folder of the audit log {str(log)!r} cannot be used")
    except RecordLogRefused as e:
        print(f"RECORD NOT WRITTEN: {e}. The audit log of a record must be new, or empty if BEACON_AUDIT_LOG names it.", file=sys.stderr)
        return EXIT_RECORD_NOT_WRITTEN
    return None


def _missing_model(verifier) -> str | None:
    """The setting whose absence means no model runs, else None. Decided by the built
    verifier's own credential check, never by the key's presence. A test may replace
    `_verifier` with None or a duck-typed stand-in; for those the key-alone rule
    still applies."""
    probe = getattr(verifier, "credential_missing", None)
    if callable(probe):
        return probe()
    return None if os.environ.get(VERIFIER_ENV) else VERIFIER_ENV


def _refused_adverse_record(record: Path | None, jurisdiction: str | None, allowed: bool) -> int | None:
    """2 when an adverse search may run and put its queries and verdicts in the record,
    else None. Nothing is read or written. It asks only for a model and a jurisdiction:
    whether a search source exists is not known before one is built."""
    if record is None or allowed or not jurisdiction:
        return None
    try:
        missing = _missing_model(_verifier())
    except ValueError as e:
        print(f"refusing to run: {e}", file=sys.stderr)
        return 2
    if missing is not None:
        return None
    print(
        "refusing to run: --record with --jurisdiction and a model may put the adverse "
        "search (its queries and what it found) in the record, which may go to the other "
        "side. Run without --record, or add --record-adverse-search.",
        file=sys.stderr,
    )
    return 2


#: The sources one `check` call opened; `_closes_sources` closes them when it returns.
_OPENED: contextvars.ContextVar[list | None] = contextvars.ContextVar("cli_opened_sources", default=None)


def _closes_sources(fn):
    """Close every source `fn` opened, however it returns. An open read-only store
    holds its file: on Windows it cannot be deleted, replaced or renamed meanwhile."""

    @functools.wraps(fn)
    async def run(*args, **kwargs):
        opened: list = []
        token = _OPENED.set(opened)
        try:
            return await fn(*args, **kwargs)
        finally:
            _OPENED.reset(token)
            for source in opened:
                await close_shipped_source(source)

    return run


@_closes_sources
async def check(
    path: Path,
    jurisdiction: str | None,
    court: str | None,
    record: Path | None = None,
    record_ids: dict[str, str] | None = None,
    intake_record: dict | None = None,
    intake_out: Path | None = None,
    source_roots: list[Path] | None = None,
    record_adverse_search: bool = False,
    annotate_src: Path | None = None,
    write_back: dict | None = None,
) -> int:
    if not path.exists():
        print(f"no such file: {path}", file=sys.stderr)
        return 2
    if record is not None and record.exists():
        print(f"refusing to run: --record {record} exists; a record is never overwritten", file=sys.stderr)
        return 2
    if (refused := _refused_adverse_record(record, jurisdiction, record_adverse_search)) is not None:
        return refused
    if (refused := _refused_log(record)) is not None:
        return refused
    for root in source_roots or []:
        if not root.is_dir():
            print(f"refusing to run: --source-root {root} is not a folder", file=sys.stderr)
            return 2

    try:
        document_text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        # No byte of the file in the line: `from` and the error text are left out.
        print(f"refusing to run: {path} is not UTF-8 text", file=sys.stderr)
        return 2
    try:
        declared_sources, source_reasons = read_declared_sources(
            document_text,
            document_dir=path.parent,
            roots=list(source_roots or []),
        )
    except ValueError as exc:
        # Refused before anything is printed on stdout, as the other refusals are.
        print(f"refusing to run: {exc}", file=sys.stderr)
        return 2

    try:
        ground_truth, grounding = shipped_source(api_token=user_settings.resolve_token().value)
        opened = _OPENED.get()
        if opened is not None:
            opened.append(ground_truth)
    except StoreInvalid as e:
        # 2 is the usage-error code. A named or found store that is not usable is
        # refused, never created and never swapped for the API.
        print(f"refusing to run: {e}. Fix it, or unset BEACON_LOCAL_STORE.", file=sys.stderr)
        return 2
    except netpolicy.NetworkSettingInvalid as e:
        # An invalid BEACON_NETWORK is a usage error, like an unusable store:
        # stop before anything is sent.
        print(f"refusing to run: {e}", file=sys.stderr)
        return 2
    from beacon.verifier.choose import answered_counts, answered_since, model_statement

    try:
        verifier = _verifier()
    except ValueError as e:
        # An invalid setting, or an address the local model's rule refuses, is a
        # usage error: stop before anything is sent. The message is the error's own.
        print(f"refusing to run: {e}", file=sys.stderr)
        return 2
    statement = model_statement(verifier)
    cloud_names = {"api.anthropic.com": "Anthropic", "api.openai.com": "OpenAI"}
    if statement["sends_to"] in cloud_names:
        # Said before the gate runs, so a reader knows what leaves before it does.
        print(
            "CLOUD MODEL: this run sends the brief's position sentences, and the "
            f"text of candidate opinions,\nto {cloud_names[statement['sends_to']]} "
            f"({statement['sends_to']}). The "
            "text is not cloaked. Unset BEACON_CLOUD_MODEL to stop this.",
            file=sys.stderr,
        )
    if record is not None:
        # One record, one log: the chain the record prints starts at the first row.
        log = choose_log(record, os.environ.get("BEACON_AUDIT_LOG"))
        try:
            audit = AuditLog(log)
        except OSError:
            print(f"RECORD NOT WRITTEN: the folder of the audit log {str(log)!r} cannot be used", file=sys.stderr)
            return EXIT_RECORD_NOT_WRITTEN
    else:
        audit = AuditLog(os.environ.get("BEACON_AUDIT_LOG", legacy_names.audit_log()))
    gate = SubmissionGate(
        registry=default_registry(),
        ground_truth=ground_truth,
        verifier=verifier,
        audit=audit,
        statutes=load_statute_index(),
        # Reported speech runs only if the gate's switch is on; the CLI's
        # budget is the larger one.
        reported_max_calls=REPORTED_SPEECH_MAX_CALLS_CLI,
    )

    missing_key = _missing_model(verifier)

    checks = None
    if missing_key is not None:
        # Without a model, only the deterministic check can run. Say so rather
        # than emitting a verdict that looks complete.
        # Both of these are deterministic: neither touches ctx.verifier. Quote
        # integrity is string comparison against retrieved opinion text, so
        # excluding it from the no-key path dropped the highest-value check for
        # no reason — and the no-key path is the one a first user runs.
        #
        # Holding and adverse are REQUESTED too, so the gate reports them in its
        # NOT RUN lane rather than as a silence. They do not run: the verifier
        # has no model, and the gate checks that before the run. No other check
        # is added.
        checks = [
            CheckClass.CITATION_EXISTENCE,
            CheckClass.QUOTE_INTEGRITY,
            CheckClass.CITATION_DATE,
            CheckClass.HOLDING_MISREPRESENTATION,
            CheckClass.ADVERSE_AUTHORITY_OMISSION,
        ]
        print(
            f"note: no model will run ({missing_key}) — running citation existence, "
            "quote integrity and citation date only (all three are deterministic "
            "and need no model). "
            "The adverse-authority check is NOT included in this verdict, and "
            "this release does not check holdings at all.\n",
            file=sys.stderr,
        )

    before = answered_counts(verifier)
    verdict = await gate.verify(
        VerificationRequest(
            output_text=document_text,
            context=MatterContext(jurisdiction=jurisdiction, court=court),
            checks=checks,
            declared_sources=declared_sources,
        )
    )

    print(status_line(verdict))
    # This is the same reason the record opens with.
    print(f"            {status_reason(verdict)}")
    zero = zero_citations_line(verdict)
    if zero:
        # The status cannot say this: NOTHING_VERIFIED ranks below UNVERIFIED.
        print(f"            {zero}")
    if intake_record is not None:
        # The text-layer label (PDF) or the Word file notes sit beside the status: they qualify
        # every finding below them.
        for line in (intake_record.get("text_layer", {}).get("lines", [])
                     + intake_record.get("docx", {}).get("lines", [])):
            print(f"            {line}")
    # The status reports accusations only, so the review count is printed
    # beside it every time — a reader of the status alone never sees these.
    print(f"            {for_review_line(verdict)}")
    # Attribution: the gate runs the check only when this file declared sources,
    # and the CLI is the only party that reads them. With no manifest, say what
    # the run did not check. With one, the summary finding below carries the
    # counts, and each entry the reader could not read is named here.
    if declared_sources is None:
        print("            attribution: not checked (this file declares no sources)")
    # Reported speech, every run: off in this release, or its counts. A gate
    # with no switch to read (a stand-in) runs no reported speech: off.
    print(
        f"            {reported_speech_line(verdict, getattr(gate, 'reported_speech', False))}"
    )
    for reason in source_reasons:
        print(f"            {reason}")
    # Which store this run used, every run, so a figure is never read against
    # the wrong configuration.
    print(f"            {grounding['statement']}")
    # Which model this run used, and what it sent — and, after the run, which
    # model ids its responses named. Every run prints both, so an absent answer
    # is never read as a model that examined the text.
    answered = answered_since(verifier, before)
    print(f"            {statement['statement']}")
    print(f"            model answered: {', '.join(answered) if answered else 'none'}")
    # Printed every run, including 0, so an absent note is never read as "no
    # quotation marks were omitted".
    # The headline names the checks that were NOT CHECKED for want of a key, so
    # a clean brief's status (READY_FOR_REVIEW, or WARNING for a missing key)
    # says why. No claim about the checks that ran.
    no_key = not_checked_no_key_line(verdict)
    # A check not run because the network is off gets its own headline, beside
    # the no-key one and matched the same way.
    network_off = not_run_network_off_line(verdict)
    # Launch scope: the holding check's absence is said every run it applies,
    # beside the status, so a clean brief's READY_FOR_REVIEW says why.
    release = not_checked_this_release_line(verdict)
    tail = [line for line in (release, no_key, network_off) if line]
    print(f"            {not_placed_line(verdict)}" + ("" if tail else "\n"))
    for i, line in enumerate(tail):
        print(f"            {line}" + ("\n" if i == len(tail) - 1 else ""))
    # Under READY_FOR_REVIEW, the line for what the checks that ran gave still
    # prints: a bounded search or a judged pass is no less bounded or judged
    # because another check did not run.
    ran = verdict.status_of_what_ran
    if ran is GateStatus.PASSED_BOUNDED:
        # The status a caller branches on says "clean". This says what clean
        # means here: a search found nothing, over a corpus nobody can prove
        # complete. Printing it is the difference between a bounded claim and
        # an overclaim.
        print(
            "            Clean, but bounded: at least one result is an absence "
            "finding\n            limited by the coverage of the search that "
            "produced it. Searching\n            and finding nothing is not the "
            "same as there being nothing.\n"
        )
    elif ran is GateStatus.NOT_FLAGGED and verdict.for_review:
        # NOT_FLAGGED here does not mean a model found nothing: it marked items
        # for review, which are not findings of error and never block.
        print(
            "            No finding of error. A model marked items worth a second "
            "look (FOR REVIEW\n            below); they are not findings, and "
            "nothing was decided against the source.\n"
        )
    elif ran is GateStatus.NOT_FLAGGED:
        # The status says a model examined the document and flagged nothing.
        # It does not say anything was decided: every clean result here is a
        # model's judgment, and a judged pass is an opinion about the text,
        # not a verification of it against the source.
        print(
            "            Not flagged, not decided: every clean result is a "
            "model's judgment.\n            Nothing was decided against the "
            "source. A judged pass is an opinion about\n            the text, "
            "not a verification of it.\n"
        )
    for finding in verdict.findings:
        mark = "FOR REVIEW " if finding.is_for_review else MARKS[finding.determination]
        if (
            finding.check is CheckClass.ADVERSE_AUTHORITY_OMISSION
            and finding.mode is FindingMode.FLAG
            and finding.determination is Determination.VERIFIED
        ):
            # A model found nothing to flag; "verified" would say more than that.
            mark = "NOT FLAGGED"
        # A line break inside a summary or basis keeps the indent.
        print(f"{mark} {_indent(finding.summary)}")
        print(f"            {_indent(finding.basis)}")
        for authority in finding.checked_against:
            if authority.source_uri:
                print(f"            {authority.source_uri}")
        print()

    for entry in verdict.conflict_log:
        print(f"CONFLICT    {entry.proposition}")
        print(f"            {entry.basis}\n")

    print(f"audit event: {verdict.audit_event_id}")
    if intake_record is not None and intake_out is not None:
        # intake.json carries what check extracted, so the intake record says "0" too.
        from beacon import intake as I

        intake_record["check"] = {"citations_extracted": verdict.citations_extracted,
                                  "audit_event_id": verdict.audit_event_id}
        if annotate_src is not None and write_back is not None:
            intake_record["annotated"] = _write_back(annotate_src, intake_out, verdict, write_back)
        I.write_record(intake_out, intake_record)
    if record is not None:
        try:
            _write_record(record, verdict, audit, ground_truth, record_ids or {}, intake_record)
        except (ValueError, KeyError, OSError) as e:
            print(f"RECORD NOT WRITTEN: {e}", file=sys.stderr)
            return EXIT_CODES[verdict.status] if verdict.status is GateStatus.BLOCKED else EXIT_RECORD_NOT_WRITTEN
        print(f"record: {record}")
    # Fail-closed exit codes: only a pass exits 0. CI gating on the exit code
    # must not treat "could not verify" (WARNING) or "nothing was examined"
    # (NOTHING_VERIFIED) as a pass. 2 is reserved for usage errors.
    #
    # PASSED_BOUNDED exits 0 because nothing was found wrong, and failing a
    # build because a search came back empty would be incorrect. Its bound is
    # carried in the printed output and in the status value itself, which is
    # where a caller that cares can read it — an exit code has no room for an
    # epistemic caveat.
    #
    # NOT_FLAGGED does NOT exit 0 (schema 0.2.0). A judged-only run is not a
    # decided pass, and an exit code of 0 is exactly the reading a caller must
    # not be able to make of it. 5 is distinct from 3 (could not verify) and 4
    # (nothing examined): something WAS examined, by a model, and nothing was
    # flagged. The map is module-level so a test can assert it covers every
    # GateStatus member — the KeyError a new status would otherwise raise here
    # is a crash no test in this suite exercised.
    return EXIT_CODES[verdict.status]


def _write_record(record: Path, verdict, audit, ground_truth, ids: dict[str, str], intake_record) -> None:
    """Render the Verification Record v2 for this run with the existing exporter, unchanged in
    what it says. Filing, caption and forum are as supplied, never invented."""
    from beacon.verification_record import (
        SnapshotId, _chain_lines, derived_coverage_edition, render_verification_record,
    )

    from beacon.private_files import open_private
    from beacon.provenance import UNREADABLE_LINE

    # The whole log is compared with this run's chain below. A row that cannot be
    # read is refused here by name, because a parser's message would print it.
    # Reading the log skips such a row, so the chain check names it: a break whose
    # reason is UNREADABLE_LINE. The log is read three separate times: the rows, the
    # chain check (which reads and rehashes every record again) and the bytes. The
    # first two can differ if a row is appended between them. The bytes are read
    # last, so a row added before them is seen; a row added after them is not.
    rows = list(audit)
    unreadable = any(b.reason.startswith(UNREADABLE_LINE) for b in audit.verify_chain())
    lines = audit.path.read_bytes().split(b"\n")
    if unreadable or lines.pop() != b"":
        raise RecordLogRefused(f"the audit log {str(audit.path)!r} holds a row that cannot be read")
    by_id = {r.event_id: r for r in rows}
    head = by_id.get(verdict.audit_event_id)
    if head is None:
        raise ValueError(f"audit event {verdict.audit_event_id} is not in {audit.path}")
    chain = [r for r in rows if r.correlation_id == head.correlation_id]
    check_chain(audit.path, [x.decode("utf-8", "replace") for x in lines], _chain_lines(chain))
    digests = {r.content_digest for r in chain if r.content_digest}
    if len(digests) != 1:
        raise ValueError(f"the chain carries {len(digests)} document digests, not one")
    text = render_verification_record(
        verdict,
        chain,
        document_digest=digests.pop(),
        filing=ids["filing"],
        case_caption=ids["caption"],
        forum=ids["forum"],
        corpus_snapshot=SnapshotId.from_corpus_version(ground_truth.corpus_version()),
        coverage_edition=derived_coverage_edition(),
        intake=intake_record,
    )
    with open_private(record, "x", encoding="utf-8") as fh:
        fh.write(text + "\n")


#: The label printed beside each finding, one per Determination. Module-level so a
#: test can assert it is exhaustive: VERIFIED_WITH_MISMATCH (schema, 2026-08-28) was
#: missing from the map the CLI built inline since 2026-07-22, so any citation whose
#: case name disagreed crashed `beacon check` with a KeyError after the verdict was
#: computed. A mismatch is a WARNING the filer must read, so its mark is never a pass.
MARKS = {
    Determination.VERIFIED: "verified   ",
    Determination.VERIFIED_WITH_MISMATCH: "MISMATCH   ",
    Determination.FLAGGED: "FLAGGED    ",
    Determination.UNVERIFIED: "unverified ",
    Determination.NOT_APPLICABLE: "n/a        ",
}

EXIT_CODES = {
    GateStatus.PASSED: 0,
    GateStatus.PASSED_BOUNDED: 0,
    GateStatus.BLOCKED: 1,
    GateStatus.WARNING: 3,
    GateStatus.NOTHING_VERIFIED: 4,
    GateStatus.NOT_FLAGGED: 5,
    GateStatus.READY_FOR_REVIEW: 3,
}


def _indent(text: str) -> str:
    return text.replace("\n", "\n            ")


def not_placed_line(verdict) -> str:
    """How many quotation-mark notes could not be placed exactly on this run."""
    n = sum(1 for f in verdict.findings if f.quote_note is QuoteNote.MARKS_NOT_PLACED)
    return f"quote notes not placed: {n}"


def not_checked_no_key_line(verdict) -> str | None:
    """The headline line, or None when no check was skipped for want of a key."""
    from beacon.gate import not_checked_no_key_summary
    from beacon.schema import check_label

    names = [
        check_label(f.check) for f in verdict.findings
        if f.summary == not_checked_no_key_summary(f.check)
    ]
    if not names:
        return None
    return (
        f"NOT CHECKED: {', '.join(names)} — "
        f"{'it needs' if len(names) == 1 else 'they need'} a model API key, "
        "and none is configured."
    )


def not_run_network_off_line(verdict) -> str | None:
    """The headline for checks not run because BEACON_NETWORK is off."""
    from beacon.gate import not_run_network_off_summary
    from beacon.schema import check_label

    names = [
        check_label(f.check) for f in verdict.findings
        if f.summary == not_run_network_off_summary(f.check)
    ]
    if not names:
        return None
    return (
        f"NOT RUN: {', '.join(names)}; "
        f"{'it needs' if len(names) == 1 else 'they need'} a model on another "
        "host, and BEACON_NETWORK is off."
    )


def not_checked_this_release_line(verdict) -> str | None:
    """The launch-scope line, or None when no check in the release set was requested."""
    from beacon.gate import NOT_CHECKED_THIS_RELEASE, not_checked_this_release_summary, release_label

    names = [
        release_label(f.check) for f in verdict.findings
        if f.check in NOT_CHECKED_THIS_RELEASE
        and f.summary == not_checked_this_release_summary(f.check)
    ]
    if not names:
        return None
    return (
        f"NOT CHECKED in this release: {', '.join(names)} — veriph.ai does not "
        "judge how a brief states a cited case's holding."
    )


async def intake(
    path: Path,
    out: Path,
    jurisdiction: str | None,
    court: str | None,
    record: Path | None = None,
    record_ids: dict[str, str] | None = None,
    record_adverse_search: bool = False,
    write_back: dict | None = None,
) -> int:
    """Convert a filed PDF with the pinned converter, or read a Word .docx, record both hashes, then check the text.

    A refusal writes intake.json with the reason and exits EXIT_REFUSED (6) or
    EXIT_NO_INTAKE (7); it never reaches `check`. A refused audit log exits
    EXIT_RECORD_NOT_WRITTEN (8) before that and writes nothing."""
    from beacon import intake as I

    if not path.is_file():
        print(f"no such file: {path}", file=sys.stderr)
        return 2
    if record is not None and record.exists():
        print(f"refusing to run: --record {record} exists; a record is never overwritten", file=sys.stderr)
        return 2
    if (refused := _refused_adverse_record(record, jurisdiction, record_adverse_search)) is not None:
        return refused
    if (refused := _refused_log(record)) is not None:
        return refused
    try:
        I.prepare_out(out)
    except I.Refused as e:
        print(f"refusing to run: {e.reason}", file=sys.stderr)
        return e.code
    text_path, record_ = I.run_intake(path, out)
    I.write_record(out, record_)
    for line in I.summary_lines(record_):
        print(line)
    print(f"        intake record: {out / I.RECORD_NAME}\n")
    if text_path is None:
        return record_["exit_code"]
    annotate_src = None
    if write_back is not None:
        if record_["original"].get("detected_type") == "docx":
            annotate_src = path
        else:
            print("ANNOTATED COPY NOT WRITTEN: --annotate writes Word files only\n")
            record_["annotated"] = {"written": False, "reason": "--annotate writes Word files only"}
            I.write_record(out, record_)
    return await check(text_path, jurisdiction, court, record=record, record_ids=record_ids,
                       intake_record=record_, intake_out=out, record_adverse_search=record_adverse_search,
                       annotate_src=annotate_src, write_back=write_back)


def _write_back(src: Path, out: Path, verdict, opts: dict) -> dict:
    """Write OUT/<name>.annotated.docx and say what it holds. A refusal is printed and recorded;
    it never changes the check's exit code."""
    from beacon import annotate as AN
    from beacon import docx_annotate as DA
    from beacon import docx_text

    dest = out / f"{src.stem}.annotated.docx"
    report = out / f"{src.stem}.veriph-report.docx"
    block: dict = {
        "version": DA.VERSION,
        "comment_on": sorted(w for w, s in AN.FLAG_WORDS.items() if s in opts["comment_on"]),
        "color": opts["color"],
    }
    try:
        doc = docx_text.read_docx(src)
        plan = AN.plan(verdict, doc.text, first_paragraph=(doc.map[0]["start"], doc.map[0]["end"]),
                       comment_on=opts["comment_on"], colour=opts["color"],
                       label_lines=docx_text.label_lines(doc.counts), report_name=report.name,
                       doc_map=doc.map)
        plan.summary.required = True
        from datetime import UTC

        date = verdict.completed_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        result = DA.write_annotated(src, dest, text_sha256=verdict.claim_anchors.text_sha256,
                                    items=[*plan.items, plan.summary], date=date)
        written = result.comments_written - 1  # the summary is not an item
        # Check 8: every identified item is written, left out by the flag, or not placed.
        if written + plan.left_out + len(result.not_anchored) != len(plan.statuses):
            dest.unlink()
            raise DA.Refused("check 8 failed: the counts of items written, left out and not placed "
                             "do not add up to the items identified")
        # The report the comments point to. It is kept only if intake's reader reads it back;
        # otherwise the copy is removed too, so no comment names a report that is not there.
        from beacon import docx_report

        data = docx_report.build(verdict, plan, src_name=src.name, copy_name=dest.name,
                                 not_anchored=list(result.not_anchored))
        tmp = report.with_name(report.name + ".tmp")
        tmp.write_bytes(data)
        try:
            docx_text.read_docx(tmp)
        except (docx_text.Refused, docx_text.NotWord) as e:
            tmp.unlink()
            dest.unlink()
            raise DA.Refused(f"the report did not read back: {e.reason}") from None
        tmp.replace(report)
    except (DA.Refused, AN.AnnotateError, docx_text.Refused, docx_text.NotWord) as e:
        print(f"ANNOTATED COPY NOT WRITTEN: {e.reason}\n")
        return {**block, "written": False, "reason": e.reason}
    by_status = {s: plan.statuses.count(s) for s in AN.STATUS_ORDER if s in plan.statuses}
    print(f"annotated copy: {dest}")
    print(f"report: {report}")
    print(f"        {written} comments on {len(plan.statuses)} items identified; "
          f"{plan.left_out} left out by --comment-on; {len(result.not_anchored)} not placed")
    if result.uncoloured:
        print(f"        {len(result.uncoloured)} not colored (the text has a highlight or shading of its own)")
    print("        file the original, not this copy\n")
    return {
        **block, "written": True, "name": dest.name, "sha256": result.sha256,
        "items_identified": len(plan.statuses), "by_status": by_status, "comments_written": written,
        "left_out": plan.left_out, "not_placed": [list(x) for x in result.not_anchored],
        "uncolored": result.uncoloured, "unanchored": plan.unanchored,
        "report": report.name, "report_sha256": hashlib.sha256(report.read_bytes()).hexdigest(),
        "items": [{"number": e.number, "label": e.label, "kind": e.kind, "status": e.status,
                   "place": e.place, "start": e.start, "end": e.end,
                   "comment": ("not placed" if e.label in {x for x, _ in result.not_anchored}
                               else "written" if e.commented else "left out")}
                  for e in plan.entries],
    }


def _verifier():
    from beacon.verifier.choose import default_verifier

    # One function chooses: the local model when configured, else the cloud
    # model only when BEACON_CLOUD_MODEL asks for one, else no model.
    # A half-configured local model is named, never a reason to use the cloud.
    return default_verifier()


def _record_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--record", type=Path, help="write the portable verification record (Verification Record v2) to this new file; the run's audit log goes beside it, in a new file named with .audit.jsonl, not in ./veriph-ai-audit.jsonl. If BEACON_AUDIT_LOG is set, that log is used instead and must be empty or new")
    p.add_argument("--record-adverse-search", action="store_true", help="allow --record when an adverse search may run; the record then holds the search's queries and verdicts")
    p.add_argument("--filing", help="with --record: the filing, as it is titled (required)")
    p.add_argument("--caption", help="with --record: the case caption and number (required)")
    p.add_argument("--forum", help="with --record: the forum stated for binding-authority analysis (required)")


#: The names the command is installed under. Help and usage show the one the user typed.
COMMAND_NAMES = ("veriph-ai", "beacon-verify")


def _prog() -> str:
    """The command name for help and usage: the name typed, if it is one of ours.

    Anything else (``python -m beacon.cli``, a test runner, an in-process call)
    shows ``veriph-ai``.
    """
    typed = os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    typed = typed.removesuffix(".exe")
    return typed if typed in COMMAND_NAMES else COMMAND_NAMES[0]


def _store_refresh() -> int:
    """`veriph-ai store refresh`: rewrite the store's snapshot sidecar (ruling R3).

    The only command that writes in the store folder, and it writes only
    `beacon.snapshot.json`. The store itself is opened read-only to count its rows.
    """
    from beacon.groundtruth.local_store import SNAPSHOT_SIDECAR, snapshot_manifest

    try:
        path = resolve_store_path()
    except StoreInvalid as e:
        print(f"store refresh: refused: {e}", file=sys.stderr)
        return 2
    if path is None:
        print(
            "store refresh: no local store is set or found (BEACON_LOCAL_STORE, or the "
            "default location); nothing was written",
            file=sys.stderr,
        )
        return 2
    try:
        manifest = snapshot_manifest(path, recompute=True)
    except OSError as e:
        print(f"store refresh: could not write {path.parent / SNAPSHOT_SIDECAR}: {e}", file=sys.stderr)
        return 1
    print(f"store: {path}")
    print(f"snapshot {manifest['snapshot_id']} written to {path.parent / SNAPSHOT_SIDECAR}")
    return 0


def main(argv: list[str] | None = None) -> int:
    # UTF-8 on stdout and stderr before anything is printed (a no-op where they are UTF-8).
    from beacon.console import use_utf8

    use_utf8(sys.stdout, sys.stderr)
    parser = argparse.ArgumentParser(
        prog=_prog(),
        description="Independent verification for AI-generated legal work product",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check credentials and report what can run")
    token_command.add_parser(sub)

    check_parser = sub.add_parser("check", help="verify a document")
    check_parser.add_argument("file", type=Path)
    check_parser.add_argument(
        "--jurisdiction",
        help="CourtListener court id, e.g. scotus, ca9 — required for adverse authority",
    )
    check_parser.add_argument("--court", help="forum court, e.g. 'N.D. Cal.'")
    check_parser.add_argument(
        "--source-root",
        type=Path,
        action="append",
        dest="source_roots",
        default=None,
        metavar="DIR",
        help=(
            "a folder a declared source may be read from; repeatable. The "
            "checked file's own folder is always allowed. Nothing is fetched."
        ),
    )
    _record_args(check_parser)

    intake_parser = sub.add_parser(
        "intake",
        help="convert a filed PDF with the pinned converter, or read a Word .docx, record its hashes, then check it",
    )
    intake_parser.add_argument("file", type=Path)
    intake_parser.add_argument(
        "--out", type=Path, required=True,
        help="new or empty directory for text.txt and intake.json",
    )
    intake_parser.add_argument("--jurisdiction", help="as for check")
    intake_parser.add_argument("--court", help="as for check")
    intake_parser.add_argument(
        "--annotate", action="store_true",
        help="for a Word file: also write OUT/<name>.annotated.docx, a review copy with a comment on each "
             "citation and quotation; the original is never changed",
    )
    intake_parser.add_argument(
        "--comment-on", metavar="STATUSES",
        help="with --annotate: comment only on items with these statuses, separated by commas: flagged, "
             "mismatch, for-review, unverified, not-checked, verified, or all (the default)",
    )
    intake_parser.add_argument(
        "--no-color", action="store_true", help="with --annotate: write the comments without highlights",
    )
    _record_args(intake_parser)

    store_parser = sub.add_parser("store", help="manage the local store's snapshot sidecar")
    store_sub = store_parser.add_subparsers(dest="store_command", required=True)
    store_sub.add_parser(
        "refresh",
        help=(
            "count the local store's rows and rewrite beacon.snapshot.json beside it; "
            "on a full store this takes minutes. It writes nothing else"
        ),
    )

    args = parser.parse_args(argv)
    if args.command == "doctor":
        return asyncio.run(doctor())
    if args.command == "token":
        return token_command.run(args)
    if args.command == "store":
        return _store_refresh()
    ids = None
    if args.record is not None:
        missing = [f"--{k}" for k in ("filing", "caption", "forum") if not getattr(args, k)]
        if missing:
            # Never invented: the record names the filing as the person running it states it.
            parser.error(f"--record needs {', '.join(missing)}")
        ids = {"filing": args.filing, "caption": args.caption, "forum": args.forum}
    if args.command == "intake":
        write_back = None
        if args.annotate:
            from beacon.annotate import parse_comment_on

            try:
                write_back = {"comment_on": parse_comment_on(args.comment_on), "color": not args.no_color}
            except ValueError as e:
                parser.error(str(e))
        elif args.comment_on is not None or args.no_color:
            # Never silently ignored: a flag that would do nothing is a usage error.
            parser.error("--comment-on and --no-color need --annotate")
        return asyncio.run(intake(args.file, args.out, args.jurisdiction, args.court, args.record, ids,
                                  args.record_adverse_search, write_back=write_back))
    return asyncio.run(
        check(
            args.file,
            args.jurisdiction,
            args.court,
            record=args.record,
            record_ids=ids,
            source_roots=args.source_roots,
            record_adverse_search=args.record_adverse_search,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
