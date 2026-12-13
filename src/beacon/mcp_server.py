"""Beacon as an MCP server — the distribution surface.

Beacon is not a Word add-in and not an application. It is a gate that any agentic
pipeline can call before its output becomes a filing. Firms run several AI
tools at once; exposing verification over MCP means Beacon plugs into
whichever of them a firm actually uses, without a per-vendor integration and
without needing to know which one produced the text.

Five design rules, from the failure modes of the MCP ecosystem itself:

  CURATE. Eight tools, not one per internal check class: four verification
  tools, two record tools, one source list and one citation lookup. Every
  tool competes for the calling agent's context and attention, and the agent
  already carries thirty from other servers. The internal rule library stays
  behind these boundaries.

  DESCRIBE DEFENSIVELY. Tool descriptions are a tool-poisoning surface: a
  malicious neighbouring server can shadow an ambiguous description. Each one
  here states exactly what it does, what it does not do, and what its limits are
  — which also stops a calling agent from over-reading a verdict.

  RETURN THE VERDICT, NOT THE CORPUS. Responses carry findings, bases, and an
  audit id. They never carry an opinion's body or internal rule traces;
  lookup_citations returns the printed caption's two sides, each cut to 199
  characters. Every extra field is one prompt injection away from exfiltration.

  NO SAMPLING. These tools never request inference back through the calling
  client. That is the whole point — see verifier/base.py and
  tests/test_sampling_exclusion.py, which fails the build if this path ever
  acquires a sampling dependency.

  KEEP A CALL RECORD, NOT THE CALL. Every tool call that reaches a tool body
  writes one record: the time it started, the caller's identity, the tool's
  registered name, the verified token's scopes, the outcome (ok, refused or
  error), the duration in milliseconds, and counts (for lookup_citations, how
  many keys were requested and how many were not found). A record never holds
  an argument value, any part of a result, or any credential. A prune drops a
  record more than 30 days after its call started, by this host's clock. This
  server prunes only when it writes a later call record, not on a timer, so
  older records can stay; a prune that fails leaves them in place and may leave
  no trace. (This holds for one host with the log on a local file system.)

  What is NOT kept: a request refused with 401 or 403 never reaches a tool, so
  it is not recorded; a call whose arguments fail the tool's input schema, and
  a call that names a tool the server does not have, are refused by the SDK
  before the wrapper runs and are not recorded; and a call whose record fails
  to write goes unrecorded, except in the rare case `CallLog.write` names, where
  the whole record lands although the write failed. For a record failure that
  is an `Exception`, the wrapper still returns the tool's answer, or raises the
  tool's own exception, from which the SDK builds the caller's error result (in
  mcp 2.3.0; a cancelled call gets no answer), and one line naming the tool and
  the exception type goes to stderr when stderr can be written. When a tool
  raises an `Exception` other than `MCPError`, in mcp 2.3.0,
  the `mcp` SDK writes one log line, and a filter installed below rewrites that
  record in place before any handler sees it.
  The line names the tool and the exception's type — the tool's name, or
  `<unregistered>` when the caller named a tool this server does not have —
  and never holds the exception's text, its traceback, or an argument's value.
  A record from that logger that the filter does not recognise is kept as one
  fixed sentence that names neither.
  What is NOT covered, and is not changed by that filter: records from SDK
  loggers other than `mcp.server.mcpserver.server`, such as transport and
  dispatcher records.
  No call record, log line, stdout or stderr line this module writes holds a
  tool call's argument or result. (The lookup log, which `lookup_service`
  writes, holds `lookup_citations`' keys.)
"""

from __future__ import annotations

import functools
import inspect
import ipaddress
import logging
import os
import re
import sys
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Callable, Literal

import uvicorn
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import (
    DEFAULT_MAX_REQUEST_BODY_SIZE,
    TransportSecuritySettings,
)
from mcp.types import ToolAnnotations
from pydantic import Field
from pydantic.json_schema import WithJsonSchema

from beacon import legacy_names, user_settings
from beacon.call_log import CallLog
from beacon.lookup_service import _stderr_line
from beacon.mcp_auth import (
    RESERVED_KEY_ID,
    AuthConfig,
    JwtTokenVerifier,
    auth_config_from_env,
    is_loopback,
)
from beacon.statutes import load_default as load_statute_index
from beacon.coverage import render_statement as render_coverage
from beacon.gate import NOT_CHECKED_THIS_RELEASE, SubmissionGate, default_registry
from beacon.groundtruth.courtlistener import shipped_source
from beacon.provenance import AuditLog, EventType
from beacon.verification_record import for_review_line, status_reason
from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.schema import (
    CheckClass,
    check_label,
    DeclaredSourceText,
    FindingMode,
    Determination,
    MatterContext,
    MAX_DECLARED_SOURCES,
    QuoteNote,
    Severity,
    VerificationRequest,
    VerificationVerdict,
)
from beacon.verifier.base import Verifier
from beacon.verifier.choose import (
    call_models,
    close_call,
    default_verifier,
    model_statement,
    open_call,
)

# The SSE transport logs every response chunk at DEBUG (`sse_starlette.sse`).
# A chunk is the response body, and a result can quote the caller's arguments,
# so at DEBUG that logger put part of the input in the log on every call. Its
# level is pinned to INFO here, before anything builds an app, because a
# logger's own level stops DEBUG records even when the root logger is at DEBUG.
logging.getLogger("sse_starlette.sse").setLevel(logging.INFO)

# --------------------------------------------------------------------------
# The SDK's tool-error log line: the tool's name and the exception's TYPE,
# never its text and never its traceback
#
# In mcp 2.3.0, `MCPServer._handle_call_tool` logs a failed tool through
# `mcp.server.mcpserver.server`. For arguments that fail validation it logs
# `logger.info("Tool %r rejected arguments: %r", name, fields)`; for another
# `ToolError`, `logger.info("Tool %r failed: %r", name, str(exc))`; for
# `MCPError` and for a cancelled call, nothing. For any other `Exception` it
# logs `logger.exception(...)`, whose traceback carries the original exception
# and its text. An exception's text can quote an argument the caller sent, so
# a tool that reports `f"bad key {key}"` puts the key in the log. The filter
# below rewrites such a record in place: the record is KEPT (an operator must
# still see that tool `x` failed with `RuntimeError`), but its traceback
# fields are cleared and the exception's text is replaced with its type name.
#
# 🔐 Why it is shaped this way:
#   * It recognises a record by its TEMPLATE, its argument count and the kind
#     of every part it keeps, never by its rendered text: the rendered text is
#     exactly the part that can hold the caller's data.
#   * A record it does not recognise is handled FAIL CLOSED: it is kept, at its
#     level, with its message replaced by a fixed sentence and its arguments
#     dropped. The SDK may add a log line in a later release; that line must
#     not start leaking an argument because this filter did not know it.
#   * The tool name is kept only when this server has registered it; any other
#     name, including the caller's text on an unknown-tool call, becomes the
#     fixed text `<unregistered>`.
#   * The exception's type comes from the record itself: the "failed" record is
#     a deliberate `ToolError`, and the "unexpected" record carries `exc_info`
#     whose `__cause__` is the tool's own exception. No context variable is
#     needed, and none is read.
# --------------------------------------------------------------------------


class _ToolErrorLogFilter(logging.Filter):
    """Keep only the parts of an SDK tool-call record this filter has checked.

    The record is mutated in place and always kept: `filter` returns True for
    every record. A record is recognised only when its `msg` is exactly one of
    the three SDK templates, its `args` is a tuple with that template's exact
    number of arguments, and (for the rejected-arguments record) every field
    entry is a parameter name followed only by list indices. A name this server
    has not registered is
    replaced by `<unregistered>` and the record is still kept, so an operator
    sees that a call to an unknown tool failed. Any other record is replaced
    by a fixed sentence with no arguments, so no argument's text can reach the
    log by a path this filter does not know.
    """

    _REJECTED = "Tool %r rejected arguments: %r"
    _FAILED = "Tool %r failed: %r"
    _UNEXPECTED = "Tool %r raised an unexpected exception"
    _SUPPRESSED = (
        "unrecognised record from mcp.server.mcpserver.server suppressed"
    )
    _UNREGISTERED = "<unregistered>"
    #: A parameter name, then list indices only: `keys`, `keys.0`, `keys.0.12`.
    _FIELD_PATH = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[0-9]+)*$")
    #: The names this server has registered, added by `_CallRecordingServer`
    #: and removed when a tool is removed. Held on the class, not at module
    #: level, so the filter and the registration seam share one set.
    _REGISTERED: set[str] = set()

    @classmethod
    def _checked_name(cls, name: object) -> str:
        """`name` when this server registered it, else the fixed placeholder."""
        if isinstance(name, str) and name in cls._REGISTERED:
            return name
        return cls._UNREGISTERED

    @classmethod
    def _suppress(cls, record: logging.LogRecord) -> bool:
        record.msg = cls._SUPPRESSED
        record.args = ()
        return True

    def filter(self, record: logging.LogRecord) -> bool:
        # Read the type out of the exception chain before clearing it. An
        # unexpected tool failure is wrapped (`from exc`), so the cause is the
        # tool's own exception and names what actually went wrong.
        exc_name: str | None = None
        info = record.exc_info
        if isinstance(info, tuple) and info:
            exc = info[1] if len(info) > 1 else None
            cause = getattr(exc, "__cause__", None)
            if isinstance(cause, BaseException):
                exc_name = type(cause).__name__
            elif isinstance(exc, BaseException):
                exc_name = type(exc).__name__
        # A traceback never reaches a handler from this logger. `exc_text` is
        # a formatter's cache of the same traceback; `stack_info` is a stack,
        # not an exception, and an operator reads the type name instead.
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None

        args = record.args
        template = record.msg
        if not isinstance(args, tuple) or not isinstance(template, str):
            return self._suppress(record)
        if template == self._REJECTED and len(args) == 2:
            fields = args[1]
            if not isinstance(fields, list) or not all(
                isinstance(field, str) and self._FIELD_PATH.fullmatch(field)
                for field in fields
            ):
                return self._suppress(record)
            # Field names and list indices only, never a rejected value.
            record.msg = self._REJECTED
            record.args = (self._checked_name(args[0]), fields)
            return True
        if template == self._FAILED and len(args) == 2:
            # A "failed" record is a deliberate `ToolError` by construction.
            record.msg = "Tool %r failed: ToolError"
            record.args = (self._checked_name(args[0]),)
            return True
        if template == self._UNEXPECTED and len(args) == 1:
            record.msg = "Tool %r raised an unexpected exception: %s"
            record.args = (
                self._checked_name(args[0]),
                exc_name or "Exception",
            )
            return True
        return self._suppress(record)


_sdk_logger = logging.getLogger("mcp.server.mcpserver.server")
if not any(isinstance(existing, _ToolErrorLogFilter) for existing in _sdk_logger.filters):
    _sdk_logger.addFilter(_ToolErrorLogFilter())

