"""Small MCP fixes: a call or a refusal survives a log that fails, one scope, the probe.

No test here opens a socket, and each writes only under `tmp_path`.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime

import pytest

import beacon.lookup_service as ls
import beacon.mcp_server as m
from beacon.groundtruth.local_store import LocalOpinionStore, snapshot_manifest
from beacon.lookup_service import LookupLog, LookupService
from beacon.mcp_auth import AuthConfig, auth_config_from_env
from beacon.provenance import AuditLog, EventType
from test_mcp_auth_app import app_config

# Opening a folder for writing raises IsADirectoryError on macOS and Linux and
# PermissionError on Windows. The product names the class it got, so the
# expectation follows the platform.
DIR_OPEN_ERROR = PermissionError if os.name == "nt" else IsADirectoryError

KEY = "347 us 483"
MISS = "999 f3d 1"
SENT = [KEY, MISS, KEY, KEY]
NOON = datetime(2026, 1, 2, 12, 0, tzinfo=UTC).timestamp()
REASON = {"refused": True, "reason": "made up"}


@pytest.fixture(autouse=True)
def _apart(tmp_path, monkeypatch):
    """Module state restored, and every log under this test's own folder."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BEACON_CALL_LOG", str(tmp_path / "calls"))
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    for name in ("_gate", "_audit", "_lookup", "_AUTH"):
        monkeypatch.setattr(m, name, None)
    monkeypatch.setattr(m, "_TRANSPORT", "streamable-http")


