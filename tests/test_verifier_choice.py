"""The verifier choice, what a run says about it, and its answers.

Every test here leaves ``conftest.ATTEMPTS`` unchanged wherever nothing is sent.
A stand-in verifier, a stand-in Anthropic client, or the real local verifier
with an ``httpx.MockTransport`` stands in for the model; no test reaches
Anthropic or a local server.

"building sends nothing" is a check of building, not a control on sending.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

import beacon.gate as gate_module
import beacon.mcp_server as mcp_server
import conftest
from beacon import cli, netpolicy
from beacon.checks.base import Check, CheckRegistry, CheckResult
from beacon.gate import (
    NOT_CHECKED_NO_KEY_BASIS,
    NOT_CHECKED_THIS_RELEASE,
    NOT_RUN_NETWORK_OFF_BASIS,
    NOT_RUN_NO_MODEL_BASIS,
    SubmissionGate,
    default_registry,
    not_checked_no_key_summary,
    not_run_network_off_summary,
    not_run_no_model_summary,
)
from beacon.groundtruth.courtlistener import GroundTruthSource
from beacon.provenance import AuditLog
from beacon.schema import (
    Authority,
    CheckClass,
    Determination,
    Finding,
    FindingMode,
    GateStatus,
    Severity,
    VerificationRequest,
    VerificationVerdict,
)
from beacon.verifier.base import (
    Adjudication,
    AnthropicVerifier,
    ModelTier,
    StubVerifier,
    Verifier,
    VerifierIdentity,
)
from beacon.verifier.choose import (
    NoModelVerifier,
    answered_counts,
    answered_since,
    default_verifier,
    model_statement,
)
from beacon.verifier.local import LocalOpenAIVerifier

BRIEF = "The rule is settled. See Jones v. Buchanan, 325 F.3d 520, 527 (4th Cir. 2003)."
LOCAL_URL = "http://127.0.0.1:8080/v1"
LOCAL_MODEL = "local-model-1"
OTHER_STATEMENT = (
    "model: a verifier passed in by the caller, not chosen here; this tool "
    "cannot say where it sends"
)
CLOUD_BLOCK = (
    "CLOUD MODEL: this run sends the brief's position sentences, and the text of "
    "candidate opinions,\nto Anthropic (api.anthropic.com). The text is not "
    "cloaked. Unset BEACON_CLOUD_MODEL to stop this."
)

ENV_VARS = (
    "BEACON_NETWORK",
    "BEACON_OWN_NETWORKS",
    "BEACON_CLOUD_MODEL",
    "BEACON_VERIFIER_API_KEY",
    "BEACON_LOCAL_VERIFIER_URL",
    "BEACON_LOCAL_VERIFIER_MODEL",
    "BEACON_LOCAL_VERIFIER_ALLOW_HOSTS",
    "BEACON_LOCAL_VERIFIER_API_KEY",
    "BEACON_LOCAL_STORE",
    "BEACON_DATA_ROOT",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


class _GroundTruth(GroundTruthSource):
    """A placeholder no check in these tests reaches."""

    name = "test-placeholder"

    async def resolve(self, citation, **kwargs):
        raise AssertionError("no check should resolve in this test")


def _verdict() -> VerificationVerdict:
    return VerificationVerdict(
        status=GateStatus.WARNING,
        findings=[],
        conflict_log=[],
        checks_not_run=[],
        audit_event_id="e1",
    )


def _local_transport(model: str = LOCAL_MODEL, *, content: str = "REASONING: ok\nANSWER: yes"):
    """A MockTransport that answers as a local OpenAI-style server would."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": model,
                "choices": [
                    {"message": {"content": content}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            },
        )

    return httpx.MockTransport(handler)


def _patch_local_transport(monkeypatch, transport) -> None:
    """Make every LocalOpenAIVerifier built in this test send through `transport`."""
    real_init = LocalOpenAIVerifier.__init__

    def init(self, **kwargs):
        kwargs.setdefault("transport", transport)
        real_init(self, **kwargs)

    monkeypatch.setattr(LocalOpenAIVerifier, "__init__", init)


def _set_local(monkeypatch, url: str = LOCAL_URL, model: str = LOCAL_MODEL) -> None:
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_URL", url)
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_MODEL", model)


class _AnthropicClient:
    """A stand-in Anthropic client: no socket, a canned parsed answer."""

    def __init__(self, model: str = "stand-in-1", on_call=None):
        self.model = model
        self.on_call = on_call
        self.calls = 0
        self.messages = self

    async def create(self, **kwargs):
        self.calls += 1
        if self.on_call is not None:
            self.on_call()
        return SimpleNamespace(
            model=self.model,
            usage=SimpleNamespace(input_tokens=1, output_tokens=2),
            content=[
                SimpleNamespace(type="text", text="REASONING: ok\nANSWER: yes")
            ],
        )


def _patch_anthropic(monkeypatch, client) -> None:
    monkeypatch.setattr(AnthropicVerifier, "_get_client", lambda self: client)


def _patch_cli_source(monkeypatch) -> None:
    monkeypatch.setattr(
        cli,
        "shipped_source",
        lambda *a, **k: (_GroundTruth(), {"statement": "store: test"}),
    )


def _patch_mcp_source(monkeypatch) -> None:
    monkeypatch.setattr(
        mcp_server,
        "shipped_source",
        lambda *a, **k: (_GroundTruth(), {"statement": "store: test"}),
    )


def _stub_verify(monkeypatch, adjudications: int = 0) -> None:
    """Replace the gate's run with one that (optionally) asks the verifier."""

    async def verify(self, request):
        for _ in range(adjudications):
            await self._verifier.adjudicate(
                question="q", source_material="s", claim="c"
            )
        return _verdict()

    monkeypatch.setattr(SubmissionGate, "verify", verify)