INSTRUCTIONS = """\
veriph.ai independently verifies AI-generated legal work product before it is filed.

Call it as a gate: draft with whatever model you like, then verify before the
output becomes a filing, a production, or a record. veriph.ai does not draft, does
not research, and does not tell you what to argue.

What it is good for: catching a citation that does not exist, and controlling
adverse authority the brief failed to cite. This release does NOT check how a
brief states a cited case's holding: that check does not run, asks no model, and
is listed in checks_not_run.

Read verdicts literally. `blocked` means something must be fixed before filing.
`warning` frequently means veriph.ai could not verify something — an unverified
claim is not a passed claim. `ready_for_review` means the run completed and found
nothing wrong in what it checks, and some checks did not run. veriph.ai never
asserts that a document is correct; it reports what it checked, against what,
and what it found.
"""

# --------------------------------------------------------------------------
# The call record — ONE wrapper every registered tool passes through
#
# No tool body writes a record. The server's registration seam wraps every
# function added to it, so a tool registered later cannot skip recording
# silently; tests enumerate the tools the server lists rather than keeping a
# list of their own. The wrapper never sees the record it writes as part of
# the answer: a failed write that is an `Exception` never changes what the
# wrapper returns or raises (the tool's own answer or exception), and it is
# reported in one stderr line when stderr can be written.
# --------------------------------------------------------------------------

#: The identity every caller has over stdio when no verified token is present. This is
#: the same condition the authentication refusal calls "no verified caller identity".
#: A verified token's identity is `<iss>#<sub>`, or `<iss>#<client_id>` when
#: the token has no `sub`, and can never take this value.
STDIO_KEY_ID = "stdio-unauthenticated"

#: `BEACON_CALL_LOG`, read at each write. Its default is `legacy_names.call_log()`:
#: ./veriph-ai-call-log, or through 1.2 an existing ./beacon-call-log.
_CALL_LOG_ENV = "BEACON_CALL_LOG"

_call_log: CallLog | None = None
_call_log_path: str | None = None


def _get_call_log() -> CallLog:
    """The call log this process writes, for the path named at this write.

    `BEACON_CALL_LOG` is read at each write, not once. The environment is
    re-read on each call so a test (or a reconfiguration) that points it
    elsewhere gets the log it named rather than the first one this process
    built.
    """
    global _call_log, _call_log_path
    path = os.environ.get(_CALL_LOG_ENV, legacy_names.call_log())
    if _call_log is None or path != _call_log_path:
        _call_log = CallLog(path)
        _call_log_path = path
    return _call_log


@dataclass(frozen=True)
class _Caller:
    """Who is calling, from the request's verified token or the transport."""

    key_id: str | None
    scopes: tuple[str, ...]
    verified: bool


def _caller_identity() -> _Caller:
    """The caller's identity, the same rule `lookup_citations` enforces.

    - a verified token's subject, when there is one (`<iss>#<sub>`, or
      `<iss>#<client_id>` when the token has no `sub`);
    - with authentication configured and no verified token, `None`: the
      record's `key_id` is null, because the reserved transport identity means
      "authentication is off" and would mislead here. `lookup_citations`
      refuses this call before it uses the identity;
    - with no authentication configured and no verified token, over
      streamable-http `loopback-unauthenticated`, and on any other transport
      (so stdio, and before `main` has run) `stdio-unauthenticated`.

    Both reserved identities are unreachable from a token: the verifier yields
    `<issuer>#<sub>`, which carries a `#`, and refuses a key id equal to the
    loopback identity outright. `verified` says whether a token was present,
    which is what `lookup_citations` refuses on when auth is configured.
    """
    token = get_access_token()
    if token is not None and token.subject:
        scopes = tuple(sorted(str(scope) for scope in (token.scopes or [])))
        return _Caller(token.subject, scopes, True)
    if _AUTH is not None:
        return _Caller(None, (), False)
    key_id = (
        RESERVED_KEY_ID if _TRANSPORT == "streamable-http" else STDIO_KEY_ID
    )
    return _Caller(key_id, (), False)


def _outcome_of(result: object) -> str:
    """`refused` for the existing refusal convention, `ok` otherwise."""
    if isinstance(result, Mapping) and result.get("refused"):
        return "refused"
    return "ok"


def _counts_for(
    tool_name: str, fn: Callable[..., Any], args: tuple[Any, ...],
    kwargs: dict[str, Any], result: object,
) -> dict[str, int]:
    """The record's counts. Only `lookup_citations` has any; no content."""
    if tool_name != "lookup_citations":
        return {}
    keys = None
    try:
        bound = inspect.signature(fn).bind_partial(*args, **kwargs)
        keys = bound.arguments.get("keys")
    except (TypeError, ValueError):
        keys = kwargs.get("keys")
    requested = len(keys) if isinstance(keys, (list, tuple)) else 0
    not_found = 0
    if isinstance(result, Mapping):
        answers = result.get("answers")
        if isinstance(answers, list):
            not_found = sum(
                1 for answer in answers
                if isinstance(answer, Mapping) and answer.get("status") == "not_found"
            )
    return {"keys": requested, "not_found": not_found}


def _write_call_record(
    *, tool: str, at: datetime, started: float, caller: _Caller,
    outcome: str, counts: dict[str, int],
) -> None:
    """Write one record; never raise an `Exception`, never write to `sys.stdout`,
    never echo a value."""
    duration_ms = max(0, int((time.perf_counter() - started) * 1000))
    try:
        _get_call_log().write(
            at=at, key_id=caller.key_id, tool=tool, scopes=caller.scopes,
            outcome=outcome, duration_ms=duration_ms, counts=counts,
        )
    except Exception as exc:
        # At most one line (none when stderr cannot be written), naming the tool
        # and the exception's TYPE only: the exception's text can quote an
        # argument's value. The write to stderr is
        # itself guarded: a closed stderr (or a stream whose write raises) must
        # not replace the tool's answer or its own exception.
        _stderr_line(
            f"call record failed for tool {tool!r}: {type(exc).__name__}"
        )


def _start_call() -> tuple[datetime, float, _Caller]:
    """The call's start time, monotonic mark, and caller — before it runs."""
    started = time.perf_counter()
    try:
        at = _get_call_log().now()
    except Exception:
        # The log cannot even be built; the tool must still run, and the write
        # at the end tries again and reports its own failure, if any, as
        # `_write_call_record` does.
        at = datetime.now(UTC)
    return at, started, _caller_identity()


def _finish_call(
    tool_name: str, fn: Callable[..., Any], args: tuple[Any, ...],
    kwargs: dict[str, Any], result: Any, *, at: datetime, started: float,
    caller: _Caller,
) -> Any:
    """Record an answered/refused call, then hand the result back unchanged.

    When the outcome or the counts cannot be read from the result (an
    `Exception`), the result is still returned, no record is written, and one
    line goes to stderr when stderr can be written, naming the tool and the
    exception's type only.
    """
    try:
        outcome = _outcome_of(result)
        counts = (
            {} if outcome != "ok"
            else _counts_for(tool_name, fn, args, kwargs, result)
        )
    except Exception as exc:
        _stderr_line(
            f"call record failed for tool {tool_name!r}: {type(exc).__name__}"
        )
        return result
    _write_call_record(
        tool=tool_name, at=at, started=started, caller=caller,
        outcome=outcome, counts=counts,
    )
    return result


def _failed_call(*, tool: str, at: datetime, started: float, caller: _Caller) -> None:
    """Record a raising call. The caller re-raises the tool's own exception."""
    _write_call_record(
        tool=tool, at=at, started=started, caller=caller,
        outcome="error", counts={},
    )


def _recorded_call(fn: Callable[..., Any], tool_name: str) -> Callable[..., Any]:
    """`fn` with one call record written per invocation, in every outcome.

    A raising tool's record is written and the SAME exception is raised on; a
    record write that fails with an `Exception` is swallowed (reported on
    stderr when stderr can be written) and never replaces the tool's answer or
    its exception.
    """
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def recorded(*args: Any, **kwargs: Any) -> Any:
            at, started, caller = _start_call()
            try:
                result = await fn(*args, **kwargs)
            except BaseException:
                _failed_call(tool=tool_name, at=at, started=started, caller=caller)
                raise
            return _finish_call(
                tool_name, fn, args, kwargs, result,
                at=at, started=started, caller=caller,
            )

    else:

        @functools.wraps(fn)
        def recorded(*args: Any, **kwargs: Any) -> Any:
            at, started, caller = _start_call()
            try:
                result = fn(*args, **kwargs)
            except BaseException:
                _failed_call(tool=tool_name, at=at, started=started, caller=caller)
                raise
            return _finish_call(
                tool_name, fn, args, kwargs, result,
                at=at, started=started, caller=caller,
            )

    return recorded


class _CallRecordingServer(MCPServer):
    """An `MCPServer` whose every registered tool passes through the wrapper.

    Overriding the registration seam, rather than decorating each tool, is
    what makes a tool added later record too: it cannot be registered without
    passing through here. The same seam tells `_ToolErrorLogFilter` which tool
    names are real: a name is added when registration succeeds and removed
    when the tool is removed, so a name this server no longer has is logged as
    `<unregistered>`.
    """

    def add_tool(
        self,
        fn: Callable[..., Any],
        name: str | None = None,
        title: str | None = None,
        description: str | None = None,
        annotations: ToolAnnotations | None = None,
        icons: Any = None,
        meta: dict[str, Any] | None = None,
        structured_output: bool | None = None,
    ) -> Any:
        registered_name = name or fn.__name__
        result = super().add_tool(
            _recorded_call(fn, registered_name),
            name=name,
            title=title,
            description=description,
            annotations=annotations,
            icons=icons,
            meta=meta,
            structured_output=structured_output,
        )
        _ToolErrorLogFilter._REGISTERED.add(registered_name)
        return result

    def remove_tool(self, name: str) -> None:
        super().remove_tool(name)
        _ToolErrorLogFilter._REGISTERED.discard(name)


_mcp = _CallRecordingServer(
    name="veriph.ai",
    instructions=INSTRUCTIONS,
)

_READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)


# --------------------------------------------------------------------------
# Wiring
# --------------------------------------------------------------------------

_gate: SubmissionGate | None = None
_audit: AuditLog | None = None
#: Which store each built gate uses. Keyed by the gate object's id.
_grounding: dict[int, dict[str, Any]] = {}
#: Whether each built gate found no token (K3: re-read when a call needs one).
_built_without_token: dict[int, bool] = {}