def _rows(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _calls(tmp_path):
    return _rows(tmp_path / "calls" / "calls.jsonl")


# ------------------------------------------------- 1. repeated keys in one request


@pytest.fixture
def lookup(tmp_path):
    path = tmp_path / "store.sqlite"
    store = LocalOpinionStore(path)
    store.ensure_claims_table()
    store.ensure_year_evidence_table()
    store._db.execute(
        "INSERT INTO clusters VALUES (?, ?, ?, ?, ?)",
        (1, "Madeup v. Example", 1954, "Published", 1),
    )
    store._db.execute("INSERT INTO citation_map VALUES (?, ?)", (KEY, 1))
    store._db.commit()
    store.close()
    snapshot_manifest(path, recompute=True)
    opened = LocalOpinionStore(path, read_only=True)
    log = LookupLog(tmp_path / "lookup", clock=lambda: NOON)

    def service(cap=ls.DEFAULT_DAILY_KEY_CAP):
        return LookupService(opened, log=log, daily_key_cap=cap)

    yield service, log
    opened.close()


def test_the_counts_row_holds_every_key_and_the_distinct_ones(lookup):
    service, log = lookup
    service().handle(list(SENT), key_id="a")
    (row,) = _rows(log.counts_path)
    assert (row["keys"], row["distinct"], row["not_found"]) == (4, 2, 1)
    assert row["key_id"] == "a"


def test_the_keys_row_holds_the_keys_as_sent(lookup):
    service, log = lookup
    service().handle(list(SENT), key_id="a")
    (row,) = _rows(log.keys_path)
    assert row["keys"] == SENT
    assert row["key_id"] == "a"


def test_each_repeat_is_charged_to_its_own_identity(lookup):
    service, log = lookup
    service().handle(list(SENT), key_id="a")
    assert log.keys_today("a") == 4
    assert log.keys_today("b") == 0


def test_the_answers_are_one_for_each_key_in_the_order_sent(lookup):
    service, _log = lookup
    answers = service().handle(list(SENT), key_id="a")["answers"]
    assert [a["status"] for a in answers] == [
        "resolved", "not_found", "resolved", "resolved",
    ]


def test_a_cap_equal_to_the_keys_sent_answers(lookup):
    service, log = lookup
    assert "answers" in service(4).handle(list(SENT), key_id="a")
    assert log.keys_today("a") == 4


def test_a_cap_below_the_keys_sent_refuses_and_writes_no_row(lookup):
    service, log = lookup
    answer = service(3).handle(list(SENT), key_id="a")
    assert set(answer) == {"refused"}
    assert _rows(log.counts_path) == []
    assert _rows(log.keys_path) == []


def test_a_repeat_that_passes_the_rest_of_the_cap_is_refused(lookup):
    service, log = lookup
    assert "answers" in service(4).handle([KEY, KEY, KEY], key_id="a")
    assert set(service(4).handle([KEY, KEY], key_id="a")) == {"refused"}
    assert log.keys_today("a") == 3
    assert len(_rows(log.counts_path)) == 1
    assert "answers" in service(4).handle([MISS], key_id="a")


def test_the_call_record_counts_each_occurrence(lookup, tmp_path, monkeypatch):
    service, log = lookup
    monkeypatch.setattr(m, "_lookup", service())
    sent = [KEY, MISS, MISS, KEY]
    asyncio.run(m._mcp.call_tool("lookup_citations", {"keys": sent}))
    (record,) = _calls(tmp_path)
    assert record["outcome"] == "ok"
    assert record["counts"] == {"keys": 4, "not_found": 2}
    assert record["counts"]["keys"] == log.keys_today(record["key_id"])


# ------------------------------------------------- 2. a result that cannot be read


class _Unreadable(Mapping):
    def __init__(self, error):
        self._error = error

    def get(self, key, default=None):
        raise self._error

    def __getitem__(self, key):
        raise self._error

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0


def _run(result, kind, tool="made_up"):
    if kind == "async":

        async def fn():
            return result

        return asyncio.run(m._recorded_call(fn, tool)())

    def fn():
        return result

    return m._recorded_call(fn, tool)()


@pytest.mark.parametrize("kind", ["async", "sync"])
def test_an_unreadable_result_is_returned_and_not_recorded(kind, tmp_path, capsys):
    result = _Unreadable(LookupError("secret words"))
    assert _run(result, kind) is result
    assert _calls(tmp_path) == []
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "call record failed for tool 'made_up': LookupError\n"


def test_a_count_that_fails_is_the_same(tmp_path, monkeypatch, capsys):
    def fail(*args):
        raise ArithmeticError("secret words")

    monkeypatch.setattr(m, "_counts_for", fail)
    result = {"answers": []}
    assert _run(result, "sync") is result
    assert _calls(tmp_path) == []
    assert capsys.readouterr().err == (
        "call record failed for tool 'made_up': ArithmeticError\n"
    )


@pytest.mark.parametrize("error", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("where", ["outcome", "counts"])
def test_an_interrupt_is_not_caught(error, where, tmp_path, monkeypatch, capsys):
    def fail(*args):
        raise error()

    name = "_outcome_of" if where == "outcome" else "_counts_for"
    monkeypatch.setattr(m, name, fail)
    with pytest.raises(error):
        _run({}, "sync")
    assert "call record failed" not in capsys.readouterr().err


class _NoWrite:
    def write(self, text):
        raise OSError("closed")

    def flush(self):
        raise OSError("closed")


@pytest.mark.parametrize("stream", [_NoWrite(), None])
def test_an_unwritable_stderr_does_not_replace_the_result(stream, monkeypatch):
    monkeypatch.setattr(sys, "stderr", stream)
    result = _Unreadable(LookupError())
    assert _run(result, "sync") is result


def test_a_readable_result_is_still_recorded(tmp_path, capsys):
    result = {"refused": "x"}
    assert _run(result, "sync") is result
    (record,) = _calls(tmp_path)
    assert (record["tool"], record["outcome"]) == ("made_up", "refused")
    assert record["counts"] == {}
    assert capsys.readouterr().err == ""


# ------------------------------------------------- 3. one scope


def _config(tmp_path, scope):
    config = app_config(tmp_path)
    return {
        "issuer": config.issuer,
        "resource": config.resource,
        "jwks_path": config.jwks_path,
        "scope": scope,
    }


BAD_SCOPES = [
    "a b", " a", "a ", "a\tb", "\ta", "a\t", "a\nb", "\na", "a\n", " ", "a b",
    "a\r", " ",
]


@pytest.mark.parametrize("scope", BAD_SCOPES)
def test_a_scope_with_whitespace_is_refused(tmp_path, scope):
    with pytest.raises(ValueError, match=r"AuthConfig\.scope"):
        AuthConfig(**_config(tmp_path, scope))


def _env(values):
    return {
        "BEACON_AUTH_ISSUER": values["issuer"],
        "BEACON_AUTH_RESOURCE": values["resource"],
        "BEACON_AUTH_JWKS": values["jwks_path"],
        "BEACON_AUTH_SCOPE": values["scope"],
    }


@pytest.mark.parametrize("scope", BAD_SCOPES)
def test_the_environment_cannot_set_one_either(tmp_path, scope):
    with pytest.raises(ValueError, match=r"AuthConfig\.scope"):
        auth_config_from_env(_env(_config(tmp_path, scope)))


@pytest.mark.parametrize("scope", ["beacon.lookup", "a", "beacon:lookup/read"])
def test_one_scope_is_accepted_as_written(tmp_path, scope):
    values = _config(tmp_path, scope)
    assert AuthConfig(**values).scope == scope
    assert auth_config_from_env(_env(values)).scope == scope


# ------------------------------------------------- 4. a refusal that cannot be recorded


def _no_gate(*args, **kwargs):
    raise RuntimeError("no gate: secret words")


def _refuse(tool="verify"):
    return m._refuse_sources(tool, "made_up_code", "made up")


def _line(error, tool="verify"):
    return f"refusal not recorded for tool '{tool}': {error}\n"


def test_the_event_is_on_file_when_the_gate_cannot_be_built(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(m, "build_gate", _no_gate)
    assert _refuse() == REASON
    (event,) = list(AuditLog(tmp_path / "audit.jsonl"))
    assert event.event_type == EventType.REQUEST_REFUSED
    assert event.payload == {"tool": "verify", "refusal": "made_up_code"}
    assert capsys.readouterr().err == ""


def test_each_refusal_has_its_own_correlation_id(tmp_path):
    _refuse()
    _refuse()
    ids = [event.correlation_id for event in AuditLog(tmp_path / "audit.jsonl")]
    assert len(set(ids)) == 2


def test_no_gate_is_built_or_kept(monkeypatch):
    built = []
    monkeypatch.setattr(m, "build_gate", lambda **kwargs: built.append(1))
    assert _refuse() == REASON
    assert built == []
    assert m._gate is None
    assert m._audit is None


@pytest.mark.parametrize("tool", ["verify", "verify_filing"])
def test_a_refused_tool_call_answers_without_a_gate(tool, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "build_gate", _no_gate)
    answer = asyncio.run(getattr(m, tool)("made up", sources="not a list"))
    assert set(answer) == {"refused", "reason"}
    (event,) = list(AuditLog(tmp_path / "audit.jsonl"))
    assert event.payload == {"tool": tool, "refusal": "sources_not_a_list"}


def test_the_path_is_the_one_the_gate_uses(tmp_path, monkeypatch):
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "sub" / "other.jsonl"))
    _refuse()
    assert len(list(AuditLog(tmp_path / "sub" / "other.jsonl"))) == 1
    assert not (tmp_path / "audit.jsonl").exists()


def test_the_path_without_a_setting_is_the_default(tmp_path, monkeypatch):
    # W-TOKEN K7: the MCP server's default is audit.jsonl in the per-user data folder
    # (Claude desktop's working folder is not known to be writable), not ./beacon-audit.jsonl.
    from beacon.user_settings import mcp_audit_default

    monkeypatch.delenv("BEACON_AUDIT_LOG")
    _refuse()
    assert len(list(AuditLog(mcp_audit_default()))) == 1
    assert str(mcp_audit_default()).startswith(str(tmp_path))
    assert not (tmp_path / "beacon-audit.jsonl").exists()


def test_an_open_log_takes_the_one_event(tmp_path, monkeypatch):
    log = AuditLog(tmp_path / "open.jsonl")
    monkeypatch.setattr(m, "_audit", log)
    assert _refuse() == REASON
    (event,) = list(log)
    assert event.payload == {"tool": "verify", "refusal": "made_up_code"}
    assert not (tmp_path / "audit.jsonl").exists()
    assert not (tmp_path / "beacon-audit.jsonl").exists()


def test_a_path_that_cannot_be_opened_still_answers(tmp_path, monkeypatch, capsys):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "file" / "audit.jsonl"))
    assert _refuse("verify_filing") == REASON
    out, err = capsys.readouterr()
    assert out == ""
    assert err in (
        _line("FileExistsError", "verify_filing"),
        _line("NotADirectoryError", "verify_filing"),
    )