def _brief(tmp_path) -> "object":
    path = tmp_path / "brief.md"
    path.write_text(BRIEF, encoding="utf-8")
    return path


# --------------------------------------------------------------------------
# The setting, the no-model names, the not-measured sentences
# --------------------------------------------------------------------------


def test_cloud_model_reads_unset_off_and_anthropic(monkeypatch):
    assert netpolicy.cloud_model() is None
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "off")
    assert netpolicy.cloud_model() is None
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    assert netpolicy.cloud_model() == "anthropic"


@pytest.mark.parametrize("value", ["Anthropic", " anthropic", "on", "", "OFF"])
def test_cloud_model_refuses_any_other_value(monkeypatch, value):
    monkeypatch.setenv("BEACON_CLOUD_MODEL", value)
    with pytest.raises(netpolicy.NetworkSettingInvalid) as excinfo:
        netpolicy.cloud_model()
    assert str(excinfo.value) == (
        'BEACON_CLOUD_MODEL must be "anthropic", "openai" or "off" (unset means off); '
        f"got {value!r}"
    )


def test_cloud_model_is_read_on_every_call(monkeypatch):
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "off")
    assert netpolicy.cloud_model() is None
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    assert netpolicy.cloud_model() == "anthropic"


def test_the_no_model_names_and_sentences_are_exact():
    assert netpolicy.NO_MODEL == "BEACON_LOCAL_VERIFIER_URL or BEACON_CLOUD_MODEL"
    assert netpolicy.NO_LOCAL_MODEL_NAME == "BEACON_LOCAL_VERIFIER_MODEL"
    assert netpolicy.NO_LOCAL_MODEL_URL == "BEACON_LOCAL_VERIFIER_URL"
    assert netpolicy.NO_MODEL_SETTINGS == frozenset(
        {netpolicy.NO_MODEL, netpolicy.NO_LOCAL_MODEL_NAME, netpolicy.NO_LOCAL_MODEL_URL}
    )
    assert netpolicy.LOCAL_ADVERSE_UNMEASURED == (
        "This finding came from a local model. This use of a local model for the "
        "adverse-authority check is not measured, so it is never FLAGGED: a "
        "finding that would be FLAGGED reads UNVERIFIED, with the model's note "
        "kept. No accuracy figure applies to it."
    )
    assert netpolicy.LOCAL_ADVERSE_CAPPED_PREFIX == (
        "UNVERIFIED (a local model's suggestion, not measured): "
    )


# --------------------------------------------------------------------------
# The choice
# --------------------------------------------------------------------------


def test_no_setting_gives_the_no_model_verifier():
    before = len(conftest.ATTEMPTS)
    verifier = default_verifier()
    assert isinstance(verifier, NoModelVerifier)
    assert len(conftest.ATTEMPTS) == before  # building sends nothing


def test_a_key_alone_gives_the_no_model_verifier(monkeypatch):
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "sk-test")
    verifier = default_verifier()
    assert isinstance(verifier, NoModelVerifier)


def test_the_cloud_opt_in_builds_the_cloud_verifier(monkeypatch):
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    before = len(conftest.ATTEMPTS)
    verifier = default_verifier()
    assert isinstance(verifier, AnthropicVerifier)
    assert len(conftest.ATTEMPTS) == before  # building sends nothing


def test_both_local_settings_build_the_local_verifier(monkeypatch):
    _set_local(monkeypatch)
    before = len(conftest.ATTEMPTS)
    verifier = default_verifier()
    assert isinstance(verifier, LocalOpenAIVerifier)
    assert verifier.identity.provider == "local"
    assert len(conftest.ATTEMPTS) == before  # building sends nothing


def test_the_local_model_wins_over_the_cloud_opt_in(monkeypatch):
    _set_local(monkeypatch)
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    assert isinstance(default_verifier(), LocalOpenAIVerifier)


@pytest.mark.parametrize(
    ("url", "model", "missing"),
    [
        (LOCAL_URL, None, netpolicy.NO_LOCAL_MODEL_NAME),
        (None, LOCAL_MODEL, netpolicy.NO_LOCAL_MODEL_URL),
    ],
)
def test_a_half_configured_local_model_names_the_missing_one(
    monkeypatch, url, model, missing
):
    if url is not None:
        monkeypatch.setenv("BEACON_LOCAL_VERIFIER_URL", url)
    if model is not None:
        monkeypatch.setenv("BEACON_LOCAL_VERIFIER_MODEL", model)
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    verifier = default_verifier()
    assert isinstance(verifier, NoModelVerifier)
    assert verifier.credential_missing() == missing


def test_the_empty_local_value_counts_as_unset(monkeypatch):
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_URL", "")
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_MODEL", LOCAL_MODEL)
    assert isinstance(default_verifier(), NoModelVerifier)


def test_an_invalid_cloud_setting_raises_even_with_a_local_model(monkeypatch):
    _set_local(monkeypatch)
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "Anthropic")
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        default_verifier()


def test_the_no_model_verifier_reports_no_model(monkeypatch):
    assert NoModelVerifier().credential_missing() == netpolicy.NO_MODEL
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_URL", LOCAL_URL)
    assert NoModelVerifier().credential_missing() == netpolicy.NO_LOCAL_MODEL_NAME
    monkeypatch.delenv("BEACON_LOCAL_VERIFIER_URL")
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_MODEL", LOCAL_MODEL)
    assert NoModelVerifier().credential_missing() == netpolicy.NO_LOCAL_MODEL_URL


def test_the_no_model_verifier_sends_nothing():
    class _Missing:
        async def go(self):
            return await NoModelVerifier().adjudicate(
                question="q", source_material="s", claim="c"
            )

    before = len(conftest.ATTEMPTS)
    with pytest.raises(RuntimeError):
        asyncio.run(_Missing().go())
    assert len(conftest.ATTEMPTS) == before