def _audit_log_path() -> str:
    """`BEACON_AUDIT_LOG`, else `audit.jsonl` in the per-user data folder (W-TOKEN K7):
    Claude desktop's working folder is not known to be writable. The CLI's default,
    `./veriph-ai-audit.jsonl`, is unchanged."""
    env = os.environ.get("BEACON_AUDIT_LOG")
    if env:
        return env
    path = user_settings.mcp_audit_default()
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def build_gate(
    *,
    verifier: Verifier | None = None,
    audit_path: str | None = None,
) -> tuple[SubmissionGate, AuditLog]:
    audit = AuditLog(audit_path or _audit_log_path())
    # Store build: the local store when one is present (authoritative), else the
    # API alone. A named or found store that is not usable raises StoreInvalid here,
    # before anything runs; it is never created and never swapped for the API.
    found = user_settings.resolve_token()
    ground_truth, grounding = shipped_source(api_token=found.value)
    gate = SubmissionGate(
        registry=default_registry(),
        ground_truth=ground_truth,
        verifier=verifier or default_verifier(),
        audit=audit,
        statutes=load_statute_index(),
    )
    _grounding[id(gate)] = grounding
    _built_without_token[id(gate)] = found.value is None
    return gate, audit


def grounding_of(gate: SubmissionGate) -> dict[str, Any]:
    """Which store `gate` resolves citations against, as `shipped_source` stated it."""
    return _grounding.get(id(gate), {"store": "unknown", "mode": "unknown",
                                     "statement": "store: not recorded for this gate"})


def _get_gate() -> SubmissionGate:
    global _gate, _audit
    if _gate is not None and _built_without_token.get(id(_gate)) and user_settings.resolve_token().value:
        # Built with no token, and one is found now (`veriph-ai token` run after the
        # server started): rebuild, so the user need not restart Claude desktop (K3).
        # The audit log stays the same file.
        _gate, _audit = build_gate(audit_path=str(_audit.path) if _audit is not None else None)
    if _gate is None:
        _gate, _audit = build_gate()
    return _gate


def _get_audit() -> AuditLog:
    if _audit is None:
        _get_gate()
    assert _audit is not None
    return _audit


# --------------------------------------------------------------------------
# Response shaping — verdict and reasoning only, never retrieved source text
# --------------------------------------------------------------------------


#: provenance.py's own statement of what the chain is NOT, carried on every
#: response so a reader who never opened the tool description still gets it.
CHAIN_NOTICE = (
    "The hash chain detects accidental corruption, reordering, mid-chain deletion, "
    "and edits made without re-running veriph.ai's own hashing. It is an unkeyed "
    "SHA-256 chain: it does NOT defend against the log's own writer or any party "
    "with write access to the file, and nothing commits to its length or tip. Do "
    "not present it as proof the log was not altered by its custodian."
)


def _chain_block(verdict: VerificationVerdict, audit: AuditLog | None) -> dict[str, Any]:
    """The record's provenance constituents, inline. `chain_intact` and
    `chain_breaks` are for the whole audit log file, not only this verdict's events.

    🔑 The requirement is that every call emits the portable record. The full
    record cannot be rendered here — `render_verification_record` needs a
    filing name, caption and forum the caller never supplies — so its
    constituents travel instead: the chain tip and length for this verdict's
    own correlation, whether the chain verifies, and the notice above. A caller
    who wants the events still has `get_verification_audit`; a caller who never
    knew to ask now holds the tip to check it against.
    """
    if audit is None:
        return {"available": False, "reason": "no audit handle supplied to the renderer"}
    anchor = next((r for r in audit if r.event_id == verdict.audit_event_id), None)
    if anchor is None:
        return {"available": False, "reason": f"no audit record with event id {verdict.audit_event_id!r}"}
    trail = audit.records_for(anchor.correlation_id)
    breaks = audit.verify_chain()
    return {
        "available": True,
        "correlation_id": anchor.correlation_id,
        "content_digest": anchor.content_digest,
        "chain_length": len(trail),
        "chain_tip": trail[-1].record_hash if trail else None,
        "chain_intact": not breaks,
        "chain_breaks": [{"index": b.index, "reason": b.reason} for b in breaks],
        "notice": CHAIN_NOTICE,
    }


def _render(verdict: VerificationVerdict, audit: AuditLog | None = None) -> dict[str, Any]:
    def finding_view(f) -> dict[str, Any]:
        # 🔴 The response is a renderer too. A FLAG-mode VERIFIED must not
        # arrive as "verified": it arrives as "not_flagged", with the mode and
        # the schema value beneath it, so a program reading `determination`
        # cannot mistake a model's pass for a decided one.
        shown = str(f.determination)
        if f.mode is FindingMode.FLAG and f.determination is Determination.VERIFIED:
            shown = "not_flagged"
        if f.is_for_review:
            # A model marked it worth a second look. Not a finding of error,
            # so it never arrives as "flagged"; the schema value sits beneath.
            shown = "for_review"
        view: dict[str, Any] = {
            "check": str(f.check),
            "determination": shown,
            "mode": str(f.mode),
            "summary": f.summary,
            "basis": f.basis,
        }
        if shown != str(f.determination):
            view["schema_determination"] = str(f.determination)
        if f.severity:
            view["severity"] = str(f.severity)
        if f.reached is not None:
            # False = UNREACHED (the source could not supply what the check
            # needs); True = compared against the source and not confirmed.
            view["reached"] = f.reached
        if f.not_in_corpus:
            # Looked up and not in the corpus: how a made-up citation looks.
            view["not_in_corpus"] = True
        if f.claim_id:
            view["claim_id"] = f.claim_id
        if f.attribution is not None:
            # The caller sees the speaker the document named and the outcome,
            # not only the finding's summary. Only attribution findings carry
            # one, so no other finding's shape changes.
            attribution = f.attribution
            view["attribution"] = {
                "speaker": attribution.speaker,
                "outcome": (
                    None if attribution.outcome is None else str(attribution.outcome)
                ),
                "form_claimed": (
                    None
                    if attribution.form_claimed is None
                    else str(attribution.form_claimed)
                ),
                "form_supported": (
                    None
                    if attribution.form_supported is None
                    else str(attribution.form_supported)
                ),
                "source_kind": (
                    None
                    if attribution.source_kind is None
                    else str(attribution.source_kind)
                ),
            }
        if f.checked_against:
            view["checked_against"] = [
                {
                    "citation": a.citation,
                    "case_name": a.case_name,
                    "court": a.court,
                    "year": a.year,
                    "source_uri": a.source_uri,
                }
                for a in f.checked_against
            ]
        return view

    ordered = sorted(
        verdict.findings,
        key=lambda f: (
            0 if f.determination is Determination.FLAGGED and not f.is_for_review else
            1 if f.determination is Determination.UNVERIFIED else
            2 if f.is_for_review else 3
        ),
    )

    # Rule 1: skipped checks belong ABOVE the findings, not among them.
    #
    # ⚠️ MCP's no-key degradation was quieter than the CLI's — the CLI prints a
    # stderr banner naming what will not run, while MCP emitted UNVERIFIED
    # findings mixed into the list. An agent reading `findings` sees them; an
    # agent reading `summary` and `status` does not, and that is the shape a
    # skipped check must never have. The behaviour itself is correct
    # (fail-closed); it was the placement that hid it.
    #
    # 🔑 READ FROM THE VERDICT, NEVER INFERRED. The gate records a check that
    # did not run — skipped by release scope, a missing key, a missing
    # implementation, an error, or the check's own whole-run refusal — in
    # `VerificationVerdict.checks_not_run` at the moment it skips it. The
    # previous inference (run-level plus UNVERIFIED, minus checks that produced
    # claim-level findings) was a proxy for that property and it failed in both
    # directions: a statutes-only filing reported the citation check as not
    # run, while a check disclosing PARTIAL coverage could be read as absent.
    not_run = sorted({str(c) for c in verdict.checks_not_run})

    return {
        "status": str(verdict.status),
        "summary": _summarise(verdict),
        # This is the same reason line the CLI and the record carry.
        "status_reason": status_reason(verdict),
        # Printed beside the status on every call, because the status
        # reports accusations only and these would otherwise be invisible to
        # a caller that reads `status` alone.
        "for_review": len(verdict.for_review),
        # Every call, including 0, so an absent note is never read as "no quotation
        # marks were omitted".
        "quote_notes_not_placed": sum(
            1 for f in verdict.findings if f.quote_note is QuoteNote.MARKS_NOT_PLACED
        ),
        "checks_not_run": not_run,
        "not_run_notice": (
            "These checks did not run, in whole or in part. Nothing in the findings "
            "shows that they pass: "
            + ", ".join(check_label(CheckClass(c)) for c in not_run)
            + "."
            if not_run
            else None
        ),
        "findings": [finding_view(f) for f in ordered],
        "conflict_log": [
            {
                "proposition": c.proposition,
                "conflicting_authorities": [a.citation for a in c.conflicting_authorities],
                "treated_as_controlling": (
                    c.treated_as_controlling.citation if c.treated_as_controlling else None
                ),
                "basis": c.basis,
                "unresolved": c.unresolved,
            }
            for c in verdict.conflict_log
        ],
        "audit_event_id": verdict.audit_event_id,
        # ⭐ The record's other two constituents, on EVERY call rather than on
        # request: the coverage statement in full — every row, limitations
        # first, as coverage.py insists — and the provenance block for this
        # verdict. A caller never has to know to ask.
        "coverage_statement": render_coverage(),
        "provenance": _chain_block(verdict, audit),
    }


def _summarise(verdict: VerificationVerdict) -> str:
    """The answer's first line: what was found, in the order a reader needs it.

    Every count says what it counts. A finding is not a claim: a
    document-level or run-level row has no claim, so the parts say "finding(s)"
    and the checks that did not run are reported apart from the findings, never
    as one more unverified claim. A model's judgment is never counted as
    verified: only DECIDE-mode verifications are in the verified part, and a
    FLAG-mode row is reported as model-judged only when its determination is
    VERIFIED, VERIFIED_WITH_MISMATCH or FLAGGED.
    """
    blocking = len(verdict.blocking)
    warning = sum(
        1 for f in verdict.findings
        if f.severity is Severity.WARNING
        and f.determination in (
            Determination.FLAGGED, Determination.VERIFIED_WITH_MISMATCH,
        )
    )
    # An UNVERIFIED row the gate wrote for a check that did not run is reported
    # in the not-run part below, not as one more unverified finding.
    unverified = sum(
        1 for f in verdict.findings
        if f.determination is Determination.UNVERIFIED
        and f.check not in verdict.checks_not_run
    )
    # Only DECIDED verifications count as verified; a model's pass is reported
    # as judged, apart, so a judged pass never inflates the verified count.
    verified = len(verdict.decided_verified)
    judged = sum(
        1 for f in verdict.findings
        if f.mode is FindingMode.FLAG
        and f.determination in (
            Determination.VERIFIED,
            Determination.VERIFIED_WITH_MISMATCH,
            Determination.FLAGGED,
        )
    )
    parts = []
    if blocking:
        parts.append(f"{blocking} blocking issue(s) — do not file without resolving")
    if warning:
        parts.append(f"{warning} warning(s) to read before filing")
    if unverified:
        parts.append(f"{unverified} finding(s) could NOT be verified (not the same as passed)")
    if verified:
        parts.append(f"{verified} finding(s) verified against retrieved authority")
    if judged:
        parts.append(f"{judged} finding(s) model-judged (flag only — not verified)")
    if verdict.for_review:
        parts.append(for_review_line(verdict))
    if not parts:
        parts.append(
            "no verifiable claims were found in the supplied text"
            if verdict.citations_extracted == 0
            else "nothing in the supplied text was verified"
        )
    # Sorted by the check's value, exactly as the answer's `checks_not_run`
    # field is, and named by the label a person reads.
    not_run = sorted({str(c) for c in verdict.checks_not_run})
    if not_run:
        labels = ", ".join(check_label(CheckClass(c)) for c in not_run)
        parts.append(f"{len(not_run)} check(s) not run: {labels}")
    return "; ".join(parts)


