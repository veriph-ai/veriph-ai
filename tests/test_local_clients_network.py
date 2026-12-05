"""The local model verifier and the bias reviewer obey the network setting.

Every client here is built with an
`httpx.MockTransport`, so no request leaves the process and the suite's socket
guard still sees nothing.  The off tests assert `conftest.ATTEMPTS` or the
transport's own record, not only a result: a client that caught a blocked
attempt would otherwise look clean.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
from pathlib import Path

import httpx
import pytest

import conftest
from beacon import netpolicy
from beacon.bias_reviewer import EndpointReviewer, ReviewerNoAnswer
from beacon.verifier.local import LocalOpenAIVerifier, VerifierNoAnswer

REPO_ROOT = Path(__file__).resolve().parents[1]

LOOPBACK_URL = "http://127.0.0.1:8080/v1"
SHARED_URL = "http://100.64.0.1:8080/v1"
SHARED_OTHER_URL = "http://100.64.0.2:8080/v1"
LOCAL_ALLOW = "100.64.0.1"
MODEL = "test-model"
INSTRUCTION = "Answer with one label."
LABELS = ("invariant", "variant")


@pytest.fixture(autouse=True)
def _no_own_networks(monkeypatch):
    monkeypatch.delenv("BEACON_OWN_NETWORKS", raising=False)
    monkeypatch.delenv(netpolicy.NETWORK_ENV, raising=False)


# ----------------------------------------------------------------- helpers


def _set_network(monkeypatch, state: str) -> None:
    if state == "unset":
        monkeypatch.delenv(netpolicy.NETWORK_ENV, raising=False)
    else:
        monkeypatch.setenv(netpolicy.NETWORK_ENV, state)


def _ok_body() -> dict:
    return {
        "model": MODEL,
        "choices": [
            {
                "message": {
                    "content": (
                        "REASONING: the source supports it.\n"
                        "ANSWER: supported"
                    )
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
    }


def _ok_reply(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=_ok_body())


def _label_reply(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": "invariant"}}]},
    )


def _redirect_reply(request: httpx.Request) -> httpx.Response:
    return httpx.Response(307, headers={"location": "http://8.8.8.8/x"})


def _transport(records: list, responder=_ok_reply) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        records.append(request)
        return responder(request)

    return httpx.MockTransport(handler)


def _verifier(monkeypatch, url, transport, *, allow=LOCAL_ALLOW):
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_URL", url)
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_MODEL", MODEL)
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_ALLOW_HOSTS", allow)
    return LocalOpenAIVerifier(transport=transport)


def _reviewer(url, transport, *, allow=LOCAL_ALLOW):
    return EndpointReviewer(
        url,
        model=MODEL,
        instruction=INSTRUCTION,
        labels=LABELS,
        allow_hosts=allow,
        transport=transport,
    )


def _adjudicate(verifier):
    return asyncio.run(
        verifier.adjudicate(question="q", source_material="s", claim="c")
    )


def _exchange(verifier):
    return asyncio.run(
        verifier._exchange(
            question="q",
            source_material="s",
            claim="c",
            max_tokens=16,
        )
    )


# -------------------------------------------------------------------- the rule

_ALLOWED_HOSTS = [
    "localhost",
    "127.0.0.0",
    "127.255.255.255",
    "127.0.0.1",
    "10.0.0.0",
    "10.255.255.255",
    "172.16.0.0",
    "172.31.255.255",
    "192.168.0.0",
    "192.168.255.255",
    "169.254.0.0",
    "169.254.255.255",
    "::1",
    "[::1]",
    "fc00::",
    "fdff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
    "fe80::",
    "febf:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
    "::ffff:127.0.0.1",
    "::ffff:192.168.1.1",
]

_REFUSED_HOSTS = [
    "LOCALHOST",
    "localhost.",
    "172.32.0.1",
    "::ffff:8.8.8.8",
    "::ffff:100.64.0.1",
    "100.64.0.0",
    "100.127.255.255",
    "8.8.8.8",
    "example.com",
    "",
    "2001:db8::1",
    "[127.0.0.1]",
    "fe80::1%eth0",
    "fe80::1%en0",
    "fe80::1%25eth0",
    "[fe80::1%25eth0]",
    "2130706433",
    "0x7f.1",
    "127.1",
    "0.0.0.0",
    "::",
]


@pytest.mark.parametrize("host", _ALLOWED_HOSTS)
def test_host_allowed_offline_allows(host):
    assert netpolicy.host_allowed_offline(host) is True


@pytest.mark.parametrize("host", _REFUSED_HOSTS)
def test_host_allowed_offline_refuses(host):
    assert netpolicy.host_allowed_offline(host) is False


def test_httpx_host_text_reaches_the_rule():
    assert httpx.URL("http://[fe80::1%25eth0]:8080/v1").host == "fe80::1%25eth0"
    assert httpx.URL("http://2130706433:8080/v1").host == "2130706433"
    assert httpx.URL("http://0x7f.1:8080/v1").host == "0x7f.1"
    assert httpx.URL("http://LOCALHOST:8080/v1").host == "localhost"

    assert netpolicy.host_allowed_offline("fe80::1%25eth0") is False
    assert netpolicy.host_allowed_offline("2130706433") is False
    assert netpolicy.host_allowed_offline("0x7f.1") is False
    assert netpolicy.host_allowed_offline("localhost") is True


@pytest.mark.parametrize(
    "url",
    [
        "http://010.0.0.1:8080/v1",
        "127.0.0.1:8080/v1",
        "http://LOCALHOST:8080/v1",
    ],
)
@pytest.mark.parametrize("state", ["unset", "on"])
def test_build_refuses_urls_the_address_rule_keeps_out(monkeypatch, url, state):
    _set_network(monkeypatch, state)
    with pytest.raises(ValueError, match="address rule"):
        _verifier(monkeypatch, url, _transport([]))
    with pytest.raises(ValueError, match="address rule"):
        _reviewer(url, _transport([]))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", ()),
        (" ", ()),
        ("100.64.0.0/10", ("100.64.0.0/10",)),
        ("100.64.0.1", ("100.64.0.1/32",)),
        (
            " 100.64.0.0/10 , 10.9.0.0/16 ,",
            ("100.64.0.0/10", "10.9.0.0/16"),
        ),
        ("fd12:3456:789a::/48", ("fd12:3456:789a::/48",)),
        ("192.168.1.20", ("192.168.1.20/32",)),
    ],
)
def test_own_networks_accepts(monkeypatch, value, expected):
    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, value)
    networks = netpolicy.own_networks()
    assert tuple(network.with_prefixlen for network in networks) == expected


@pytest.mark.parametrize(
    ("value", "entry"),
    [
        ("model.lan", "model.lan"),
        ("box.local", "box.local"),
        ("100.64.0.0/10,model.lan", "model.lan"),
        ("0.0.0.0/0", "0.0.0.0/0"),
        ("8.8.8.0/24", "8.8.8.0/24"),
        ("100.0.0.0/8", "100.0.0.0/8"),
        ("::/0", "::/0"),
        ("2001:db8::/32", "2001:db8::/32"),
        ("fe80::%eth0", "fe80::%eth0"),
        ("10.0.0.0/33", "10.0.0.0/33"),
    ],
)
def test_own_networks_refuses(monkeypatch, value, entry):
    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, value)
    with pytest.raises(netpolicy.OwnNetworksInvalid) as caught:
        netpolicy.own_networks()
    message = str(caught.value)
    assert netpolicy.OWN_NETWORKS_ENV in message
    assert repr(entry) in message


def test_a_refused_own_networks_raises_for_every_host(monkeypatch):
    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, "model.lan")
    with pytest.raises(netpolicy.OwnNetworksInvalid):
        netpolicy.host_allowed_offline("127.0.0.1")


def test_a_listed_shared_range_is_allowed(monkeypatch):
    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, "100.64.0.0/10")
    assert netpolicy.host_allowed_offline("100.100.1.1") is True
    assert netpolicy.host_allowed_offline("::ffff:100.100.1.1") is True
    assert netpolicy.host_allowed_offline("100.128.0.1") is False
    assert netpolicy.host_allowed_offline("model.lan") is False


_SETTING_FREE_MODULES = [
    "beacon.groundtruth.courtlistener",
    "beacon.groundtruth.courtlistener_quota",
    "beacon.groundtruth.documents",
    "beacon.verifier.base",
    "beacon.verifier.typesafe",
]


@pytest.mark.parametrize("module_name", _SETTING_FREE_MODULES)
def test_the_setting_reaches_no_other_client(module_name):
    source = inspect.getsource(importlib.import_module(module_name))
    assert "host_allowed_offline" not in source
    assert "own_networks" not in source
    assert netpolicy.OWN_NETWORKS_ENV not in source


@pytest.mark.parametrize(
    "module_name", ["beacon.verifier.local", "beacon.bias_reviewer"]
)
def test_the_two_local_clients_read_the_setting(module_name):
    source = inspect.getsource(importlib.import_module(module_name))
    assert "host_allowed_offline" in source
    assert "own_networks" in source


# ---------------------------------------------------------- the two clients


def test_verifier_off_loopback_sends(monkeypatch):
    records: list = []
    verifier = _verifier(monkeypatch, LOOPBACK_URL, _transport(records))
    before = len(conftest.ATTEMPTS)
    adjudication = _adjudicate(verifier)
    assert adjudication.answer == "supported"
    assert len(records) == 1
    assert len(conftest.ATTEMPTS) == before


def test_reviewer_off_loopback_sends(monkeypatch):
    records: list = []
    reviewer = _reviewer(LOOPBACK_URL, _transport(records, _label_reply))
    before = len(conftest.ATTEMPTS)
    assert reviewer("some text") == "invariant"
    assert len(records) == 1
    assert len(conftest.ATTEMPTS) == before


def test_verifier_off_shared_unlisted_sends_nothing(monkeypatch):
    records: list = []
    verifier = _verifier(monkeypatch, SHARED_URL, _transport(records))
    assert verifier.credential_missing() == netpolicy.NETWORK_ENV
    before = len(conftest.ATTEMPTS)
    with pytest.raises(RuntimeError) as caught:
        _adjudicate(verifier)
    assert str(caught.value) == netpolicy.LOCAL_HOST_OFF
    with pytest.raises(RuntimeError) as caught:
        _exchange(verifier)
    assert str(caught.value) == netpolicy.LOCAL_HOST_OFF
    assert records == []
    assert len(conftest.ATTEMPTS) == before


def test_reviewer_off_shared_unlisted_sends_nothing(monkeypatch):
    records: list = []
    reviewer = _reviewer(SHARED_URL, _transport(records, _label_reply))
    before = len(conftest.ATTEMPTS)
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer("some text")
    assert caught.value.kind == "network_off"
    assert netpolicy.LOCAL_HOST_OFF in str(caught.value)
    assert records == []
    assert len(conftest.ATTEMPTS) == before


def test_off_shared_listed_sends(monkeypatch):
    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, "100.64.0.0/10")
    records: list = []
    verifier = _verifier(monkeypatch, SHARED_URL, _transport(records))
    assert _adjudicate(verifier).answer == "supported"
    assert len(records) == 1

    label_records: list = []
    reviewer = _reviewer(SHARED_URL, _transport(label_records, _label_reply))
    assert reviewer("some text") == "invariant"
    assert len(label_records) == 1


def test_the_clients_own_allow_list_still_rules_at_build(monkeypatch):
    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, "100.64.0.0/10")
    with pytest.raises(ValueError) as caught:
        _verifier(monkeypatch, SHARED_OTHER_URL, _transport([]))
    assert str(caught.value).startswith("address rule 4")
    with pytest.raises(ValueError) as caught:
        _reviewer(SHARED_OTHER_URL, _transport([]))
    assert str(caught.value).startswith("address rule 4")


@pytest.mark.parametrize("state", ["unset", "off", "on"])
def test_invalid_own_networks_refuses_the_build(monkeypatch, state):
    _set_network(monkeypatch, state)
    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, "model.lan")
    with pytest.raises(netpolicy.OwnNetworksInvalid):
        _verifier(monkeypatch, LOOPBACK_URL, _transport([]))
    with pytest.raises(netpolicy.OwnNetworksInvalid):
        _reviewer(LOOPBACK_URL, _transport([]))


@pytest.mark.parametrize("state", ["unset", "on"])
def test_own_networks_is_read_at_each_call(monkeypatch, state):
    _set_network(monkeypatch, state)
    verifier_records: list = []
    label_records: list = []
    verifier = _verifier(monkeypatch, LOOPBACK_URL, _transport(verifier_records))
    reviewer = _reviewer(
        LOOPBACK_URL, _transport(label_records, _label_reply)
    )
    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, "model.lan")
    with pytest.raises(netpolicy.OwnNetworksInvalid):
        verifier.credential_missing()
    with pytest.raises(netpolicy.OwnNetworksInvalid):
        _adjudicate(verifier)
    with pytest.raises(netpolicy.OwnNetworksInvalid):
        reviewer("some text")
    assert verifier_records == []
    assert label_records == []


def test_on_shared_range_sends(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "on")
    records: list = []
    verifier = _verifier(monkeypatch, SHARED_URL, _transport(records))
    assert _adjudicate(verifier).answer == "supported"
    assert len(records) == 1

    label_records: list = []
    reviewer = _reviewer(SHARED_URL, _transport(label_records, _label_reply))
    assert reviewer("some text") == "invariant"
    assert len(label_records) == 1


def test_built_on_then_off_refuses(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "on")
    records: list = []
    verifier = _verifier(monkeypatch, SHARED_URL, _transport(records))
    reviewer = _reviewer(SHARED_URL, _transport(records, _label_reply))
    monkeypatch.delenv(netpolicy.NETWORK_ENV, raising=False)
    with pytest.raises(RuntimeError) as caught:
        _adjudicate(verifier)
    assert str(caught.value) == netpolicy.LOCAL_HOST_OFF
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer("some text")
    assert caught.value.kind == "network_off"
    assert records == []


def test_an_invalid_network_setting_raises_at_the_call(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "ON")
    records: list = []
    verifier = _verifier(monkeypatch, LOOPBACK_URL, _transport(records))
    reviewer = _reviewer(LOOPBACK_URL, _transport(records, _label_reply))
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        verifier.credential_missing()
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        _adjudicate(verifier)
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        reviewer("some text")
    assert records == []


def test_network_invalid_is_read_before_own_networks(monkeypatch):
    records: list = []
    verifier = _verifier(monkeypatch, LOOPBACK_URL, _transport(records))
    reviewer = _reviewer(LOOPBACK_URL, _transport(records, _label_reply))
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "nope")
    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, "model.lan")
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        verifier.credential_missing()
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        _adjudicate(verifier)
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        reviewer("some text")
    assert records == []


def test_the_verifier_reports_the_url_first(monkeypatch):
    monkeypatch.delenv("BEACON_LOCAL_VERIFIER_URL", raising=False)
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_MODEL", MODEL)
    verifier = LocalOpenAIVerifier(transport=_transport([]))
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "nope")
    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, "model.lan")
    assert verifier.credential_missing() == "BEACON_LOCAL_VERIFIER_URL"


def test_verifier_follows_no_redirect(monkeypatch):
    records: list = []
    verifier = _verifier(
        monkeypatch, LOOPBACK_URL, _transport(records, _redirect_reply)
    )
    with pytest.raises(VerifierNoAnswer) as caught:
        _adjudicate(verifier)
    assert caught.value.kind == "redirect"
    assert len(records) == 1


def test_reviewer_follows_no_redirect(monkeypatch):
    records: list = []
    reviewer = _reviewer(
        LOOPBACK_URL, _transport(records, _redirect_reply)
    )
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer("some text")
    assert caught.value.kind == "http_status"
    assert len(records) == 1


def test_no_client_is_built_when_refused_and_the_arguments_are_fixed(monkeypatch):
    verifier = _verifier(monkeypatch, SHARED_URL, _transport([]))
    reviewer = _reviewer(SHARED_URL, _transport([], _label_reply))

    real_async = httpx.AsyncClient
    real_sync = httpx.Client
    async_kwargs: list[dict] = []
    sync_kwargs: list[dict] = []

    def recording_async(*args, **kwargs):
        async_kwargs.append(dict(kwargs))
        return real_async(*args, **kwargs)

    def recording_sync(*args, **kwargs):
        sync_kwargs.append(dict(kwargs))
        return real_sync(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", recording_async)
    monkeypatch.setattr(httpx, "Client", recording_sync)

    with pytest.raises(RuntimeError):
        _adjudicate(verifier)
    with pytest.raises(ReviewerNoAnswer):
        reviewer("some text")
    assert async_kwargs == []
    assert sync_kwargs == []

    monkeypatch.setenv(netpolicy.OWN_NETWORKS_ENV, "100.64.0.0/10")
    _adjudicate(verifier)
    reviewer("some text")
    assert async_kwargs
    assert sync_kwargs
    for kwargs in async_kwargs + sync_kwargs:
        assert kwargs.get("trust_env") is False
        assert kwargs.get("follow_redirects") is False


# ---------------------------------------------------------------- the README


def _readme_section() -> str:
    text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    start = text.index("## What leaves this machine")
    end = text.index("\n## ", start + 1)
    return " ".join(text[start:end].split())


def test_the_readme_section_states_the_rule(monkeypatch):
    section = _readme_section()

    assert (
        "With BEACON_NETWORK off, the local model verifier and the "
        "bias reviewer send only to loopback, or to an address in "
        "10/8, 172.16/12, 192.168/16 or 100.64/10 that is listed by "
        "literal IP: in BEACON_LOCAL_VERIFIER_ALLOW_HOSTS for the "
        "local verifier, in the caller's allow_hosts for the bias "
        "reviewer; an address in 100.64/10 must also be in a range "
        "BEACON_OWN_NETWORKS lists; they follow no redirect and "
        "read no proxy variable (HTTP_PROXY, HTTPS_PROXY, "
        "ALL_PROXY, NO_PROXY). A host name, localhost included, is "
        "refused by their own allow-list. A listed private address "
        "may be another machine on your network."
    ) in section
    assert (
        "With the network off, the veriph.ai checker (the command line tool "
        "and the MCP server) sends nothing beyond this machine, the private "
        "ranges and the ranges you list. BEACON_NETWORK does not cover: - the "
        "toolkit (`toolkit/`); - the scripts in `evals/`; - "
        "`scripts/check_dependency_age.py`."
    ) in section
    assert (
        "The `doctor` command's token check, the CourtListener client, the "
        "quota tool and the document fetcher send the User-Agent "
        "`veriph-ai/<version>`, with no contact details."
    ) in section
    assert (
        "tests/test_network_imports.py classes each module in src/beacon that "
        "imports a library or makes a call on its lists; a module that starts "
        "doing so fails that test until it is classed."
    ) in section
    assert (
        "It does not see a library or call not on its lists, a new use inside "
        "a module already classed, a call through an alias or a passed "
        "reference, a same-named call that opens nothing, a dependency's own "
        "network use, a child process that contacts a host, a library reached "
        "by attribute, or an import made at run time."
    ) in section
    # 1.0.2: no shipped command runs the TypeSafe verifier, so the section says
    # that once instead of listing it as a destination
    # (tests/test_typesafe_not_reachable.py).
    assert (
        "The source also holds a TypeSafe verifier. No command or server tool "
        "in this release runs it, so it sends nothing."
    ) in section
    assert (
        "| `BEACON_OWN_NETWORKS` | empty by default: a comma-separated list of "
        "literal addresses or CIDR ranges, each wholly inside a private, "
        "shared (100.64.0.0/10), link-local or unique-local range. A host name "
        "or any other entry is a refused configuration, named in the error; "
        "nothing is resolved. The setting lets the local model "
        "verifier and the bias reviewer use an address in "
        "100.64.0.0/10 with the network off; that address must also "
        "be in the client's own allow-list. A private, link-local "
        "or unique-local entry changes nothing: the private ones "
        "are allowed already, and the client's allow-list refuses "
        "the link-local and unique-local ones. No other client "
        "reads it | it widens "
        "nothing: with the network on, the local model verifier and the bias "
        "reviewer send to any host their own allow-list accepts. An invalid "
        "value is refused here too, when either is built or called |"
    ) in section


def test_the_readme_says_that_nothing_runs_the_reported_speech_check():
    text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    sentences = (
        "The local model verifier has been tested with the reported-speech "
        "check only. That check is in the source; no command or server tool "
        "in this release runs it. "
    )
    assert " ".join(text.split()).count(sentences) == 1