def test_answered_counts_handles_any_verifier():
    class _Counts:
        answered_models = {"a": 2}

    class _NotADict:
        answered_models = "nope"

    assert answered_counts(_Counts()) == {"a": 2}
    assert answered_counts(_Counts()) is not _Counts.answered_models
    assert answered_counts(_NotADict()) == {}
    assert answered_counts(None) == {}
    assert answered_counts(StubVerifier()) == {}


def test_answered_since_names_only_the_new_ids():
    class _Counts:
        answered_models = {"b": 1, "a": 2}

    assert answered_since(_Counts(), {"a": 1, "b": 1}) == ["a"]
    assert answered_since(_Counts(), {}) == ["a", "b"]
    assert answered_since(None, {}) == []


# --------------------------------------------------------------------------
# What the run says about the model
# --------------------------------------------------------------------------


def _local_verifier(monkeypatch, url=LOCAL_URL, model=LOCAL_MODEL):
    _set_local(monkeypatch, url, model)
    return LocalOpenAIVerifier()


def test_the_none_statement(monkeypatch):
    statement = model_statement(NoModelVerifier())
    assert statement == {
        "verifier": "none",
        "model": "none",
        "sends_to": None,
        "statement": (
            "model: none configured; the model checks are NOT RUN (set "
            "BEACON_LOCAL_VERIFIER_URL and BEACON_LOCAL_VERIFIER_MODEL, or "
            "BEACON_CLOUD_MODEL=anthropic or openai)"
        ),
    }


def test_the_local_statement(monkeypatch):
    statement = model_statement(_local_verifier(monkeypatch))
    assert statement["verifier"] == "local"
    assert statement["model"] == LOCAL_MODEL
    assert statement["sends_to"] == "127.0.0.1"
    assert statement["statement"] == (
        "model: the local model at BEACON_LOCAL_VERIFIER_URL; the brief's "
        "position sentences and the text of candidate opinions go to that "
        "address, and this tool sees only that first hop"
    )


def test_the_local_statement_names_the_unused_cloud_opt_in(monkeypatch):
    _set_local(monkeypatch)
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    statement = model_statement(LocalOpenAIVerifier())
    assert statement["sends_to"] == "127.0.0.1"
    assert statement["statement"].endswith(
        "; BEACON_CLOUD_MODEL=anthropic is set but not used, because the local "
        "model is configured"
    )


def test_the_local_statement_with_the_network_off(monkeypatch):
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_ALLOW_HOSTS", "100.64.0.5")
    verifier = _local_verifier(monkeypatch, url="http://100.64.0.5:9000/v1")
    statement = model_statement(verifier)
    assert statement["sends_to"] is None
    assert statement["statement"] == (
        "model: the local model at BEACON_LOCAL_VERIFIER_URL is not on this "
        "machine, a private range or a range BEACON_OWN_NETWORKS lists, and "
        "BEACON_NETWORK is off; nothing is sent and the model checks are NOT RUN"
    )


def test_the_local_host_is_the_url_hostname_without_a_port(monkeypatch):
    statement = model_statement(_local_verifier(monkeypatch))
    assert statement["sends_to"]
    assert ":" not in (statement["sends_to"] or "")


@pytest.mark.parametrize("key_set", [False, True])
def test_the_cloud_network_off_statement(monkeypatch, key_set):
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    if key_set:
        monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "sk-test")
    v = AnthropicVerifier(tier=ModelTier.REASONING)
    statement = model_statement(v)
    assert statement["verifier"] == "anthropic"
    assert statement["sends_to"] is None
    assert statement["statement"] == (
        "model: Anthropic was chosen by BEACON_CLOUD_MODEL=anthropic, but "
        "BEACON_NETWORK is off; nothing is sent and the model checks are NOT RUN"
    )
    assert statement["model"] == v.identity.model
    assert statement["model"]


def test_the_cloud_no_key_statement(monkeypatch):
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    v = AnthropicVerifier(tier=ModelTier.REASONING)
    statement = model_statement(v)
    assert statement["sends_to"] is None
    assert statement["statement"] == (
        "model: Anthropic was chosen by BEACON_CLOUD_MODEL=anthropic, but "
        "BEACON_VERIFIER_API_KEY is unset; nothing is sent and the model checks "
        "are NOT RUN"
    )
    assert statement["model"] == v.identity.model
    assert statement["model"]


def test_the_cloud_sends_statement(monkeypatch):
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "sk-test")
    v = AnthropicVerifier(tier=ModelTier.REASONING)
    statement = model_statement(v)
    assert statement["sends_to"] == "api.anthropic.com"
    assert statement["statement"] == (
        "model: Anthropic (api.anthropic.com), chosen by "
        "BEACON_CLOUD_MODEL=anthropic; sent: the brief's position sentences, "
        "and the text of candidate opinions; the text is not cloaked"
    )
    assert statement["model"] == v.identity.model
    assert statement["model"]


@pytest.mark.parametrize("verifier", [None, StubVerifier()])
def test_any_other_verifier_gets_the_any_other_statement(verifier):
    assert model_statement(verifier) == {
        "verifier": None if verifier is None else "stub",
        "model": None if verifier is None else "stub-v0",
        "sends_to": None,
        "statement": OTHER_STATEMENT,
    }


class _RaisingIdentity(StubVerifier):
    @property
    def identity(self):
        raise RuntimeError("no identity")


def test_model_statement_does_not_fail_on_a_broken_identity():
    assert model_statement(_RaisingIdentity())["statement"] == OTHER_STATEMENT


# --- the command line ------------------------------------------------------