#: The three cases, named in full, in which a query the model composed and
#: the check sent to the source nevertheless leaves no row in the record —
#: shared by the egress note and the record text so the two cannot drift.
#: Read off `checks/adverse_authority.py`: the per-court search loop re-raises
#: `GroundTruthUnavailable` when every court failed, any other exception (a
#: reply that is not JSON, a result the parser cannot read) escapes the check
#: entirely, and `_contrary_query` returns None both when the model composed
#: nothing and when its answer failed the 3-to-400-character validation.
_NO_ROW_CASES = (
    "a query whose every binding court's search failed; "
    "a search that failed another way, such as a reply that did not "
    "parse, which also leaves every later position unsearched; and "
    "a position whose query the model never composed, or whose composed "
    "query the check rejected"
)


#: What leaves the machine when adverse-authority analysis runs, stated once
#: so the three whole-document tools cannot drift. Every limit here is read
#: off `checks/adverse_authority.py` — literally: the three numbers are the
#: check's own class attributes, so the text cannot fall silent behind a
#: changed default. `_contrary_query` sends the position text alone
#: (`_position_text` — the draft's own sentence, verbatim);
#: `_classify` asks its two questions per candidate, but only after the
#: candidate has yielded usable opinion text — a candidate without one returns
#: from `_classify` before any model call. Each judgment call carries the
#: position again, the forum court, and the opinion text cut at
#: `max_source_chars`, with the candidate's year and the ground truth's own
#: "What this text is" provenance line — each added only when the source
#: supplies it, which is why the sentence says so. And the candidate's case
#: name travels with its citation in the `resolve` that fetches that text
#: (`asserted_name`), as the draft's own name for a cited case travels in the
#: quotation and citation-date checks' resolves. The closing sentence carries
#: the no-row exceptions with it: a query whose every binding court's search
#: failed, a search that failed on a parsing or other non-HTTP error, and one
#: the model never composed or the check rejected, are the paths that reach
#: the audit without a query row.
_EGRESS_NOTE = (
    "What leaves the machine: when adverse-authority analysis runs, the "
    "draft's positions are sent to the configured model (the Anthropic API, "
    "the OpenAI API, or a local model), where a model "
    "composes search queries — one call per selected position, at most "
    f"{AdverseAuthorityOmissionCheck.max_positions} positions per draft. "
    "A position is the draft's own sentence, sent verbatim, not a "
    "summary: the sentence that states the proposition a citation "
    "supports, which can be the sentence before the citation. The "
    "composed search queries are sent to the CourtListener API — always, "
    "even when a local CourtListener store is installed. The model is "
    "then asked, in two further calls per candidate (a candidate with no "
    "usable opinion text, or whose text cannot support a judgment, is "
    "never asked; at most "
    f"{AdverseAuthorityOmissionCheck.max_candidates_per_position} "
    "candidate authorities per position), whether the candidate's court "
    "binds the forum and whether the candidate holds against the "
    "position; each of those calls receives the position again, the "
    "forum court — or the jurisdiction when no court is given — and the "
    "candidate's opinion text, up to its first "
    f"{AdverseAuthorityOmissionCheck.max_source_chars:,} characters, "
    "with the case name, the citation, the court and the source, the "
    "year when the source gives one, and the ground truth's own line "
    "saying what the retrieved text is, when the source gives one. The "
    "candidate's case name also travels with its citation when its "
    "opinion text is fetched from the source. Citations go to the "
    "CourtListener API unless a local CourtListener store is installed. "
    "The draft's own name for a cited case goes to CourtListener with its "
    "citation, as the citation does, when the quotation check and the "
    "citation-date check resolve it; the citation-existence check sends "
    "the citation alone. The forum court is sent to the model but is not "
    "kept in the audit record. The composed search queries are kept in "
    "the audit record — except in three cases: " + _NO_ROW_CASES + "."
)


#: The grounding sources this layer can be pointed at, by DECLARED name. The
#: record names the source consulted and never carries free text for it.
#: Today exactly one; a second entry is what makes the interface real.
_SOURCES: dict[str, Any] = {"courtlistener": lambda: _get_gate()}
DEFAULT_SOURCE = "courtlistener"

#: What the FIRST source can do, read off the CourtListener adapter — the bar a
#: second source must clear.
_SOURCE_PROPERTIES: dict[str, dict[str, Any]] = {
    "courtlistener": {
        "resolves_identifiers": "a citation to a decision; ambiguity DECLARED (every claimant listed, never a silent pick); absence is ABSTAIN, never NOT_FOUND",
        "returns_text": True,
        "returns_dates": "three, named: the opinion's Decided line, date_filed, and the key year — the check reads them in that order",
        "declares_coverage_gaps": "yes — Westlaw/Lexis-only identifiers and series it does not hold are reported as a coverage gap, not as absence",
    }
}


def _refuse_source(name: str) -> dict[str, Any]:
    return {
        "refused": True,
        "reason": f"unknown grounding source {name!r} — the record names the source consulted and it must be a declared one",
        "grounding_sources": sorted(_SOURCES),
    }


# --------------------------------------------------------------------------
# Caller-supplied sources
#
# The agent that read the source hands its text in; the server never opens a
# path, never fetches a URL and never reads a frontmatter. The argument is Any
# at run time so the framework cannot reject it and cannot quote it back; the
# checks below refuse it by hand, before the gate runs, and each refusal is
# recorded.
# --------------------------------------------------------------------------

#: The advertised shape of `sources`. No `maxItems` and no `maxLength`: the
#: limits are enforced by `_sources_refusal` and stated in the description.
_SOURCES_SCHEMA: dict[str, Any] = {
    "anyOf": [
        {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ref": {"type": "string"},
                    "text": {"type": ["string", "null"]},
                },
                "required": ["ref"],
                "additionalProperties": False,
            },
        },
        {"type": "null"},
    ]
}

#: Limits on one call's declared sources, in characters (`len` of the `str`),
#: not bytes. Chosen, not measured.
MAX_SOURCE_REF_CHARS = 2048
MAX_SOURCE_TEXT_CHARS = 5_000_000
MAX_SOURCES_TOTAL_CHARS = 20_000_000
#: The longest `text` the three verify tools accept, in characters, on every
#: transport. A longer text is refused before any check runs and before the audit
#: file is opened. Chosen, not measured.
MAX_TEXT_CHARS = 5_000_000


def _text_refusal(text: str) -> dict[str, Any] | None:
    """The refusal for a `text` over `MAX_TEXT_CHARS`, or None."""
    if len(text) > MAX_TEXT_CHARS:
        return {
            "refused": True,
            "reason": f"the text is longer than {MAX_TEXT_CHARS} characters",
        }
    return None

#: The transport's request body limit, read off the SDK so the description
#: cannot fall silent behind a changed default. The limit itself is not
#: changed here: `streamable_http_app` keeps the SDK's.
HTTP_REQUEST_BODY_LIMIT = DEFAULT_MAX_REQUEST_BODY_SIZE

_SOURCES_DESCRIPTION = (
    "Each entry is one source the document declares: `ref` as the document "
    "wrote it, and `text`, the source's plain text as the caller read it, or "
    "null when the caller could not read it. The server compares quotations "
    "against `text` only: it does not read or fetch `ref`, and it does not "
    "check that `text` is what `ref` names. Omitted or null means no "
    "attribution check; an empty list means the document declares no "
    "sources. "
    f"Limits: at most {MAX_DECLARED_SOURCES} entries; a `ref` of at most "
    f"{MAX_SOURCE_REF_CHARS} characters; a `text` of at most "
    f"{MAX_SOURCE_TEXT_CHARS} characters; and at most "
    f"{MAX_SOURCES_TOTAL_CHARS} characters of `text` in all. "
    f"Over HTTP a request larger than {HTTP_REQUEST_BODY_LIMIT} bytes is "
    "refused by the transport before any tool runs, and nothing is recorded; "
    "the limits above apply to what reaches the tool. "
    "The check decides only for a `ref` that names its kind, in the manifest "
    "entry form `<name> (kind: <kind>)`, such as `minutes.md (kind: article)`; "
    "a `ref` without a kind is accepted, and its quotations are reported "
    "unverified."
)

#: What attribution checking is and is not, in both tools that take sources.
_ATTRIBUTION_NOTE = (
    "In this release the attribution check is switched off by default. "
    "veriph.ai accepts sources, applies the limits stated for them, and "
    "records each source's SHA-256 digest, never its text. It compares no "
    "quotation with them, sends their text to no model and no API, and "
    "returns one finding that says the check did not run. The description "
    "of `sources` describes the check as it runs when it is switched on."
)


def _source_entry_refusal(entry: Any) -> tuple[str, str] | None:
    """The first refusal that applies to one entry, or None."""
    if (
        not isinstance(entry, dict)
        or any(key not in {"ref", "text"} for key in entry)
        or "ref" not in entry
        or not isinstance(entry["ref"], str)
        or not (entry.get("text") is None or isinstance(entry.get("text"), str))
    ):
        return "malformed_source", "a declared source is malformed"
    ref = entry["ref"]
    text = entry.get("text")
    if len(ref) > MAX_SOURCE_REF_CHARS:
        return "ref_too_long", (
            "a declared source's ref is longer than "
            f"{MAX_SOURCE_REF_CHARS} characters"
        )
    if not ref.strip():
        return "empty_ref", "a declared source has an empty ref"
    if text is not None and len(text) > MAX_SOURCE_TEXT_CHARS:
        return "text_too_long", (
            "a declared source's text is longer than "
            f"{MAX_SOURCE_TEXT_CHARS} characters"
        )
    try:
        ref.encode("utf-8")
        if text is not None:
            text.encode("utf-8")
    except UnicodeEncodeError:
        return "not_utf8", "a declared source is not valid UTF-8 text"
    return None


