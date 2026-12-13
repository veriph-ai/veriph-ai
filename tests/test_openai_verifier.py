"""The OpenAI cloud verifier (verifier/openai_cloud.py), against an in-process
transport: nothing here reaches a network, and the key is a dummy string.

What is pinned: it is chosen only by BEACON_CLOUD_MODEL=openai; it reads its own
key and model and no other variable; it sends to one fixed address; the network
switch stops it before anything is sent; the request shape; the reply parse and
its abstentions; the key never appears in an error; and its adverse findings are
capped until the gate's measured list holds its (provider, model).
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from beacon import cli, netpolicy
from beacon import gate as gate_module
from beacon.schema import CheckClass, Determination, Finding, FindingMode, Severity
from beacon.verifier.base import IndependenceViolation, VerifierNoAnswer
from beacon.verifier.choose import NoModelVerifier, default_verifier, model_statement
from beacon.verifier.local import LocalOpenAIVerifier, _user_message
from beacon.verifier.openai_cloud import (
    KEY_ENV,
    MODEL_ENV,
    OPENAI_MIN_REPLY_TOKENS,
    OpenAICloudVerifier,
)
from test_token_command import _stub_doctor_lookups

KEY = "sk-dummy-0123456789"
MODEL = "gpt-test"
ENDPOINT = "https://api.openai.com/v1/chat/completions"

ENV_VARS = (
    "BEACON_NETWORK",
    "BEACON_CLOUD_MODEL",
    "BEACON_VERIFIER_API_KEY",
    "BEACON_LOCAL_VERIFIER_URL",
    "BEACON_LOCAL_VERIFIER_MODEL",
    "BEACON_LOCAL_VERIFIER_ALLOW_HOSTS",
    "BEACON_LOCAL_VERIFIER_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    KEY_ENV,
    MODEL_ENV,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _on(monkeypatch, *, key=KEY, model=MODEL, network="on"):
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "openai")
    if network is not None:
        monkeypatch.setenv("BEACON_NETWORK", network)
    if key is not None:
        monkeypatch.setenv(KEY_ENV, key)
    if model is not None:
        monkeypatch.setenv(MODEL_ENV, model)


def _reply(content="REASONING: the source says so.\nANSWER: ADVERSE", *, model=MODEL,
           finish="stop", status=200):
    body = {
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
    }
    return httpx.Response(status, json=body)


class _Transport(httpx.AsyncBaseTransport):
    def __init__(self, respond):
        self.requests: list[httpx.Request] = []
        self._respond = respond

    async def handle_async_request(self, request):
        self.requests.append(request)
        return self._respond(request)


def _ask(verifier, max_tokens=256):
    return asyncio.run(
        verifier.adjudicate(question="Q?", source_material="SOURCE TEXT", claim="CLAIM",
                            max_tokens=max_tokens)
    )


# ------------------------------------------------------------------ the choice


def test_it_is_chosen_only_by_the_setting(monkeypatch):
    monkeypatch.setenv(KEY_ENV, KEY)
    monkeypatch.setenv(MODEL_ENV, MODEL)
    assert isinstance(default_verifier(), NoModelVerifier)  # a key alone sends nothing
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "openai")
    assert isinstance(default_verifier(), OpenAICloudVerifier)
    assert netpolicy.cloud_model() == "openai"


def test_a_configured_local_model_wins(monkeypatch):
    _on(monkeypatch)
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_MODEL", "m")
    v = default_verifier()
    assert type(v) is LocalOpenAIVerifier
    assert "BEACON_CLOUD_MODEL=openai is set but not used" in model_statement(v)["statement"]


def test_it_reads_its_own_key_and_no_other(monkeypatch):
    _on(monkeypatch, key=None)
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", KEY)
    v = default_verifier()
    assert v.credential_missing() == KEY_ENV
    with pytest.raises(IndependenceViolation, match=KEY_ENV):
        _ask(v)


def test_the_model_has_no_default(monkeypatch):
    _on(monkeypatch, model=None)
    assert default_verifier().credential_missing() == MODEL_ENV


@pytest.mark.parametrize("bad", ["sk-\x7fx", "sk-é", "sk-\x1fx"])
def test_a_key_that_cannot_be_sent_is_refused_when_built(monkeypatch, bad):
    _on(monkeypatch, key=bad)
    with pytest.raises(ValueError, match=f"{KEY_ENV} must be all ASCII"):
        default_verifier()


def test_a_model_name_that_cannot_be_printed_is_refused_when_built(monkeypatch):
    _on(monkeypatch, model="gpt 5; rm")
    with pytest.raises(ValueError, match=MODEL_ENV):
        default_verifier()


# ------------------------------------------------------------- the network switch


@pytest.mark.parametrize("network", [None, "off"])
def test_with_the_network_off_nothing_is_sent(monkeypatch, network):
    _on(monkeypatch, network=network)
    transport = _Transport(lambda r: _reply())
    v = OpenAICloudVerifier(transport=transport)
    assert v.credential_missing() == netpolicy.NETWORK_ENV
    with pytest.raises(RuntimeError, match="BEACON_NETWORK"):
        _ask(v)
    assert transport.requests == []
    assert model_statement(v)["sends_to"] is None


# ------------------------------------------------------------------ the request


def test_one_fixed_address_its_own_key_and_the_request_shape(monkeypatch):
    _on(monkeypatch)
    transport = _Transport(lambda r: _reply())
    v = OpenAICloudVerifier(transport=transport)
    adj = _ask(v)

    assert adj.answer == "ADVERSE" and adj.reasoning == "the source says so."
    (request,) = transport.requests
    assert str(request.url) == ENDPOINT
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["model"] == MODEL
    assert body["max_completion_tokens"] == OPENAI_MIN_REPLY_TOKENS  # 256 raised to the floor
    assert "max_tokens" not in body and "temperature" not in body
    assert body["messages"][1]["content"] == _user_message(
        question="Q?", claim="CLAIM", source_material="SOURCE TEXT")
    assert v.input_tokens == 11 and v.output_tokens == 7
    assert v.cost_usd is None  # no price recorded: never zero
    assert v.answered_models == {MODEL: 1}


def test_a_larger_caller_budget_is_kept(monkeypatch):
    _on(monkeypatch)
    transport = _Transport(lambda r: _reply())
    _ask(OpenAICloudVerifier(transport=transport), max_tokens=OPENAI_MIN_REPLY_TOKENS + 1)
    assert json.loads(transport.requests[0].content)["max_completion_tokens"] == OPENAI_MIN_REPLY_TOKENS + 1


def test_a_dated_snapshot_of_the_model_counts_and_is_recorded(monkeypatch):
    _on(monkeypatch)
    v = OpenAICloudVerifier(transport=_Transport(lambda r: _reply(model=MODEL + "-2026-11-30")))
    assert _ask(v).answer == "ADVERSE"
    assert v.answered_models == {MODEL + "-2026-11-30": 1}


@pytest.mark.parametrize("other", ["gpt-other", MODEL + "-mini", MODEL + "-2026-11", "x" + MODEL])
def test_another_model_is_an_abstention(monkeypatch, other):
    _on(monkeypatch)
    v = OpenAICloudVerifier(transport=_Transport(lambda r: _reply(model=other)))
    with pytest.raises(VerifierNoAnswer) as e:
        _ask(v)
    assert e.value.kind == "model_mismatch"


def test_a_redirect_is_not_followed(monkeypatch):
    _on(monkeypatch)
    transport = _Transport(lambda r: httpx.Response(307, headers={"location": "https://example.com/x"}))
    with pytest.raises(VerifierNoAnswer) as e:
        _ask(OpenAICloudVerifier(transport=transport))
    assert e.value.kind == "redirect" and len(transport.requests) == 1


@pytest.mark.parametrize("status", [401, 429, 500])
def test_an_error_never_carries_the_key_or_the_text(monkeypatch, status):
    _on(monkeypatch)
    echo = {"error": {"message": f"bad key {KEY} for SOURCE TEXT"}}
    v = OpenAICloudVerifier(transport=_Transport(lambda r: httpx.Response(status, json=echo)))
    with pytest.raises(VerifierNoAnswer) as e:
        _ask(v)
    assert e.value.kind == "http_status"
    for shown in (str(e.value), repr(e.value)):
        assert KEY not in shown and "SOURCE TEXT" not in shown
    assert e.value.__context__ is None


def test_a_reply_cut_at_the_budget_is_an_abstention(monkeypatch):
    _on(monkeypatch)
    v = OpenAICloudVerifier(transport=_Transport(lambda r: _reply(finish="length")))
    with pytest.raises(VerifierNoAnswer) as e:
        _ask(v)
    assert e.value.kind == "length"


# ------------------------------------------------------------ what it says it sends


def test_the_statement_names_the_host_the_model_and_what_is_sent(monkeypatch):
    _on(monkeypatch)
    s = model_statement(default_verifier(), reported_speech=False)
    assert s == {
        "verifier": "openai",
        "model": MODEL,
        "sends_to": "api.openai.com",
        "statement": (
            f"model: OpenAI (api.openai.com), model {MODEL}, chosen by "
            "BEACON_CLOUD_MODEL=openai; sent: the brief's position sentences, and "
            "the text of candidate opinions; the text is not cloaked"
        ),
    }


def test_the_statement_with_the_key_unset_says_nothing_is_sent(monkeypatch):
    _on(monkeypatch, key=None)
    s = model_statement(default_verifier(), reported_speech=False)
    assert s["sends_to"] is None
    assert s["statement"] == (
        f"model: OpenAI was chosen by BEACON_CLOUD_MODEL=openai, but {KEY_ENV} is "
        "unset; nothing is sent and the model checks are NOT RUN"
    )


def test_check_prints_the_cloud_notice_before_the_gate_runs(monkeypatch, tmp_path, capsys):
    _on(monkeypatch)
    monkeypatch.setattr(cli, "shipped_source", lambda *a, **k: (object(), {"statement": "store: test"}))

    class _Stop(Exception):
        pass

    async def verify(self, request):
        raise _Stop

    monkeypatch.setattr(gate_module.SubmissionGate, "verify", verify)
    brief = tmp_path / "brief.md"
    brief.write_text("The court held X. Smith v. Jones, 1 U.S. 1 (1900).\n", encoding="utf-8")
    with pytest.raises(_Stop):
        asyncio.run(cli.check(brief, None, None))
    assert (
        "CLOUD MODEL: this run sends the brief's position sentences, and the text of "
        "candidate opinions,\nto OpenAI (api.openai.com). The text is not cloaked. "
        "Unset BEACON_CLOUD_MODEL to stop this."
    ) in capsys.readouterr().err


# --------------------------------------------------------------------- the cap


def test_its_adverse_findings_are_capped_until_measured(monkeypatch):
    _on(monkeypatch)
    v = default_verifier()
    flagged = Finding(
        check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
        determination=Determination.FLAGGED,
        severity=Severity.ADVISORY,
        mode=FindingMode.FLAG,
        summary="binding and contrary",
        basis="the model judged it",
    )
    (capped,) = gate_module._cap_unmeasured_adverse_findings(
        CheckClass.ADVERSE_AUTHORITY_OMISSION, v, [flagged]
    )
    assert capped.determination is Determination.UNVERIFIED
    assert capped.basis.endswith(netpolicy.UNMEASURED_ADVERSE.format(model=f"openai/{MODEL}"))
    assert ("openai", MODEL) not in gate_module.ADVERSE_MEASURED_VERIFIERS


def test_doctor_names_the_openai_key_and_model_when_one_is_unset(monkeypatch, tmp_path, capsys):
    import conftest

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("COURTLISTENER_API_TOKEN", raising=False)
    _on(monkeypatch, key=None)
    # Lookups are on, so doctor also probes CourtListener. Both probes are stubbed, as in
    # test_token_command: without a local store the probe would try the network.
    _stub_doctor_lookups(monkeypatch)
    before = len(conftest.ATTEMPTS)
    assert asyncio.run(cli.doctor()) == 1
    out = capsys.readouterr().out
    assert f"{KEY_ENV} is your OpenAI API key, from your own OpenAI account." in out
    assert "veriph.ai's own" not in out  # the tool supplies no key
    assert f"{MODEL_ENV} names the model; it has no default." in out
    assert "its adverse-authority findings read UNVERIFIED" in out
    assert "sk-ant-" not in out  # not the Anthropic help
    assert len(conftest.ATTEMPTS) == before


def test_the_measured_openai_model_keeps_its_adverse_finding(monkeypatch):
    _on(monkeypatch, model="gpt-6.2-sol")
    v = default_verifier()
    flagged = Finding(
        check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
        determination=Determination.FLAGGED,
        severity=Severity.ADVISORY,
        mode=FindingMode.FLAG,
        summary="binding and contrary",
        basis="the model judged it",
    )
    (kept,) = gate_module._cap_unmeasured_adverse_findings(
        CheckClass.ADVERSE_AUTHORITY_OMISSION, v, [flagged]
    )
    assert kept is flagged
    assert ("openai", "gpt-6.2-sol") in gate_module.ADVERSE_MEASURED_VERIFIERS