def test_the_check_cloud_sends_block_is_on_stderr_before_the_client_is_called(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "sk-test")
    _patch_cli_source(monkeypatch)
    seen: dict[str, str] = {}

    def on_call():
        seen["stderr"] = capsys.readouterr().err

    client = _AnthropicClient(on_call=on_call)
    _patch_anthropic(monkeypatch, client)
    _stub_verify(monkeypatch, adjudications=1)

    assert asyncio.run(cli.check(_brief(tmp_path), None, None)) == cli.EXIT_CODES[
        GateStatus.WARNING
    ]
    assert CLOUD_BLOCK in seen["stderr"]


@pytest.mark.parametrize(
    ("env", "adjudications"),
    [
        ({}, 0),
        (
            {
                "BEACON_LOCAL_VERIFIER_URL": LOCAL_URL,
                "BEACON_LOCAL_VERIFIER_MODEL": LOCAL_MODEL,
            },
            1,
        ),
        ({"BEACON_CLOUD_MODEL": "anthropic"}, 0),
        ({"BEACON_NETWORK": "on", "BEACON_VERIFIER_API_KEY": "sk-test"}, 0),
    ],
)
def test_the_cloud_sends_block_is_absent_elsewhere(
    monkeypatch, tmp_path, capsys, env, adjudications
):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    _patch_cli_source(monkeypatch)
    _patch_local_transport(monkeypatch, _local_transport())
    _patch_anthropic(monkeypatch, _AnthropicClient())
    _stub_verify(monkeypatch, adjudications=adjudications)

    asyncio.run(cli.check(_brief(tmp_path), None, None))
    assert "CLOUD MODEL:" not in capsys.readouterr().err


def test_the_check_run_with_no_model_says_none_answered(monkeypatch, tmp_path, capsys):
    _patch_cli_source(monkeypatch)
    _stub_verify(monkeypatch)
    before = len(conftest.ATTEMPTS)

    assert asyncio.run(cli.check(_brief(tmp_path), None, None)) == cli.EXIT_CODES[
        GateStatus.WARNING
    ]

    out = capsys.readouterr().out
    assert (
        "model: none configured; the model checks are NOT RUN (set "
        "BEACON_LOCAL_VERIFIER_URL and BEACON_LOCAL_VERIFIER_MODEL, or "
        "BEACON_CLOUD_MODEL=anthropic or openai)" in out
    )
    assert "model answered: none" in out
    assert len(conftest.ATTEMPTS) == before


def test_the_check_run_with_the_local_model_names_the_answer_and_the_unused_opt_in(
    monkeypatch, tmp_path, capsys
):
    _set_local(monkeypatch)
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    _patch_cli_source(monkeypatch)
    _patch_local_transport(monkeypatch, _local_transport())
    _stub_verify(monkeypatch, adjudications=1)

    asyncio.run(cli.check(_brief(tmp_path), None, None))

    out = capsys.readouterr().out
    assert (
        "model: the local model at BEACON_LOCAL_VERIFIER_URL; the brief's "
        "position sentences and the text of candidate opinions go to that "
        "address, and this tool sees only that first hop; "
        "BEACON_CLOUD_MODEL=anthropic is set but not used, because the local "
        "model is configured" in out
    )
    assert f"model answered: {LOCAL_MODEL}" in out


def test_the_check_run_with_the_cloud_model_names_the_stand_ins_answer(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "sk-test")
    _patch_cli_source(monkeypatch)
    _patch_anthropic(monkeypatch, _AnthropicClient(model="stand-in-7"))
    _stub_verify(monkeypatch, adjudications=1)

    asyncio.run(cli.check(_brief(tmp_path), None, None))

    out = capsys.readouterr().out
    assert "model answered: stand-in-7" in out


def test_the_deterministic_note_names_the_missing_setting(monkeypatch, tmp_path, capsys):
    _patch_cli_source(monkeypatch)
    _stub_verify(monkeypatch)

    asyncio.run(cli.check(_brief(tmp_path), None, None))

    err = capsys.readouterr().err
    assert (
        "note: no model will run (BEACON_LOCAL_VERIFIER_URL or BEACON_CLOUD_MODEL) "
        "— running citation existence, quote integrity and citation date only"
        in err
    )


def test_the_invalid_cloud_value_is_a_usage_error_in_check(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "Anthropic")
    _patch_cli_source(monkeypatch)
    _stub_verify(monkeypatch)
    before = len(conftest.ATTEMPTS)

    assert asyncio.run(cli.check(_brief(tmp_path), None, None)) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        'refusing to run: BEACON_CLOUD_MODEL must be "anthropic", "openai" or "off" '
        "(unset means off); got 'Anthropic'\n"
    )
    assert len(conftest.ATTEMPTS) == before


def test_a_refused_local_address_is_a_usage_error_in_check(
    monkeypatch, tmp_path, capsys
):
    _set_local(monkeypatch, url="http://localhost:8080/v1")
    _patch_cli_source(monkeypatch)
    _stub_verify(monkeypatch)
    before = len(conftest.ATTEMPTS)

    assert asyncio.run(cli.check(_brief(tmp_path), None, None)) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("refusing to run: address rule")
    assert "localhost" in captured.err
    assert len(conftest.ATTEMPTS) == before


def test_build_gate_refuses_an_invalid_cloud_value(monkeypatch, tmp_path):
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "on")
    _patch_mcp_source(monkeypatch)
    before = len(conftest.ATTEMPTS)
    with pytest.raises(netpolicy.NetworkSettingInvalid) as excinfo:
        mcp_server.build_gate(audit_path=str(tmp_path / "a.jsonl"))
    assert "BEACON_CLOUD_MODEL" in str(excinfo.value)
    assert len(conftest.ATTEMPTS) == before


# --- the MCP server --------------------------------------------------------


class _AdjudicatingCheck(Check):
    """A reasoning check that asks the gate's own verifier once."""

    check_class = CheckClass.ADVERSE_AUTHORITY_OMISSION
    tier = ModelTier.REASONING
    mode = FindingMode.FLAG

    async def run(self, claims, ctx):
        await ctx.verifier.adjudicate(question="q", source_material="s", claim="c")
        return CheckResult.of(
            [
                Finding(
                    check=self.check_class,
                    determination=Determination.NOT_APPLICABLE,
                    mode=FindingMode.FLAG,
                    summary="nothing adverse",
                    basis="the stand-in examined the candidates",
                )
            ]
        )