def _sources_refusal(sources: Any) -> tuple[str, str] | None:
    """The first refusal that applies, as `(code, reason)`, or None.

    Checks run in this order: the list check, the count, then each entry
    in list order (shape, ref length, empty ref, text length, encoding), then
    the total. The length checks come before any check that reads a whole
    string, and nothing here copies or echoes one.
    """
    if not isinstance(sources, list):
        return "sources_not_a_list", "sources must be a list of {ref, text} objects"
    if len(sources) > MAX_DECLARED_SOURCES:
        return (
            "too_many_sources",
            f"more than {MAX_DECLARED_SOURCES} declared sources",
        )
    total = 0
    for entry in sources:
        refusal = _source_entry_refusal(entry)
        if refusal is not None:
            return refusal
        text = entry.get("text")
        if text is not None:
            total += len(text)
    if total > MAX_SOURCES_TOTAL_CHARS:
        return "sources_too_long", (
            "the declared sources' text is longer than "
            f"{MAX_SOURCES_TOTAL_CHARS} characters in all"
        )
    return None


def _refuse_sources(tool: str, code: str, reason: str) -> dict[str, Any]:
    """Refuse a call, on the record when it can be written: the tool and the code only.

    The event goes to the open audit log, or to a log on the path `build_gate`
    would use, without building the gate: a store that cannot be opened must
    not turn the refusal into an error. When the log cannot be opened or
    appended to (an `Exception`), the refusal is returned all the same, and one
    line goes to stderr when stderr can be written, naming the tool and the
    exception's type only.
    """
    try:
        audit = _audit
        if audit is None:
            audit = AuditLog(_audit_log_path())
        audit.append(
            EventType.REQUEST_REFUSED,
            correlation_id=str(uuid.uuid4()),
            payload={"tool": tool, "refusal": code},
        )
    except Exception as exc:
        _stderr_line(
            f"refusal not recorded for tool {tool!r}: {type(exc).__name__}"
        )
    return {"refused": True, "reason": reason}


async def _run(
    text: str,
    jurisdiction: str | None,
    court: str | None,
    checks: list[CheckClass] | None,
    grounding_source: str = DEFAULT_SOURCE,
    *,
    declared_sources: list[DeclaredSourceText] | None = None,
) -> dict[str, Any]:
    if grounding_source not in _SOURCES:
        return _refuse_source(grounding_source)
    gate = _SOURCES[grounding_source]()
    # Which model this gate uses, and which ids answered during this call
    # (`open_call` below; `choose.call_models` gives the ids noted inside one call).
    # The gate's own verifier is used; never a second one built here.
    verifier = getattr(gate, "_verifier", None)
    request = VerificationRequest(
        output_text=text,
        context=MatterContext(jurisdiction=jurisdiction, court=court),
        checks=checks,
        declared_sources=declared_sources,
    )
    # The models that answered are noted per call, in a context variable, so two
    # calls at the same time through one gate each name only their own.
    seen, token = open_call()
    try:
        verdict = await gate.verify(request)
    finally:
        close_call(token)
    out = _render(verdict, _get_audit())
    # ⭐ The record always names the source it consulted — declared, never free text.
    out["grounding_source"] = grounding_source
    # Which store this run used, every call.
    out["grounding"] = grounding_of(gate)
    out["model"] = {
        **model_statement(verifier),
        "answered_by": call_models(seen),
    }
    return out


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------


@_mcp.tool(
    name="verify_filing",
    title="Verify a filing before submission",
    annotations=_READ_ONLY,
    description=(
        "Run veriph.ai's verification gate over a draft brief, motion, or memo "
        "before it is filed. What each check does, and its limit:\n"
        "- Cited cases are checked for existence against CourtListener, a free "
        "public corpus whose coverage of state trial courts and very recent "
        "opinions is incomplete; an unresolved citation is therefore strong but "
        "not conclusive evidence of fabrication.\n"
        "- U.S.C. and C.F.R. sections are checked for existence only, and only "
        "when a statute index is installed. Their text is never compared with "
        "the draft, and other codes and rules are not examined.\n"
        "- veriph.ai does NOT check whether the draft states a cited case's holding "
        "correctly in this release: the holding check does not run, and no model "
        "is asked. It is listed in checks_not_run on every call.\n"
        "- Controlling adverse authority is searched only when a jurisdiction "
        "is supplied and a model API key is configured, and the search is "
        "bounded by search recall.\n\n"
        "Returns a status of passed, passed_bounded, warning, blocked, "
        "nothing_verified (no claim could be examined at all), not_flagged "
        "(a model judged and flagged nothing, so nothing was decided), or "
        "ready_for_review, plus a "
        "finding for each issue with the authority it was checked against and "
        "the reasoning behind the determination. In this release a call that "
        "finds nothing wrong reads ready_for_review at best, never passed: the "
        "run completed and found nothing wrong in what it checks, but the holding "
        "check does not run, and a check that did not run is never a pass. "
        "Holdings must be confirmed before relying on the citations.\n\n"
        + _ATTRIBUTION_NOTE + "\n\n"
        + _EGRESS_NOTE + "\n\n"
        "Read the result literally. 'warning' commonly means veriph.ai could not "
        "verify a claim — an unverified claim has not been checked, and must not "
        "be reported to the user as verified. veriph.ai never certifies that a "
        "document is correct; it reports what it checked and what it found. "
        "Supply the controlling jurisdiction: without it, adverse-authority "
        "analysis cannot determine what binds the forum and will be skipped."
    ),
)
async def verify_filing(
    text: Annotated[str, Field(description="Full text of the draft under review")],
    jurisdiction: Annotated[
        str | None,
        Field(
            description=(
                "Controlling jurisdiction as a CourtListener court id, e.g. 'scotus', "
                "'ca9', 'cand'. Required for adverse-authority analysis."
            )
        ),
    ] = None,
    court: Annotated[
        str | None, Field(description="Forum court, e.g. 'N.D. Cal.'")
    ] = None,
    sources: Annotated[
        Any,
        WithJsonSchema(_SOURCES_SCHEMA),
        Field(description=_SOURCES_DESCRIPTION),
    ] = None,
) -> dict[str, Any]:
    refused = _text_refusal(text)
    if refused is not None:
        return refused
    if sources is None:
        return await _run(text, jurisdiction, court, checks=None)
    refusal = _sources_refusal(sources)
    if refusal is not None:
        code, reason = refusal
        return _refuse_sources("verify_filing", code, reason)
    return await _run(
        text,
        jurisdiction,
        court,
        checks=None,
        declared_sources=[
            DeclaredSourceText(ref=entry["ref"], text=entry.get("text"))
            for entry in sources
        ],
    )


@_mcp.tool(
    name="verify_citations",
    title="Verify that citations exist",
    annotations=_READ_ONLY,
    description=(
        "Check the citations in a passage: that each cited case actually exists. "
        "This release does NOT check whether the passage states a case's holding "
        "correctly; that check is listed in checks_not_run on every call, and no "
        "model is asked.\n\n"
        "Existence is resolved against CourtListener, a free public corpus whose "
        "coverage of state trial courts and very recent opinions is incomplete — "
        "so an unresolved citation is strong but not conclusive evidence of "
        "fabrication.\n\n"
        "What leaves the machine: each case citation is sent alone to the "
        "CourtListener API unless a local CourtListener store is installed. "
        "Statutory citations are not sent; they are checked against a statute "
        "index on this machine when one is installed. No model is asked and no "
        "search query is composed. Two scans also run on the passage on this "
        "machine and can return a blocking finding: the embedded-instruction scan "
        "and the reporter-series check.\n\n"
        "Cheaper and narrower than verify_filing. Use it mid-draft; use "
        "verify_filing before actually submitting."
    ),
)
async def verify_citations(
    text: Annotated[str, Field(description="Passage containing citations to check")],
    jurisdiction: Annotated[str | None, Field(description="CourtListener court id")] = None,
) -> dict[str, Any]:
    refused = _text_refusal(text)
    if refused is not None:
        return refused
    return await _run(
        text,
        jurisdiction,
        None,
        checks=[CheckClass.CITATION_EXISTENCE, CheckClass.HOLDING_MISREPRESENTATION],
    )


@_mcp.tool(
    name="verify_adverse_authority",
    title="Find controlling adverse authority the draft failed to cite",
    annotations=_READ_ONLY,
    description=(
        "Search the controlling jurisdiction for binding authority that cuts "
        "against the positions this draft advances and that the draft does not "
        "cite.\n\n"
        "Model Rule 3.3(a)(2) provides that a lawyer shall not knowingly fail "
        "to disclose to the tribunal legal authority in the controlling "
        "jurisdiction known to the lawyer to be directly adverse to the position "
        "of the client and not disclosed by opposing counsel. The duty is "
        "conditional: the lawyer must act knowingly, the authority must be "
        "known to the lawyer, and it must not have been disclosed by opposing "
        "counsel. This tool can surface a candidate for that authority, but it "
        "cannot establish what the lawyer knew, and it does not decide that the "
        "rule was broken.\n\n"
        + _EGRESS_NOTE + "\n\n"
        "Requires a jurisdiction: whether authority binds depends on which court "
        "is hearing the matter. The search runs only when a model API key is "
        "configured; otherwise the check does not run, and it is listed in "
        "checks_not_run.\n\n"
        "Understand what a clean result means. veriph.ai reports 'no binding adverse "
        "authority found among the candidates examined' — bounded by search "
        "recall. It is not a proof that none exists, and must not be relayed as "
        "one. Every flagged authority is a candidate for attorney review, not a "
        "final determination that the case is controlling and adverse."
    ),
)
async def verify_adverse_authority(
    text: Annotated[str, Field(description="Draft whose legal positions should be tested")],
    jurisdiction: Annotated[
        str,
        Field(
            description=(
                "Controlling jurisdiction as a CourtListener court id, e.g. 'scotus', "
                "'ca9'. Required — binding authority is jurisdiction-relative."
            )
        ),
    ],
    court: Annotated[str | None, Field(description="Forum court")] = None,
) -> dict[str, Any]:
    refused = _text_refusal(text)
    if refused is not None:
        return refused
    return await _run(
        text, jurisdiction, court, checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION]
    )