def test_a_path_that_cannot_be_appended_to_still_answers(
    tmp_path, monkeypatch, capsys
):
    (tmp_path / "folder").mkdir()
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "folder"))
    assert _refuse() == REASON
    assert capsys.readouterr().err == _line(DIR_OPEN_ERROR.__name__)


def test_a_damaged_line_still_answers_and_the_file_stays(tmp_path, capsys):
    path = tmp_path / "audit.jsonl"
    path.write_text("secret words, not a record\n", encoding="utf-8")
    assert _refuse() == REASON
    # A damaged last line now raises AuditLogUnreadable (MCP tidy 4b, R4b).
    assert capsys.readouterr().err == _line("AuditLogUnreadable")
    assert path.read_text(encoding="utf-8") == "secret words, not a record\n"


class _FailingLog:
    def __init__(self, error):
        self._error = error

    def append(self, *args, **kwargs):
        raise self._error


def test_an_open_log_that_fails_does_not_fall_back(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(m, "_audit", _FailingLog(PermissionError("secret words")))
    assert _refuse() == REASON
    assert capsys.readouterr().err == _line("PermissionError")
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("error", [KeyboardInterrupt, SystemExit])
def test_an_interrupt_while_recording_is_not_caught(error, monkeypatch, capsys):
    monkeypatch.setattr(m, "_audit", _FailingLog(error()))
    with pytest.raises(error):
        _refuse()
    assert "refusal not recorded" not in capsys.readouterr().err


@pytest.mark.parametrize("error", [KeyboardInterrupt, SystemExit])
def test_an_interrupt_while_opening_is_not_caught(error, monkeypatch):
    def fail(path):
        raise error()

    monkeypatch.setattr(m, "AuditLog", fail)
    with pytest.raises(error):
        _refuse()


@pytest.mark.parametrize("stream", [_NoWrite(), None])
def test_an_unwritable_stderr_does_not_replace_the_refusal(stream, monkeypatch):
    monkeypatch.setattr(m, "_audit", _FailingLog(OSError()))
    monkeypatch.setattr(sys, "stderr", stream)
    assert _refuse() == REASON


def test_the_direct_write_and_a_normal_log_keep_one_chain(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    for index in range(3):
        log.append(EventType.CHECK_EXECUTED, correlation_id=f"c{index}")
        assert _refuse() == REASON
    kinds = [event.event_type for event in log]
    assert kinds == [EventType.CHECK_EXECUTED, EventType.REQUEST_REFUSED] * 3
    assert log.verify_chain() == []


def test_the_direct_write_goes_through_append(tmp_path, monkeypatch):
    seen = []
    real = AuditLog.append

    def append(self, *args, **kwargs):
        seen.append(self.path)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(AuditLog, "append", append)
    _refuse()
    assert seen == [tmp_path / "audit.jsonl"]


# ------------------------------------------------- 5. the start probe


class _Answer:
    def __init__(self, status_code):
        self.status_code = status_code


def _client(get=401, post=401):
    calls = []

    class Client:
        def __init__(self, app, *args, **kwargs):
            pass

        def get(self, path, **kwargs):
            calls.append(("get", path, kwargs))
            return _Answer(get)

        def post(self, path, **kwargs):
            calls.append(("post", path, kwargs))
            if isinstance(post, BaseException):
                raise post
            return _Answer(post)

    return Client, calls


def _probe(monkeypatch, **answers):
    client, calls = _client(**answers)
    monkeypatch.setattr("starlette.testclient.TestClient", client)
    return calls


def test_both_requests_are_made_the_get_first_and_without_a_token(monkeypatch):
    calls = _probe(monkeypatch)
    m._confirm_sdk_requires_token(object())
    assert [(verb, path) for verb, path, _ in calls] == [
        ("get", "/mcp"), ("post", "/mcp"),
    ]
    for _verb, _path, sent in calls:
        names = {name.lower() for name in sent.get("headers") or {}}
        assert "authorization" not in names


def test_the_post_is_an_initialize_body_with_the_two_accepts(monkeypatch):
    calls = _probe(monkeypatch)
    m._confirm_sdk_requires_token(object())
    sent = calls[1][2]
    body = sent["json"]
    assert body["method"] == "initialize"
    assert body["jsonrpc"] == "2.0"
    assert "id" in body
    assert set(body["params"]) == {"protocolVersion", "capabilities", "clientInfo"}
    headers = {name.lower(): value for name, value in sent["headers"].items()}
    accepts = {part.strip() for part in headers["accept"].split(",")}
    assert accepts == {"application/json", "text/event-stream"}


@pytest.mark.parametrize("status", [200, 202, 400, 403, 404, 406, 421, 500])
def test_a_post_that_is_not_401_is_refused(monkeypatch, status):
    _probe(monkeypatch, post=status)
    with pytest.raises(RuntimeError) as caught:
        m._confirm_sdk_requires_token(object())
    assert str(caught.value) == m._AUTH_PROBE_ERROR
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("status", [200, 403, 421])
def test_a_get_that_is_not_401_is_refused_before_the_post(monkeypatch, status):
    calls = _probe(monkeypatch, get=status)
    with pytest.raises(RuntimeError) as caught:
        m._confirm_sdk_requires_token(object())
    assert str(caught.value) == m._AUTH_PROBE_ERROR
    assert caught.value.__cause__ is None
    assert [verb for verb, _, _ in calls] == ["get"]


def test_a_post_that_raises_is_refused(monkeypatch):
    error = OSError("made up")
    _probe(monkeypatch, post=error)
    with pytest.raises(RuntimeError) as caught:
        m._confirm_sdk_requires_token(object())
    assert str(caught.value) == m._AUTH_PROBE_ERROR
    assert caught.value.__cause__ is error


def test_the_real_app_passes_and_one_without_auth_does_not(tmp_path, monkeypatch):
    m.http_app(app_config(tmp_path))

    async def open_app(scope, receive, send):
        status = 401 if scope["method"] == "GET" else 200
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    with pytest.raises(RuntimeError):
        m._confirm_sdk_requires_token(open_app)


def test_the_docstrings_say_what_the_code_does():
    probe = " ".join(m._confirm_sdk_requires_token.__doc__.split())
    assert "GET and POST /mcp" in probe
    assert "The GET comes first and any other answer to it refuses at once" in probe
    assert "no record is written" in " ".join(m._finish_call.__doc__.split())
    assert "without building the gate" in " ".join(m._refuse_sources.__doc__.split())
    assert "one scope with no whitespace" in " ".join(AuthConfig.__doc__.split())