def _mcp_gate(tmp_path, verifier):
    registry = CheckRegistry()
    registry.register(_AdjudicatingCheck())
    audit = AuditLog(tmp_path / "mcp-audit.jsonl")
    gate = SubmissionGate(
        registry=registry,
        ground_truth=_GroundTruth(),
        verifier=verifier,
        audit=audit,
    )
    return gate, audit


def _wire_mcp(monkeypatch, gate, audit):
    monkeypatch.setitem(mcp_server._SOURCES, "courtlistener", lambda: gate)
    monkeypatch.setattr(mcp_server, "_audit", audit)


def test_mcp_run_with_no_model_names_none(monkeypatch, tmp_path):
    gate, audit = _mcp_gate(tmp_path, NoModelVerifier())
    _wire_mcp(monkeypatch, gate, audit)
    before = len(conftest.ATTEMPTS)

    out = asyncio.run(mcp_server._run("The text.", None, None, None))

    assert out["model"]["verifier"] == "none"
    assert out["model"]["answered_by"] == []
    assert out["model"]["sends_to"] is None
    assert len(conftest.ATTEMPTS) == before


def test_mcp_run_with_the_local_model_names_the_answer(monkeypatch, tmp_path):
    _set_local(monkeypatch)
    _patch_local_transport(monkeypatch, _local_transport())
    gate, audit = _mcp_gate(tmp_path, default_verifier())
    _wire_mcp(monkeypatch, gate, audit)

    out = asyncio.run(mcp_server._run("The text.", None, None, None))

    assert out["model"]["verifier"] == "local"
    assert out["model"]["sends_to"] == "127.0.0.1"
    assert out["model"]["answered_by"] == [LOCAL_MODEL]
    assert "the local model at BEACON_LOCAL_VERIFIER_URL" in out["model"]["statement"]


def test_mcp_run_with_a_cloud_stand_in_counts_both_calls_on_one_gate(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "sk-test")
    _patch_anthropic(monkeypatch, _AnthropicClient(model="stand-in-9"))
    gate, audit = _mcp_gate(tmp_path, default_verifier())
    _wire_mcp(monkeypatch, gate, audit)

    first = asyncio.run(mcp_server._run("The text.", None, None, None))
    second = asyncio.run(mcp_server._run("The text.", None, None, None))

    assert first["model"]["answered_by"] == ["stand-in-9"]
    assert second["model"]["answered_by"] == ["stand-in-9"]
    assert first["model"]["sends_to"] == "api.anthropic.com"


@pytest.mark.parametrize(
    "call",
    [
        lambda: mcp_server.verify("The text."),
        lambda: mcp_server.verify_filing("The text."),
        lambda: mcp_server.verify_citations("The text."),
        lambda: mcp_server.verify_adverse_authority("The text.", "ca9"),
    ],
)
def test_each_tool_that_uses_run_returns_model(monkeypatch, tmp_path, call):
    gate, audit = _mcp_gate(tmp_path, NoModelVerifier())
    _wire_mcp(monkeypatch, gate, audit)

    out = asyncio.run(call())
    assert "model" in out
    assert out["model"]["answered_by"] == []


# --- doctor ----------------------------------------------------------------


def _doctor_env_off(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))


def test_doctor_with_no_model(monkeypatch, tmp_path, capsys):
    _doctor_env_off(monkeypatch, tmp_path)
    before = len(conftest.ATTEMPTS)

    assert asyncio.run(cli.doctor()) == 1

    out = capsys.readouterr().out
    assert (
        "[ warn ] model: none configured; the model checks are NOT RUN (set "
        "BEACON_LOCAL_VERIFIER_URL and BEACON_LOCAL_VERIFIER_MODEL, or "
        "BEACON_CLOUD_MODEL=anthropic or openai)" in out
    )
    assert (
        "needs CourtListener + a model (local, or BEACON_CLOUD_MODEL=anthropic or openai)"
        in out
    )
    assert (
        "export BEACON_CLOUD_MODEL=anthropic   # a key alone sends nothing" in out
    )
    assert len(conftest.ATTEMPTS) == before


def test_doctor_with_a_key_and_no_opt_in(monkeypatch, tmp_path, capsys):
    _doctor_env_off(monkeypatch, tmp_path)
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "sk-test")
    before = len(conftest.ATTEMPTS)

    assert asyncio.run(cli.doctor()) == 1

    out = capsys.readouterr().out
    assert "[ warn ] model: none configured;" in out
    assert "export BEACON_CLOUD_MODEL" not in out
    assert len(conftest.ATTEMPTS) == before


def test_doctor_with_the_cloud_opted_in_and_the_network_off(monkeypatch, tmp_path, capsys):
    _doctor_env_off(monkeypatch, tmp_path)
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    monkeypatch.setenv("BEACON_NETWORK", "off")

    assert asyncio.run(cli.doctor()) == 1

    out = capsys.readouterr().out
    assert (
        "[ warn ] model: Anthropic was chosen by BEACON_CLOUD_MODEL=anthropic, "
        "but BEACON_NETWORK is off;" in out
    )
    assert "export BEACON_CLOUD_MODEL" not in out


def test_doctor_with_the_local_model(monkeypatch, tmp_path, capsys):
    _doctor_env_off(monkeypatch, tmp_path)
    _set_local(monkeypatch)

    assert asyncio.run(cli.doctor()) == 1

    out = capsys.readouterr().out
    assert (
        "[  ok  ] model: the local model at BEACON_LOCAL_VERIFIER_URL;" in out
    )