#: What `_record_impl` returns, enumerated in full, because a lawyer decides
#: from this text whether a record can be shared: no "among others", no "the
#: list is not complete". Every clause is pinned to a writer: the request row
#: is `gate.py`'s VERIFICATION_REQUESTED
#: payload; the per-check status rows are its CHECK_EXECUTED rows and the
#: VERIFICATION_FAILED independence row; the citation rows are
#: `record_ground_truth` calls in `checks/citation_existence.py`,
#: `checks/citation_date.py` and
#: `checks/quote_integrity.py` (the holding check's own call is unreachable —
#: the gate does not run it in this release); the query and candidate rows are
#: `checks/adverse_authority.py`'. The conditional rows say so, with the
#: early `continue` that causes each condition. A later correction renamed no
#: row and added none: it corrected the per-event closing (the correlation
#: id, the digest and the chain verdict are top-level, once — the reply's
#: events carry only a type, a time and a payload), moved the independence
#: row to the audit file it lives in, and named the record's remaining
#: unmentioned payload keys (the registry's declared-not-registered list, and
#: the ground-truth row's source and reason).
_RECORD_CONTENTS = (
    "the request — which verifier performed the run, the ground-truth "
    "source's name and its corpus version, the statute index's provenance, "
    "which checks were requested, which were registered, and which were "
    "declared but not registered, and the jurisdiction, given as a "
    "CourtListener court id (the forum court, when one was supplied, is not "
    "recorded), and the declared sources, when the caller passed any — each "
    "as the entry as written and the SHA-256 digest of its text, none when "
    "no text was supplied, never the text — and none when the caller passed "
    "no sources. One status row for each check the run attempted (each "
    "requested check that is registered, or every registered check when none "
    "was requested) — not checked in this release; not checked for want of a "
    "credential, naming the environment variable of the missing key; the "
    "error a check raised, whose text can quote the input; or completed, "
    "with its finding and flag counts. When sources were declared and the "
    "attribution check is switched on, one more status row records it: the "
    "number of declared sources, the number that could not be read and the "
    "number of quotation findings, or the error's type name when the check "
    "raised. A requested "
    "check that is not "
    "registered, and a check the run did not attempt but expected to hear "
    "from, has no status row; the answer's checks_not_run lists each. The authorities "
    "the draft cites, each with whether it was found, the ground-truth "
    "source's name, and, when there is one, a reason, whose text can quote "
    "an error such as a CourtListener failure message — rows the "
    "citation-existence check writes for the citations it resolves, the "
    "citation-date check for the citations whose year it looks up, and the "
    "quotation check for the authorities behind the quotations it checks, "
    "so a record from a run where none of the three ran (a verify_adverse_authority "
    "call, for one) holds none, the holding check writes none because the "
    "gate does not run it in this release, and statute citations are never "
    "among them. The search queries a model composed from the draft's "
    "positions, each with whether that search found anything: found means "
    "the search returned at least one opinion carrying a reporter citation, "
    "and a search answered by only some of the binding courts is not marked "
    "as partial in its row. A row marked not found, with the reason that "
    "the search returned no opinions, can also mean the search returned "
    "opinions none of which carried a reporter citation; those opinions are "
    "reported in the check's findings, not in the row. Three cases leave a "
    "sent query with no row: " + _NO_ROW_CASES + ". In the first two of "
    "them the request may already have reached CourtListener. A query row "
    "exists only when the adverse-authority check runs. A row for each of "
    "the candidate authorities a model adjudicated, with the claim's id, "
    "the candidate's citation and case name, the verdict, a SHA-256 digest "
    "and the character length of the model's reasoning — not the reasoning "
    "text itself — and whether the candidate was reported and, when it was "
    "not, why: the candidate authorities a search returned are not stored, "
    "and a candidate the draft already cites, one without a usable "
    "citation, one that could not be classified — the source unreachable, "
    "no opinion text retrieved, text too slight to adjudicate, a verdict "
    "that did not parse, or a verdict the model retracted in its own "
    "reasoning — and one a cap dropped, leaves no row; that row too exists "
    "only when the adverse-authority check runs. The run's outcome — its "
    "status, the number of claims examined, the finding and blocking "
    "counts, and the number of conflicts. A failure row, carrying the error's name "
    "and the error's detail, is written when the verifier fails its "
    "independence check; the gate re-raises and no verdict follows, so the "
    "caller is given no audit_event_id and no record tool can return the "
    "row — it is in the audit log file only. A call whose sources were "
    "refused also writes one event to the audit log file only, with the "
    "tool's name and the refusal code and nothing the caller sent; the "
    "caller is given no audit_event_id, so no record tool returns it. Each "
    "event carries its event "
    "type, the time it was recorded, and its payload — the rows named "
    "above. The correlation id that ties the run's events together, the "
    "SHA-256 digest of the draft the text was verified from, and whether "
    "the audit log file's hash chain is intact — the whole file, every "
    "run's events, not only this record's — with the place and reason of "
    "any break, are stated once for the whole record, not on each event."
)


@_mcp.tool(
    name="get_verification_audit",
    title="Retrieve the audit trail for a verification",
    annotations=_READ_ONLY,
    description=(
        "Return the hash-chained audit trail behind a previous verdict, given "
        "the audit_event_id it reported. The record holds: " + _RECORD_CONTENTS +
        " The record does not store the draft itself — only a SHA-256 "
        "digest of it — but it is not text-free: the composed queries are kept "
        "in it, except the three no-row cases named above, and an error's text "
        "can quote the input.\n\n"
        "This record shows how a determination was reached. Read chain_intact "
        "for what it is: the chain detects accidental corruption and edits made "
        "without re-running veriph.ai's own hashing, but it is unkeyed — it does "
        "not prove the log was never altered by a party holding the file and "
        "the code, and it must not be presented to a court or opposing counsel "
        "as if it did. Anyone who can call this tool and holds a record's "
        "audit_event_id can read that record: records have no per-caller owner."
    ),
)
async def get_verification_audit(
    audit_event_id: Annotated[
        str, Field(description="The audit_event_id returned by a verification tool")
    ],
) -> dict[str, Any]:
    """ALIAS of `get_record`, kept for this release."""
    return await _record_impl(audit_event_id)


async def _record_impl(audit_event_id: str) -> dict[str, Any]:
    audit = _get_audit()
    anchor = next((r for r in audit if r.event_id == audit_event_id), None)
    if anchor is None:
        return {
            "found": False,
            "detail": f"no audit record with event id {audit_event_id!r}",
        }

    trail = audit.records_for(anchor.correlation_id)
    breaks = audit.verify_chain()
    return {
        "found": True,
        "correlation_id": anchor.correlation_id,
        "content_digest": anchor.content_digest,
        "chain_intact": not breaks,
        "chain_breaks": [{"index": b.index, "reason": b.reason} for b in breaks],
        "events": [
            {
                "event_type": str(r.event_type),
                "recorded_at": r.recorded_at.isoformat(),
                "payload": r.payload,
            }
            for r in trail
        ],
    }


@_mcp.tool(
    name="verify",
    title="Verify a work product against a declared grounding source",
    annotations=_READ_ONLY,
    description=(
        "The layer's one entry point: verify(work_product, grounding_source, claims?) → record.\n\n"
        "work_product is the text being checked — today a filing. grounding_source is a DECLARED "
        "name (see list_grounding_sources); today exactly one, 'courtlistener'. claims is an "
        "optional list of claim classes; omitted means every class the source supports.\n\n"
        "The response is the portable record's constituents on every call that is not refused and "
        "does not fail with an error: status, findings each "
        "carrying its MODE — decide (deterministic against the source) or flag (this check's "
        "verdicts are a model's judgment; never a confirmation) — checks_not_run, the coverage statement in full, the provenance "
        "block, and the source consulted. A refused call returns only refused and reason, or those "
        "two and grounding_sources, the list of declared names; it is not a pass. Read 'warning' "
        "literally: an unverified claim has not been checked.\n\n"
        + _ATTRIBUTION_NOTE + "\n\n"
        + _EGRESS_NOTE
    ),
)
async def verify(
    work_product: Annotated[str, Field(description="The text being checked — a brief, motion, memo, summary")],
    grounding_source: Annotated[str, Field(description="A declared source name; see list_grounding_sources")] = DEFAULT_SOURCE,
    claims: Annotated[list[CheckClass] | None, Field(description="Claim classes to check; omitted = all the source supports")] = None,
    jurisdiction: Annotated[str | None, Field(description="Controlling jurisdiction as a CourtListener court id")] = None,
    court: Annotated[str | None, Field(description="Court identifier, when known")] = None,
    sources: Annotated[
        Any,
        WithJsonSchema(_SOURCES_SCHEMA),
        Field(description=_SOURCES_DESCRIPTION),
    ] = None,
) -> dict[str, Any]:
    if sources is None:
        return await _run(work_product, jurisdiction, court, checks=claims, grounding_source=grounding_source)
    refusal = _sources_refusal(sources)
    if refusal is not None:
        code, reason = refusal
        return _refuse_sources("verify", code, reason)
    return await _run(
        work_product,
        jurisdiction,
        court,
        checks=claims,
        grounding_source=grounding_source,
        declared_sources=[
            DeclaredSourceText(ref=entry["ref"], text=entry.get("text"))
            for entry in sources
        ],
    )


@_mcp.tool(
    name="get_record",
    title="Retrieve a verification record by id",
    annotations=_READ_ONLY,
    description=(
        "Return the record behind a previous verdict, given the audit_event_id it reported. "
        "It holds: " + _RECORD_CONTENTS +
        " The record does not store the draft itself — only a SHA-256 digest of it "
        "— but it is not text-free: the composed queries are kept in it, except the "
        "three no-row cases named above, and an error's text can quote the input. The chain detects "
        "accidental corruption and edits made without "
        "re-running veriph.ai's own hashing; it is unkeyed and is not proof the log was never "
        "altered by a party holding the file. Anyone who can call this tool and holds a "
        "record's audit_event_id can read that record: records have no per-caller owner."
    ),
)
async def get_record(
    record_id: Annotated[str, Field(description="The audit_event_id a verification reported")],
) -> dict[str, Any]:
    return await _record_impl(record_id)


@_mcp.tool(
    name="list_grounding_sources",
    title="List the grounding sources the layer can be pointed at",
    annotations=_READ_ONLY,
    description=(
        "Each source by its declared name, with its current snapshot, the claim classes it "
        "supports, and the four properties a grounding source must offer: identifier resolution "
        "with declared ambiguity and absence behaviour, record text, dated records with which date "
        "named, and its own coverage gaps stated."
    ),
)
async def list_grounding_sources() -> list[dict[str, Any]]:
    out = []
    for name, make in _SOURCES.items():
        gate = make()
        # A check this release does not run is not a class the source supports
        # now: it is listed in every answer's checks_not_run instead. Read the
        # gate's own not-checked set, falling back to the release constant for a
        # gate that does not carry one (the frozen-contract test's stub).
        not_checked = getattr(gate, "_not_checked", NOT_CHECKED_THIS_RELEASE)
        out.append({
            "name": name,
            "snapshot": gate._ground_truth.corpus_version(),
            "claim_classes": sorted(
                str(c.check_class) for c in gate._registry.resolve(None)
                if c.check_class not in not_checked
            ),
            **_SOURCE_PROPERTIES.get(name, {}),
        })
    return out


# --------------------------------------------------------------------------
# D: the lookup endpoint
# --------------------------------------------------------------------------

#: The transport being served: what `main` was started with, or "streamable-http"
#: once `http_app` has built the ASGI app. The lookup tool answers only when this
#: is streamable-http; stdio has no authentication and refuses the tool. It is
#: module state: it holds the transport of the last app built in this process,
#: because one process serves one app.
_TRANSPORT: str | None = None
#: Whether `main` has reached the point of serving. A `ValueError` raised while
#: `_SERVING` is true is not a configuration error and must not be reported as
#: one: it comes from the server, or from something the server called.
_SERVING = False
_lookup = None
#: The auth configuration the served app was built with, if any. None means no
#: auth: every caller shares the one identity below. When it is set, a request
#: without a verified token is refused, including on the loopback interface —
#: there is no fallback to the shared identity once auth is configured. It is
#: module state: it holds the auth configuration of the last app built in this
#: process, because one process serves one app.
_AUTH: AuthConfig | None = None
#: The identity every caller shares when no auth is configured. The quota and
#: the log are kept per identity; with auth configured the identity is the
#: verified token's subject instead (see `lookup_citations`).
_UNAUTHENTICATED_KEY_ID = RESERVED_KEY_ID