# --------------------------------------------------------------------------
# The gate
# --------------------------------------------------------------------------


def _gate_registry(calls: list | None = None):
    """The real arena, every check's run replaced and recorded."""
    registry = default_registry()
    calls = calls if calls is not None else []
    for check in registry.all():
        cls = check.check_class

        async def run(claims, ctx, _cls=cls):
            calls.append(_cls)
            return CheckResult.of(
                [
                    Finding(
                        check=_cls,
                        determination=Determination.NOT_APPLICABLE,
                        summary=f"{_cls}: nothing to examine",
                        basis="test stub",
                    )
                ]
            )

        check.run = run
    return registry, calls


def _run_gate(tmp_path, verifier, registry=None):
    audit_path = tmp_path / "gate-audit.jsonl"
    gate = SubmissionGate(
        registry=registry if registry is not None else _gate_registry()[0],
        ground_truth=_GroundTruth(),
        verifier=verifier,
        audit=AuditLog(audit_path),
    )
    verdict = asyncio.run(
        gate.verify(VerificationRequest(output_text=BRIEF))
    )
    return verdict, AuditLog(audit_path)


@pytest.mark.parametrize(
    ("env", "missing"),
    [
        ({}, netpolicy.NO_MODEL),
        (
            {"BEACON_LOCAL_VERIFIER_URL": LOCAL_URL},
            netpolicy.NO_LOCAL_MODEL_NAME,
        ),
        (
            {"BEACON_LOCAL_VERIFIER_MODEL": LOCAL_MODEL},
            netpolicy.NO_LOCAL_MODEL_URL,
        ),
    ],
)
def test_the_no_model_row_for_each_missing_setting(
    monkeypatch, tmp_path, env, missing
):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    registry, calls = _gate_registry()

    verdict, audit = _run_gate(tmp_path, NoModelVerifier(), registry)

    rows = [
        f for f in verdict.findings
        if f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION
    ]
    assert len(rows) == 1, [f.summary for f in rows]
    assert rows[0].determination is Determination.UNVERIFIED
    assert rows[0].reached is False
    assert rows[0].summary == not_run_no_model_summary(
        CheckClass.ADVERSE_AUTHORITY_OMISSION, missing
    )
    assert rows[0].basis == NOT_RUN_NO_MODEL_BASIS
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION not in calls
    payloads = [r.payload for r in audit]
    assert any(
        p.get("check") == str(CheckClass.ADVERSE_AUTHORITY_OMISSION)
        and p.get("status") == "not_run_no_model"
        and p.get("credential") == missing
        for p in payloads
    ), payloads


@pytest.mark.parametrize("key_set", [False, True])
def test_build_gate_with_the_cloud_opted_in_and_the_network_off(
    monkeypatch, tmp_path, key_set
):
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    if key_set:
        monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "sk-test")
    _patch_mcp_source(monkeypatch)
    before = len(conftest.ATTEMPTS)
    gate, audit = mcp_server.build_gate(audit_path=str(tmp_path / "a.jsonl"))

    client_calls = []
    monkeypatch.setattr(
        AnthropicVerifier, "_get_client", lambda self: client_calls.append(1)
    )

    registry, calls = _gate_registry()
    gate._registry = registry
    verdict = asyncio.run(gate.verify(VerificationRequest(output_text=BRIEF)))

    rows = [
        f for f in verdict.findings
        if f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION
    ]
    assert rows and all(
        f.summary == not_run_network_off_summary(CheckClass.ADVERSE_AUTHORITY_OMISSION)
        for f in rows
    )
    assert all(f.basis == NOT_RUN_NETWORK_OFF_BASIS for f in rows)
    assert client_calls == []
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION not in calls
    assert len(conftest.ATTEMPTS) == before


def test_build_gate_with_the_real_local_verifier_at_a_refused_address(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_URL", "http://100.64.0.5:9000/v1")
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_MODEL", LOCAL_MODEL)
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_ALLOW_HOSTS", "100.64.0.5")
    _patch_mcp_source(monkeypatch)
    before = len(conftest.ATTEMPTS)
    gate, audit = mcp_server.build_gate(audit_path=str(tmp_path / "a.jsonl"))
    registry, calls = _gate_registry()
    gate._registry = registry

    verdict = asyncio.run(gate.verify(VerificationRequest(output_text=BRIEF)))

    rows = [
        f for f in verdict.findings
        if f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION
    ]
    assert rows
    assert all(
        f.summary == not_run_network_off_summary(CheckClass.ADVERSE_AUTHORITY_OMISSION)
        for f in rows
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION not in calls
    assert len(conftest.ATTEMPTS) == before


def test_the_no_key_row_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    monkeypatch.setattr(
        AnthropicVerifier, "_get_client", lambda self: pytest.fail("client built")
    )
    registry, calls = _gate_registry()

    verdict, audit = _run_gate(
        tmp_path, AnthropicVerifier(tier=ModelTier.REASONING), registry
    )

    rows = [
        f for f in verdict.findings
        if f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION
    ]
    assert rows
    assert all(
        f.summary == not_checked_no_key_summary(CheckClass.ADVERSE_AUTHORITY_OMISSION)
        for f in rows
    )
    assert all(f.basis == NOT_CHECKED_NO_KEY_BASIS for f in rows)
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION not in calls


def test_the_check_executed_event_names_the_verifier_and_answers(tmp_path):
    registry, calls = _gate_registry()
    verdict, audit = _run_gate(tmp_path, StubVerifier(), registry)

    reasoning = [
        r.payload for r in audit
        if r.payload.get("check") == str(CheckClass.ADVERSE_AUTHORITY_OMISSION)
        and r.payload.get("status") == "ok"
    ]
    assert len(reasoning) == 1, [r.payload for r in audit]
    assert reasoning[0]["verifier"] == "stub"
    assert reasoning[0]["model"] == "stub-v0"
    assert reasoning[0]["answered_by"] == []

    fixed = [
        r.payload for r in audit
        if r.payload.get("check") == str(CheckClass.CITATION_EXISTENCE)
        and r.payload.get("status") == "ok"
    ]
    assert fixed
    for payload in fixed:
        assert "verifier" not in payload
        assert "model" not in payload
        assert "answered_by" not in payload


def test_the_real_local_verifier_counts_each_reply_once(monkeypatch):
    _set_local(monkeypatch)
    transport = _local_transport()
    verifier = LocalOpenAIVerifier(transport=transport)
    before = len(conftest.ATTEMPTS)

    for _ in range(2):
        asyncio.run(
            verifier.adjudicate(question="q", source_material="s", claim="c")
        )

    assert verifier.answered_models == {LOCAL_MODEL: 2}
    assert answered_since(verifier, {}) == [LOCAL_MODEL]
    assert answered_since(verifier, {LOCAL_MODEL: 1}) == [LOCAL_MODEL]
    assert len(conftest.ATTEMPTS) == before


def test_the_real_cloud_verifier_counts_only_a_non_empty_response_model(monkeypatch):
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "sk-test")
    verifier = AnthropicVerifier(tier=ModelTier.REASONING)

    _patch_anthropic(monkeypatch, _AnthropicClient(model="named-model"))
    asyncio.run(verifier.adjudicate(question="q", source_material="s", claim="c"))
    _patch_anthropic(monkeypatch, _AnthropicClient(model=""))
    asyncio.run(verifier.adjudicate(question="q", source_material="s", claim="c"))

    assert verifier.answered_models == {"named-model": 1}
    assert answered_since(verifier, {}) == ["named-model"]


def _adverse_findings():
    return [
        Finding(
            check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
            claim_id="c1",
            determination=Determination.FLAGGED,
            mode=FindingMode.FLAG,
            severity=Severity.BLOCKING,
            summary="the brief omits Smith v. Jones",
            basis="the search found a binding adverse case the brief never cites",
            model_notes="the model's own words",
        ),
        Finding(
            check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
            claim_id="c2",
            determination=Determination.VERIFIED,
            mode=FindingMode.FLAG,
            summary="the brief cites what it should",
            basis="every candidate was cited",
            checked_against=[
                Authority(citation="1 U.S. 1", retrieved_from="test-corpus")
            ],
        ),
        Finding(
            check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
            claim_id="c3",
            determination=Determination.UNVERIFIED,
            mode=FindingMode.FLAG,
            reached=False,
            summary="could not read the candidate",
            basis="the opinion text was unavailable",
        ),
    ]


class _LocalIdentityStub(StubVerifier):
    def __init__(self):
        super().__init__()
        self.answered_models: dict[str, int] = {}

    @property
    def identity(self):
        return VerifierIdentity(
            provider="local", model="stub-local", tier=ModelTier.REASONING
        )

    async def adjudicate(
        self, *, question, source_material, claim, max_tokens=1024
    ):
        self.answered_models["stub-local-answer"] = (
            self.answered_models.get("stub-local-answer", 0) + 1
        )
        return Adjudication(answer="yes", reasoning="stub")


def _adverse_registry(findings):
    class _Adverse(Check):
        check_class = CheckClass.ADVERSE_AUTHORITY_OMISSION
        tier = ModelTier.REASONING
        mode = FindingMode.FLAG

        async def run(self, claims, ctx):
            await ctx.verifier.adjudicate(
                question="q", source_material="s", claim="c"
            )
            return CheckResult.of(list(findings))

    registry = CheckRegistry()
    registry.register(_Adverse())
    return registry


def test_a_local_models_adverse_finding_is_never_flagged(tmp_path):
    verdict, audit = _run_gate(
        tmp_path, _LocalIdentityStub(), _adverse_registry(_adverse_findings())
    )

    rows = [
        f for f in verdict.findings
        if f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION
    ]
    assert len(rows) == 3
    assert all(f.determination is not Determination.FLAGGED for f in rows)
    capped = rows[0]
    assert capped.determination is Determination.UNVERIFIED
    assert capped.summary.startswith(netpolicy.LOCAL_ADVERSE_CAPPED_PREFIX)
    assert capped.reached is True
    assert capped.severity is None
    assert capped.model_notes == "the model's own words"
    assert capped.mode is FindingMode.FLAG
    assert capped.claim_id == "c1"
    for finding in rows:
        assert finding.basis.endswith(netpolicy.LOCAL_ADVERSE_UNMEASURED)

    events = [
        r.payload for r in audit
        if r.payload.get("check") == str(CheckClass.ADVERSE_AUTHORITY_OMISSION)
        and r.payload.get("status") == "ok"
    ]
    assert len(events) == 1
    assert events[0]["flagged"] == 0


class _IdentityStub(StubVerifier):
    """A test double that reports the given provider and model."""

    def __init__(self, provider, model):
        super().__init__()
        self._pair = (provider, model)

    @property
    def identity(self):
        return VerifierIdentity(
            provider=self._pair[0], model=self._pair[1], tier=ModelTier.REASONING
        )


def _adverse_rows(verdict):
    return [
        f for f in verdict.findings
        if f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION
    ]


@pytest.mark.parametrize(
    "provider, model", sorted(gate_module.ADVERSE_MEASURED_VERIFIERS)
)
def test_a_measured_verifiers_adverse_finding_is_unchanged(tmp_path, provider, model):
    verdict, _ = _run_gate(
        tmp_path, _IdentityStub(provider, model), _adverse_registry(_adverse_findings())
    )

    rows = _adverse_rows(verdict)
    assert [f.determination for f in rows] == [
        Determination.FLAGGED,
        Determination.VERIFIED,
        Determination.UNVERIFIED,
    ]
    for finding in rows:
        assert not finding.basis.endswith(netpolicy.LOCAL_ADVERSE_UNMEASURED)
        assert "is not measured" not in finding.basis


def test_the_measured_list_is_the_anthropic_default_and_gpt_6_2_sol():
    expected = frozenset(
        {
            ("anthropic", AnthropicVerifier.DEFAULT_MODELS[ModelTier.REASONING]),
            ("openai", "gpt-6.2-sol"),
        }
    )
    assert expected == gate_module.ADVERSE_MEASURED_VERIFIERS


@pytest.mark.parametrize(
    "provider, model",
    [
        ("openai", "gpt-any"),  # a new cloud provider, before its measurement
        ("openai", "gpt-6.2-sol-2027-01-01"),  # a dated name is a different entry
        ("openai", "gpt-6.2-astra"),  # another model of a measured provider
        ("stub", "stub-v0"),  # the plain test double
        ("caller", "x"),  # any unknown provider
        ("anthropic", "claude-some-other-model"),  # another model of a listed provider
    ],
)
def test_an_unmeasured_verifiers_adverse_finding_is_capped(tmp_path, provider, model):
    verdict, audit = _run_gate(
        tmp_path, _IdentityStub(provider, model), _adverse_registry(_adverse_findings())
    )

    rows = _adverse_rows(verdict)
    assert len(rows) == 3
    assert all(f.determination is not Determination.FLAGGED for f in rows)
    capped = rows[0]
    assert capped.determination is Determination.UNVERIFIED
    assert capped.summary.startswith(netpolicy.UNMEASURED_ADVERSE_CAPPED_PREFIX)
    assert capped.severity is None and capped.reached is True
    assert capped.model_notes == "the model's own words"
    sentence = netpolicy.UNMEASURED_ADVERSE.format(model=f"{provider}/{model}")
    for finding in rows:
        assert finding.basis.endswith(sentence)
    events = [
        r.payload for r in audit
        if r.payload.get("check") == str(CheckClass.ADVERSE_AUTHORITY_OMISSION)
        and r.payload.get("status") == "ok"
    ]
    assert len(events) == 1 and events[0]["flagged"] == 0


def test_a_verifier_whose_identity_raises_is_capped(tmp_path):
    class _NoIdentity(StubVerifier):
        @property
        def identity(self):
            raise RuntimeError("no identity")

    findings = _cap_unmeasured(_NoIdentity(), _adverse_findings())
    assert findings[0].determination is Determination.UNVERIFIED
    assert findings[0].basis.endswith(
        netpolicy.UNMEASURED_ADVERSE.format(model="a verifier with no readable identity")
    )


def _cap_unmeasured(verifier, findings):
    return gate_module._cap_unmeasured_adverse_findings(
        CheckClass.ADVERSE_AUTHORITY_OMISSION, verifier, list(findings)
    )


def test_the_sentence_is_not_added_to_another_check_from_a_local_model(tmp_path):
    class _Existence(Check):
        check_class = CheckClass.CITATION_EXISTENCE
        tier = ModelTier.FIXED_FORM

        async def run(self, claims, ctx):
            return CheckResult.of(
                [
                    Finding(
                        check=self.check_class,
                        determination=Determination.UNVERIFIED,
                        summary="not found",
                        basis="the corpus does not hold it",
                    )
                ]
            )

    registry = CheckRegistry()
    registry.register(_Existence())
    verdict, _ = _run_gate(tmp_path, _LocalIdentityStub(), registry)

    rows = [
        f for f in verdict.findings
        if f.check is CheckClass.CITATION_EXISTENCE
    ]
    assert rows
    for finding in rows:
        assert not finding.basis.endswith(netpolicy.LOCAL_ADVERSE_UNMEASURED)


def test_a_local_adverse_run_with_no_finding_carries_no_sentence(tmp_path):
    verdict, _ = _run_gate(tmp_path, _LocalIdentityStub(), _adverse_registry([]))

    assert not any(
        f.basis.endswith(netpolicy.LOCAL_ADVERSE_UNMEASURED)
        for f in verdict.findings
    )


# --------------------------------------------------------------------------
# The record: the three keys live only in the machine-readable block
# --------------------------------------------------------------------------


def _split_jsonl(text: str) -> tuple[str, str, str]:
    start = text.index("```jsonl")
    end = text.index("```", start + len("```jsonl"))
    return text[:start], text[start:end], text[end:]


def _prune(records):
    return [
        record.model_copy(
            update={
                "payload": {
                    key: value
                    for key, value in record.payload.items()
                    if key not in ("verifier", "model", "answered_by")
                }
            }
        )
        for record in records
    ]


def test_the_record_names_the_answers_inside_the_jsonl_block_only(tmp_path):
    from beacon.verification_record import render_verification_record

    verdict, audit = _run_gate(
        tmp_path, _LocalIdentityStub(), _adverse_registry(_adverse_findings())
    )
    records = audit.records_for(
        next(r.correlation_id for r in audit if r.event_id == verdict.audit_event_id)
    )

    def render(chain):
        return render_verification_record(
            verdict,
            chain,
            document_digest="ab" * 32,
            filing="Motion for Summary Judgment",
            case_caption="Anderson v. Coastal Freight Lines",
            forum="U.S. District Court, W.D. Washington (wawd)",
            corpus_snapshot="a9e8bb2cfc0be99d",
            coverage_edition="2026-08-26",
        )

    with_keys = render(records)
    without_keys = render(_prune(records))

    before, block, after = _split_jsonl(with_keys)
    assert "answered_by" in block
    assert "the local model" in block or "stub-local" in block
    assert "answered_by" not in before
    assert "answered_by" not in after
    assert "stub-local" in block
    assert "stub-local" not in before
    assert "stub-local" not in after

    before_2, _, after_2 = _split_jsonl(without_keys)
    assert (before, after) == (before_2, after_2)