def _get_lookup():
    global _lookup
    if _lookup is None:
        from beacon.groundtruth.local_store import LocalOpinionStore, resolve_store_path
        from beacon.lookup_service import LookupLog, LookupService

        path = os.environ.get("BEACON_LOOKUP_STORE") or resolve_store_path()
        if not path:
            raise RuntimeError("no store for the lookup service")
        _lookup = LookupService(
            LocalOpinionStore(path, read_only=True),
            log=LookupLog(os.environ.get("BEACON_LOOKUP_LOG", legacy_names.lookup_log())),
        )
    return _lookup


@_mcp.tool(
    name="lookup_citations",
    title="Look up citation keys in veriph.ai's corpus (no opinion text)",
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    description=(
        "For a veriph.ai client checking a brief on its own machine. Takes canonical "
        "citation keys only (e.g. '500 us 1'), at most 500, and answers each with "
        "its status, and names the corpus snapshot once for the whole answer. A "
        "key found in the corpus is answered with the decision it resolves to and "
        "every decision that claims it; for the decision it resolves to, and for "
        "each claimant when 2 to 9 decisions claim the key, the answer adds the "
        "two sides of each printed caption (each cut to 199 characters), the year "
        "evidence and the decided year, the names of its sibling clusters, its "
        "opinion type, and whether the corpus holds its text. A key that more than "
        "500 decisions claim is answered too_many_claimants, with no decisions "
        "listed. A key not found is answered not_found, with the number of "
        "citations the corpus holds in that reporter and volume. It never returns "
        "an opinion's body and never takes a case name. Each identity may look up "
        "at most 20,000 keys a day; several server processes sharing one lookup "
        "log can exceed that cap. Served over streamable-http only; over stdio "
        "it refuses, because stdio carries no authentication.\n\n"
        "What is kept: the citation keys of each answered request are logged with "
        "the caller's identity, and per-caller counts are logged and enforced per "
        "identity. A prune drops a keys row more than 7 days old by this host's "
        "clock, and a counts row more than 30 days old. This server prunes only "
        "when it writes a later lookup's rows, not on a timer, so older rows can "
        "stay; a prune that fails leaves them in place and may leave no trace "
        "(one host, log on a local file system). When the server is served with "
        "authentication configured, the identity is the token's issuer joined to "
        "its sub, or to its client_id when the token has no sub. Each such "
        "identity has its own counts; from one issuer, a sub and a client_id "
        "with the same value are one identity. A request with no verified "
        "token is refused. When no authentication is configured, every caller "
        "shares the one identity 'loopback-unauthenticated', so those counts are "
        "one shared count, not one count per caller. No opinion text is logged.\n\n"
        "Every tool call that reaches a tool body, this one included, also "
        "writes one call record: the tool's name, the caller's identity (null "
        "when authentication is configured and the call has no verified token), the "
        "verified token's scopes, the outcome (ok, refused or error), the "
        "duration in milliseconds, and counts (here, how many keys were "
        "requested and how many were not found). Call records never hold an "
        "argument value or any part of a result. A prune drops a record more than "
        "30 days after its call started, by this host's clock; this server prunes "
        "only when it writes a later call record, not on a timer, so older records "
        "can stay, and a prune that fails leaves them in place and may leave no "
        "trace (one host, log on a local file system). Not kept: a "
        "request refused with 401 or 403 never reaches a tool and is not "
        "recorded; a call whose arguments fail the tool's input schema, and a "
        "call that names a tool the server does not have, are refused by the "
        "SDK before the wrapper runs and are not recorded; and a call whose "
        "call record fails to write goes unrecorded, except in the rare case "
        "where the whole record lands although the write failed. When a tool "
        "raises an `Exception` other than `MCPError`, in mcp 2.3.0, the "
        "`mcp` SDK writes one log line, and a filter in this module rewrites "
        "that record before any handler sees it. The line names the tool and "
        "the exception's type — the tool's name, or `<unregistered>` when the "
        "caller named a tool this server does not have — and never holds the "
        "exception's text, its traceback, or an argument's value. A record from "
        "that logger that the filter does not recognise is kept as one fixed "
        "sentence that names neither. Not covered, "
        "and not changed by that filter: records from SDK loggers other than "
        "`mcp.server.mcpserver.server`, such as transport and dispatcher "
        "records. Each found answer's decided_line is read, none (no Decided line "
        "was found in the texts read) or unread (the line could not be read)."
    ),
)
async def lookup_citations(
    keys: Annotated[list[str], Field(description="Canonical citation keys")],
) -> dict[str, Any]:
    if _TRANSPORT != "streamable-http":
        return {"refused": "lookup_citations is served over streamable-http only"}
    # A verified token can only be present because auth middleware put it in
    # this request's context, so it is the caller's identity whenever it is
    # there. With auth configured and no token, refuse rather than fall back
    # to the shared identity. The identity rule itself lives in
    # `_caller_identity`, which the call record uses too, so the log and this
    # tool cannot drift.
    caller = _caller_identity()
    if not caller.verified and _AUTH is not None:
        return {
            "refused": (
                "authentication is configured and no verified caller identity is present"
            )
        }
    return _get_lookup().handle(keys, key_id=caller.key_id)


_AUTH_PROBE_ERROR = (
    "could not confirm that the mcp SDK requires a token on /mcp; "
    "refusing to serve with authentication configured"
)


def _confirm_sdk_requires_token(app: Any) -> None:
    """Fail closed unless the built app refuses an unauthenticated GET and POST /mcp.

    The build sets `_mcp.settings.auth` and `_mcp._token_verifier`, which are
    private attributes of the `mcp` SDK. A release the pin `mcp>=2.3,<3` admits
    could stop reading them without an error, and every request would then be
    served as if nobody needed a token. So the built app is asked, in process,
    for two requests with no `Authorization` header, and only 401 to each is a
    pass. The GET comes first and any other answer to it refuses at once; then
    a POST with an `initialize` body, the request that a client starts with. A
    probe that cannot run at all is the same failure.
    """
    try:
        from starlette.testclient import TestClient

        # Not entered as a context manager: the app's lifespan does not need to
        # start for the bearer middleware to answer, and the probe must not
        # depend on it.
        client = TestClient(app)
        status = client.get("/mcp").status_code
        if status == 401:
            status = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "beacon-start-probe", "version": "0"},
                    },
                },
                headers={"Accept": "application/json, text/event-stream"},
            ).status_code
    except Exception as exc:
        raise RuntimeError(_AUTH_PROBE_ERROR) from exc
    if status != 401:
        raise RuntimeError(_AUTH_PROBE_ERROR)


def _transport_security_for(host: str) -> TransportSecuritySettings | None:
    """The DNS-rebinding settings for a bind on `host`, or None.

    A loopback bind gets protection with the SDK's three spellings and the
    bind's own spelling, in brackets when it is an IPv6 address. A bind on
    `127.0.0.1`, `localhost` or `::1` therefore gets exactly what mcp 2.3.0
    builds for itself. A non-loopback bind gets None: in mcp 2.3.0 it then has
    no Host or Origin check, and authentication is the control there.
    """
    if not is_loopback(host):
        return None
    allowed_hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    own_spelling = host
    try:
        if isinstance(ipaddress.ip_address(host), ipaddress.IPv6Address):
            own_spelling = f"[{host}]"
    except ValueError:
        pass
    own_host = own_spelling + ":*"
    if own_host not in allowed_hosts:
        allowed_hosts.append(own_host)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=["http://" + allowed for allowed in allowed_hosts],
    )


def http_app(auth: AuthConfig | None = None, *, host: str = "127.0.0.1"):
    """Build the streamable-http ASGI app, with the same tools at `/mcp`.

    With `auth`, the app is an OAuth resource server: the SDK is given a
    `JwtTokenVerifier(auth)` and `AuthSettings(issuer_url=auth.issuer,
    resource_server_url=auth.resource, required_scopes=[auth.scope])`. The SDK
    then serves the protected resource metadata at
    `/.well-known/oauth-protected-resource/mcp`, answers a missing or refused
    token with 401 and a `WWW-Authenticate` header naming that metadata, and
    answers a valid token without the required scope with 403. With
    `auth=None`, the app has no authentication.

    Building the app is also what marks the process as serving streamable-http
    for `lookup_citations`, and records whether auth is in force.

    `host` is the bind address the app will be served on; it is not a
    deployment decision. On a loopback bind, as `is_loopback` defines it, it
    selects the `Host` and `Origin` values the app accepts in mcp 2.3.0, and a
    non-loopback bind gets no such check in mcp 2.3.0. A loopback bind accepts
    as `Host` `127.0.0.1:*`, `localhost:*` and `[::1]:*` in mcp 2.3.0, plus
    the bind host's own spelling with `:*` (`127.0.0.2:*`, `[0::1]:*`), and as
    `Origin` each of those with `http://` in front. In mcp 2.3.0, on `/mcp`, a
    request whose `Host` is not allowed is answered with 421, and one whose
    `Origin` is present and not allowed with 403; a `Host` with no port (a
    client of a bind on port 80) is refused with 421, as mcp 2.3.0 does for
    its own three spellings. A non-loopback bind has no `Host` or `Origin`
    check in mcp 2.3.0. `http_app` does not itself require authentication on
    any bind; `main` refuses a non-loopback bind without authentication, so
    on the path `main` serves, authentication is the control there. In mcp
    2.3.0, on the authenticated path the token is checked before the `Host` header,
    so a request with no valid token gets 401 whatever its `Host`.

    What is not checked, in mcp 2.3.0:
    - routes other than `/mcp` are not checked in mcp 2.3.0; the
      protected-resource metadata route on the authenticated path is not
      checked either;
    - a request with no `Origin` header skips the Origin check in mcp 2.3.0.

    What is refused, in mcp 2.3.0:
    - an `Origin` with no port gets 403 in mcp 2.3.0;
    - a client that spells the address a third way (neither the SDK's three
      nor the bind's own spelling) is refused with 421 in mcp 2.3.0;
    - in mcp 2.3.0, on any loopback bind, `localhost` and `::1` included,
      anything that forwards with its own `Host` (a reverse proxy, a serve
      front end, a name in a hosts file) is refused with 421. The allowed
      `Host` values are this code's: `_transport_security_for` allows only
      the SDK's three spellings and the bind's own. In mcp 2.3.0, a `Host`
      outside them is answered with 421.
    """
    global _AUTH, _TRANSPORT
    transport_security = _transport_security_for(host)
    if auth is None:
        app = _mcp.streamable_http_app(
            streamable_http_path="/mcp",
            host=host,
            transport_security=transport_security,
        )
        _AUTH = None
        _TRANSPORT = "streamable-http"
        return app

    settings = AuthSettings(
        issuer_url=auth.issuer,
        resource_server_url=auth.resource,
        required_scopes=[auth.scope],
        # The verifier above enforces the audience itself, exactly.
        validate_token_resource=False,
    )
    verifier = JwtTokenVerifier(auth)
    # MCPServer exposes no per-app auth override: `streamable_http_app` reads
    # the server's settings at build time. Set them for the build, then restore
    # so building an app has no lasting effect on the module's server object.
    previous = (_mcp.settings.auth, _mcp._token_verifier)
    _mcp.settings.auth = settings
    _mcp._token_verifier = verifier
    try:
        app = _mcp.streamable_http_app(
            streamable_http_path="/mcp",
            host=host,
            transport_security=transport_security,
        )
    finally:
        _mcp.settings.auth, _mcp._token_verifier = previous
    _confirm_sdk_requires_token(app)
    _AUTH = auth
    _TRANSPORT = "streamable-http"
    return app


class _RedactAccessQuery(logging.Filter):
    """Replace an access record's query string with `?<query removed>`.

    The record is mutated in place and always kept: `filter` returns True for
    every record. A record is changed only when its `args` is a tuple of five
    items (the shape of an access record in uvicorn 0.54.0) and its third item
    is a string (the request target in uvicorn 0.54.0); any other record
    passes unchanged.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not isinstance(args, tuple) or len(args) != 5:
            return True
        target = args[2]
        if isinstance(target, str) and "?" in target:
            path = target.split("?", 1)[0]
            record.args = (
                args[0],
                args[1],
                path + "?<query removed>",
                args[3],
                args[4],
            )
        return True


def _stderr_log_config() -> dict[str, Any]:
    """uvicorn's logging configuration, with every stream handler on stderr.

    In uvicorn 0.54.0 uvicorn's default sends the access log to standard
    output. Under --http that is not a protocol channel, but stdout is quiet
    everywhere else (on stdio it is the protocol itself), so nothing this
    server starts may write there. In uvicorn 0.54.0 the access record carries
    the request target, query string included, as its third argument; the
    `_RedactAccessQuery` filter named in this configuration's `filters`
    section and set on its `access` handler replaces a query string with
    `?<query removed>`, so no value sent in a query string reaches the access
    log. In uvicorn 0.54.0 every HTTP protocol class writes the same five-item
    record, so the filter covers them all; only the h11 protocol class is
    exercised by a test here (the httptools one is not installed). In uvicorn
    0.54.0 this configuration is deep-copied because uvicorn's own dict is
    module state.

    What the fix does not cover:
    - in uvicorn 0.54.0 the WebSocket protocol classes log the path with its
      query string on the error logger, which this filter does not see (not
      reachable here: no WebSocket package is installed);
    - in uvicorn 0.54.0 the request target's path is kept as given, so a
      token inside the path itself (a percent-encoded question mark, or a
      path segment) is not removed;
    - in uvicorn 0.54.0 at TRACE level another logger writes the query
      string (the server sets no such level);
    - in uvicorn 0.54.0 the filter is on the `access` handler, so a handler
      added later to the access logger is not covered;
    - in uvicorn 0.54.0 not checked: whether the MCP SDK or
      Starlette logs a request URL.
    """
    import copy

    config = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    for handler in config.get("handlers", {}).values():
        if handler.get("stream") == "ext://sys.stdout":
            handler["stream"] = "ext://sys.stderr"
    config.setdefault("filters", {})["redact_access_query"] = {
        "()": "beacon.mcp_server._RedactAccessQuery",
    }
    config["handlers"]["access"]["filters"] = ["redact_access_query"]
    return config


def _serve_http(app: Any, host: str, port: int) -> None:
    """Serve `app` with uvicorn. Nothing here is written to stdout."""
    uvicorn.run(app, host=host, port=port, log_config=_stderr_log_config())


def main(transport: Literal["stdio", "streamable-http"] = "stdio",
         port: int | None = None, host: str | None = None,
         allow_remote: bool = False) -> None:
    """Entry point.

    stdio for local single-user development. It carries no authentication: the
    process's own user is the caller, and stdout is the protocol channel.

    streamable-http binds 127.0.0.1 by default. Authentication is configured
    from the environment (`BEACON_AUTH_ISSUER`, `BEACON_AUTH_RESOURCE`,
    `BEACON_AUTH_JWKS`, `BEACON_AUTH_SCOPE`); when it is, every request on
    every bind, loopback included, must carry a valid token and the caller's
    identity comes from that token. The optional `BEACON_AUTH_LEEWAY` sets the
    clock-skew grace in seconds, an integer from 0 to `MAX_LEEWAY` in
    `beacon.mcp_auth`, default 30. A bracketed host that is not an IPv6
    literal (`[127.0.0.1]`, `[localhost]`) is refused with a `ValueError`
    before the environment is read. Setting it alone is a partial
    configuration under streamable-http: a host that the bracket rule and the
    bind rule let through (no brackets or a bracketed IPv6 literal, and
    loopback or non-loopback with `allow_remote`) gets a `ValueError` from
    that partial configuration before anything is served. On a non-loopback
    bind without `allow_remote`, the `ValueError` is the bind rule's, raised
    before the environment is read. stdio does not read it.
    A non-loopback bind needs both
    authentication and `allow_remote` (the CLI's `--allow-remote`): without
    the flag it is refused before anything is served, even when the
    authentication settings are present, and with the flag but no
    authentication it is refused, because every caller would share one
    identity. `allow_remote` permits the bind; it does not deploy Beacon
    anywhere.
    """
    global _SERVING, _TRANSPORT
    _TRANSPORT = transport
    _SERVING = False
    if transport == "streamable-http":
        bind_host = "127.0.0.1" if host is None else host
        # `is_loopback` accepts the bracketed IPv6 spelling; the server does
        # not, so hand it the address without brackets. Brackets mean an IPv6
        # literal and nothing else: `[127.0.0.1]` and `[localhost]` are refused
        # here rather than silently accepted as if the brackets were noise.
        if bind_host.startswith("[") and bind_host.endswith("]"):
            inner = bind_host[1:-1]
            try:
                is_ipv6 = isinstance(
                    ipaddress.ip_address(inner), ipaddress.IPv6Address
                )
            except ValueError:
                is_ipv6 = False
            if not is_ipv6:
                raise ValueError(
                    f"refusing to serve on {bind_host!r}: brackets are for an "
                    "IPv6 literal only"
                )
            bind_host = inner
        if not is_loopback(bind_host) and not allow_remote:
            raise ValueError(
                f"refusing to serve on {bind_host!r}: it is not a loopback "
                "address; pass --allow-remote to permit a non-loopback bind"
            )
        auth = auth_config_from_env(os.environ)
        if auth is None and not is_loopback(bind_host):
            raise ValueError(
                f"refusing to serve on {bind_host!r}: it is not a loopback "
                "address and no authentication is configured (set "
                "BEACON_AUTH_ISSUER, BEACON_AUTH_RESOURCE, BEACON_AUTH_JWKS "
                "and BEACON_AUTH_SCOPE)"
            )
        # The path is fixed at /mcp. The app is built here so the SDK's
        # resource-server support can be wired in when auth is configured.
        app = http_app(auth, host=bind_host)
        _SERVING = True
        _serve_http(app, bind_host, 8000 if port is None else port)
    else:
        _SERVING = True
        _mcp.run(transport="stdio")


def cli(argv: list[str] | None = None) -> int:
    """The installed `veriph-ai-mcp` command.

    No arguments serves stdio. `--http` serves streamable-http at /mcp, and
    `--port N` and `--host H` select the port and the bind address for it
    (defaults 8000 and 127.0.0.1). A non-loopback host requires both
    `--allow-remote` and authentication to be configured; the flag allows the
    bind and nothing more. A configuration
    error (a partial environment, a bad JWKS, a non-loopback bind without the
    flag or without auth) prints one line to stderr and returns 2 when stderr
    can be written. If `sys.stderr` is None (file descriptor 2 closed at
    start), the line goes to stdout; if writing it fails, the error is raised
    and `cli` does not return 2. A usage error, such as `--port` without
    `--http`, is argparse's: it prints usage and the message to stderr and
    exits with status 2. If the auth probe finds that the SDK does not require a
    token, `http_app` raises `RuntimeError`, which `cli` does not catch: a
    traceback goes to stderr and the exit status is 1. (A bad JWKS file is a
    `ValueError` and does take the one-line path.) Apart from `--help`, which
    argparse prints to stdout,
    and the closed-stderr case above, nothing is written to stdout: on stdio,
    stdout is the protocol channel, and under --http uvicorn's logs are sent to
    stderr too.
    """
    import argparse

    parser = argparse.ArgumentParser(
        prog="veriph-ai-mcp",
        description="Serve veriph.ai over MCP (stdio by default).",
    )
    parser.add_argument(
        "--http",
        action="store_true",
        help="serve streamable-http at /mcp instead of stdio",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="port for --http (default 8000)",
    )
    parser.add_argument(
        "--host",
        default=None,
        help=(
            "bind address for --http (default 127.0.0.1); a non-loopback "
            "address requires --allow-remote and authentication to be "
            "configured; nothing here deploys veriph.ai anywhere"
        ),
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help=(
            "permit --http to bind a non-loopback address; authentication "
            "must also be configured, and nothing here deploys veriph.ai anywhere; "
            "the bearer token travels unencrypted over plain HTTP unless "
            "something in front of the server adds TLS; in mcp 2.3.0 a "
            "non-loopback bind has no Host or Origin check and relies on "
            "authentication"
        ),
    )
    args = parser.parse_args(argv)
    if args.port is not None and not args.http:
        parser.error("--port requires --http")
    if args.host is not None and not args.http:
        parser.error("--host requires --http")
    if args.allow_remote and not args.http:
        parser.error("--allow-remote requires --http")
    # UTF-8 on stderr, and on stdout too over HTTP. Over stdio the mcp package's
    # transport wraps stdout as UTF-8 itself (beacon.console).
    from beacon.console import use_utf8

    use_utf8(sys.stdout if args.http else None, sys.stderr)
    global _SERVING
    _SERVING = False
    try:
        main("streamable-http" if args.http else "stdio", port=args.port,
             host=args.host, allow_remote=args.allow_remote)
    except ValueError as exc:
        # Only an error raised before serving starts is a configuration error.
        # Once `main` is serving, a ValueError comes from the server (or from
        # something it called) and is not one line of configuration advice.
        if _SERVING:
            raise
        # One line, always: a pydantic ValidationError carries newlines that
        # must not turn one configuration error into several stderr lines.
        print("error: " + " ".join(str(exc).split()), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
