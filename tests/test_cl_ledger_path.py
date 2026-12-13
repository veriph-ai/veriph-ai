"""CourtListenerSource spends requests only through the ledger (ruled 2026-12-07).

- S1: one ledger slot per HTTP request that leaves, retries included, taken at the transport in a
  worker thread. Network off, a recorded replay, a local-store answer and a cached opinion take none.
- S2: a full window or a server wait sends nothing and reads NOT CHECKED (W-S1a, W-S1b), never
  FLAGGED. A 429's Retry-After reaches the ledger, so another process waits too.
- S3: unset, the ledger is courtlistener-ledger.json in the veriph-ai settings folder.
- S4: BEACON_CL_TIER is tier1 (the default) or free; any other value stops the run with exit 2.
- W-V, W-R1 to W-R3: the coverage claim and the README paragraphs, as approved.

Nothing here reaches CourtListener: a live send ends at a stubbed httpx network transport
(the `wire` fixture), so the counted transport and everything above it run as they would. The
ledger's caps are the real ones; spacing is set to 0 except where a test measures it.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

import conftest
from beacon import cli, netpolicy
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.coverage import CoverageStatus
from beacon.groundtruth import courtlistener_quota as q
from beacon.groundtruth.courtlistener import CourtListenerSource, GroundTruthUnavailable

REPO = Path(__file__).resolve().parents[1]
URL = "https://www.courtlistener.com/api/rest/v4/search/"


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    """A ledger in a temporary folder, named by BEACON_CL_LEDGER, network on, spacing 0."""
    path = tmp_path / "ledger" / "cl.json"
    monkeypatch.setattr(q, "LEDGER", "")
    monkeypatch.setattr(q, "LEDGER_LOCK", ".lock")
    monkeypatch.setenv("BEACON_CL_LEDGER", str(path))
    monkeypatch.delenv("BEACON_CL_TIER", raising=False)
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "on")
    for envelope in (q.TIER1, q.FREE):
        monkeypatch.setitem(envelope, "spacing", 0)
    return path


def _history(path: Path) -> list[float]:
    return json.loads(path.read_text(encoding="utf-8"))["history"] if path.exists() else []


@pytest.fixture
def wire(monkeypatch):
    """The network itself, stubbed: what the source's own client hands to httpx's real
    transport goes to `wire.handler` instead, and is recorded in `wire.sent`. So a test
    drives the whole live path, through `_LedgerTransport`, and no socket opens."""

    w = SimpleNamespace(sent=[], handler=lambda request: httpx.Response(200, json={"results": []}))

    async def handle(self, request):
        w.sent.append(request)
        return w.handler(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return w


def _live(wire, handler, sent):
    """A source on the live path, its wire answering with `handler`; `sent` is the wire's list."""
    wire.handler = handler
    wire.sent = sent
    return CourtListenerSource(min_interval=0.0, max_backoff=0.0)


def _ok(request):
    return httpx.Response(200, json={"results": []})


def _seed(path: Path, **fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    led = {"history": [], "fallback": False, "server_window_opens_at": 0.0,
           "day": time.strftime("%Y-%m-%d"), "requests": 0}
    led.update(fields)
    path.write_text(json.dumps(led), encoding="utf-8")


# --- S1: one slot per request ----------------------------------------------------------------


def test_every_request_takes_one_slot(ledger, wire):
    sent = []
    src = _live(wire, _ok, sent)
    asyncio.run(src._request("GET", URL))
    asyncio.run(src._request("GET", URL))
    assert len(sent) == 2
    assert len(_history(ledger)) == 2


def test_every_retry_takes_its_own_slot(ledger, wire):
    sent = []
    src = _live(wire, lambda r: httpx.Response(429, headers={"Retry-After": "0"}), sent)
    response = asyncio.run(src._request("GET", URL, retries=2))
    assert response.status_code == 429
    assert len(sent) == 3
    assert len(_history(ledger)) == 3, "retries + 1 requests, so retries + 1 slots"


def test_the_slot_is_taken_before_the_request_is_sent(ledger, wire):
    seen_at_send = []

    def handler(request):
        seen_at_send.append(len(_history(ledger)))
        return httpx.Response(200, json={})

    asyncio.run(_live(wire, handler, [])._request("GET", URL))
    assert seen_at_send == [1]


def test_network_off_takes_no_slot_and_opens_no_ledger(ledger, monkeypatch, wire):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")
    sent = []
    with pytest.raises(GroundTruthUnavailable) as ex:
        asyncio.run(_live(wire, _ok, sent)._request("GET", URL))
    assert str(ex.value) == netpolicy.NETWORK_OFF
    assert sent == []
    assert not ledger.parent.exists()


def test_account_runs_off_the_event_loop(ledger, monkeypatch, wire):
    threads = []
    real = q.account

    def spy(*a, **kw):
        try:
            asyncio.get_running_loop()
            threads.append("loop")
        except RuntimeError:
            threads.append("worker")
        return real(*a, **kw)

    monkeypatch.setattr(q, "account", spy)
    asyncio.run(_live(wire, _ok, [])._request("GET", URL))
    assert threads == ["worker"]


def test_a_spaced_slot_lets_another_task_run(ledger, monkeypatch, wire):
    monkeypatch.setitem(q.TIER1, "spacing", 0.6)
    ticks = []

    async def ticker(stop):
        while not stop.is_set():
            ticks.append(time.monotonic())
            await asyncio.sleep(0.05)

    async def go():
        stop = asyncio.Event()
        t = asyncio.create_task(ticker(stop))
        src = _live(wire, _ok, [])
        await asyncio.gather(src._request("GET", URL), src._request("GET", URL))
        stop.set()
        await t

    start = time.monotonic()
    asyncio.run(go())
    assert time.monotonic() - start >= 0.5, "the second request must wait for its spacing"
    assert len(ticks) >= 5, "the loop must keep running while a slot is spaced"


def test_a_live_send_takes_one_slot(ledger, wire):
    sent = []
    asyncio.run(_live(wire, _ok, sent)._request("GET", URL))
    assert len(sent) == 1 and len(_history(ledger)) == 1


def test_a_recorded_transport_replay_takes_no_slot(ledger, wire):
    # A replay hands the source its own client, whose transport answers from a record:
    # nothing leaves, so nothing is counted, and the real network transport is not reached.
    replayed = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: replayed.append(r) or httpx.Response(200, json={"results": []})))
    src = CourtListenerSource(client=client, min_interval=0.0, max_backoff=0.0)
    asyncio.run(src._request("GET", URL))
    asyncio.run(src._request("GET", URL))
    assert len(replayed) == 2
    assert wire.sent == [] and _history(ledger) == []


def test_a_local_store_answer_takes_no_slot(ledger, tmp_path, wire):
    from beacon.groundtruth.local_store import LocalOpinionStore

    s = LocalOpinionStore(tmp_path / "d.sqlite")
    s._db.execute("INSERT INTO citation_map VALUES ('978 f3d 842', 4800525)")
    s._db.execute("INSERT INTO clusters VALUES (4800525, 'Velasco Lopez v. Decker', 2021, 'Published', 1)")
    s._db.execute("INSERT INTO opinion_texts VALUES (1, 4800525, ?, '010combined', 3)",
                  ("UNITED STATES COURT OF APPEALS\n" + "Words. " * 60,))
    s._db.commit()
    src = CourtListenerSource(api_token="stub-token", local_store=s, local_authoritative=True,
                              min_interval=0.0)
    res = asyncio.run(src.resolve("978 F.3d 842", need_text=True))
    assert res.found
    assert wire.sent == [] and _history(ledger) == []


def test_a_cached_opinion_takes_no_slot(ledger, tmp_path, wire):
    cache = tmp_path / "opinions"
    cache.mkdir()
    (cache / "77.txt").write_text("The opinion.", encoding="utf-8")
    (cache / "77.type").write_text("020lead", encoding="utf-8")
    src = CourtListenerSource(opinion_cache_dir=cache, min_interval=0.0)
    assert asyncio.run(src._fetch_opinion(77)) == ("The opinion.", "020lead")
    assert wire.sent == [] and _history(ledger) == []
    # Control: an opinion not in the cache is fetched, and takes one slot.
    wire.handler = lambda r: httpx.Response(200, json={"plain_text": "Other text.", "type": "020lead"})
    assert asyncio.run(src._fetch_opinion(78))[0] == "Other text."
    assert len(wire.sent) == 1 and len(_history(ledger)) == 1


def test_the_rate_limiter_still_spaces_the_source(ledger, wire):
    src = CourtListenerSource(min_interval=0.4, max_backoff=0.0)
    start = time.monotonic()
    asyncio.run(src._request("GET", URL))

    async def two():
        await src._request("GET", URL)
        await src._request("GET", URL)

    asyncio.run(two())
    assert time.monotonic() - start >= 0.35
    assert len(_history(ledger)) == 3


# --- S2: a stop sends nothing and reads NOT CHECKED -------------------------------------------


def _stopped(ledger, wire):
    sent = []
    with pytest.raises(GroundTruthUnavailable) as ex:
        asyncio.run(_live(wire, _ok, sent)._request("GET", URL))
    assert sent == [], "a stop sends nothing"
    return str(ex.value)


def test_a_full_hour_reads_w_s1a(ledger, wire):
    now = time.time()
    _seed(ledger, history=[now - 60 + i * 0.01 for i in range(75)])
    text = _stopped(ledger, wire)
    assert text.startswith("NOT CHECKED: veriph.ai's CourtListener limit for the last hour is reached "
                           "(75 of 75); no request was sent. Lookups can resume in about "), text
    assert text.endswith(" minutes")


def test_a_full_day_reads_w_s1a(ledger, wire):
    now = time.time()
    _seed(ledger, history=[now - 7200 - i for i in range(300)])
    text = _stopped(ledger, wire)
    assert text.startswith("NOT CHECKED: veriph.ai's CourtListener limit for the last 24 hours is "
                           "reached (300 of 300); no request was sent."), text


def test_a_server_wait_reads_w_s1b(ledger, wire):
    _seed(ledger, server_window_opens_at=time.time() + 600)
    text = _stopped(ledger, wire)
    assert text == ("NOT CHECKED: CourtListener asked veriph.ai to wait (HTTP 429); no request was "
                    "sent. Lookups can resume in about 11 minutes"), text


def test_a_stop_reads_as_a_retrieval_failure_never_as_an_answer(ledger, wire):
    _seed(ledger, server_window_opens_at=time.time() + 600)
    src = _live(wire, _ok, [])
    res = asyncio.run(src.resolve("123 F.3d 456"))
    assert not res.found
    assert res.unavailable_reason.startswith("ground truth unreachable: NOT CHECKED: ")
    assert CitationExistenceCheck._is_retrieval_failure(res.unavailable_reason) is True


def test_the_free_tier_stops_at_its_own_hour(ledger, monkeypatch, wire):
    monkeypatch.setenv("BEACON_CL_TIER", "free")
    now = time.time()
    _seed(ledger, history=[now - 60 + i * 0.01 for i in range(50)])
    assert "(50 of 50)" in _stopped(ledger, wire)


def test_a_429_retry_after_reaches_the_ledger(ledger, wire):
    before = time.time()
    asyncio.run(_live(wire, lambda r: httpx.Response(429, headers={"Retry-After": "120"}), [])
                ._request("GET", URL, retries=0))
    opens = json.loads(ledger.read_text(encoding="utf-8"))["server_window_opens_at"]
    assert before + 119 <= opens <= time.time() + 121


def _send_429s(wire, ledger, retry_after, n):
    for _ in range(n):
        _seed_keep = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else None
        if _seed_keep is not None:  # let the next request through: only the counting is tested
            _seed_keep["server_window_opens_at"] = 0.0
            ledger.write_text(json.dumps(_seed_keep), encoding="utf-8")
        asyncio.run(_live(wire, lambda r: httpx.Response(429, headers={"Retry-After": retry_after}), [])
                    ._request("GET", URL, retries=0))
    return json.loads(ledger.read_text(encoding="utf-8"))


def test_three_short_waits_in_an_hour_engage_the_fallback(ledger, wire):
    led = _send_429s(wire, ledger, "30", 2)
    assert led["fallback"] is False and len(led["shared_window_collisions"]) == 2
    led = _send_429s(wire, ledger, "30", 1)
    assert led["fallback"] is True
    assert q._limits(led) is q.FREE
    assert led["last_429"]["via"] == "CourtListenerSource"


def test_boundary_waits_never_count_toward_the_fallback(ledger, wire):
    led = _send_429s(wire, ledger, "2", 4)
    assert led["fallback"] is False
    assert len(led["boundary_collisions"]) == 4 and not led.get("shared_window_collisions")


def test_a_second_process_waits_for_a_recorded_429(ledger, wire):
    asyncio.run(_live(wire, lambda r: httpx.Response(429, headers={"Retry-After": "300"}), [])
                ._request("GET", URL, retries=0))
    script = """
import sys
from beacon.groundtruth import courtlistener_quota as q
try:
    q.account()
except q.QuotaStop as stop:
    print(stop.kind)
    sys.exit(0)
print("sent")
sys.exit(1)
"""
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"), BEACON_CL_LEDGER=str(ledger))
    out = subprocess.run([sys.executable, "-B", "-c", script], env=env, capture_output=True,
                         text=True, timeout=60)
    assert (out.returncode, out.stdout.strip()) == (0, "server"), out.stderr


def test_a_stop_text_control_a_free_window_sends(ledger, wire):
    # Positive control for the stop tests: the same seed one slot short sends.
    now = time.time()
    _seed(ledger, history=[now - 60 + i * 0.01 for i in range(74)])
    sent = []
    asyncio.run(_live(wire, _ok, sent)._request("GET", URL))
    assert len(sent) == 1


# --- S3: the ledger's path ---------------------------------------------------------------------


def test_unset_the_ledger_is_in_the_veriph_ai_settings_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(q, "LEDGER", "")
    monkeypatch.setattr(q, "LEDGER_LOCK", ".lock")
    monkeypatch.delenv("BEACON_CL_LEDGER", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cfg"))  # the settings folder on Windows
    expected = tmp_path / "cfg" / "veriph-ai" / "courtlistener-ledger.json"
    assert q.ledger_setting() == (str(expected), "default")
    assert q._lock_path() == str(expected) + ".lock"


def test_set_absolute_is_used_and_the_lock_follows_it(ledger, wire):
    assert q.ledger_setting() == (str(ledger), "environment")
    assert q._lock_path() == str(ledger) + ".lock"
    asyncio.run(_live(wire, _ok, [])._request("GET", URL))
    assert ledger.exists() and Path(str(ledger) + ".lock").exists()
    if os.name != "nt":
        assert ledger.parent.stat().st_mode & 0o777 == 0o700
        assert ledger.stat().st_mode & 0o777 == 0o600


def test_set_relative_is_refused(ledger, monkeypatch):
    monkeypatch.setenv("BEACON_CL_LEDGER", "cl.json")
    with pytest.raises(q.QuotaSettingInvalid):
        q.ledger_setting()


# --- S4: the envelope --------------------------------------------------------------------------


@pytest.mark.parametrize("value,tier,limits", [(None, "tier1", q.TIER1), ("tier1", "tier1", q.TIER1),
                                               ("free", "free", q.FREE)])
def test_the_tier_setting(monkeypatch, value, tier, limits):
    if value is None:
        monkeypatch.delenv("BEACON_CL_TIER", raising=False)
    else:
        monkeypatch.setenv("BEACON_CL_TIER", value)
    assert q.tier_setting()[0] == tier
    assert q._limits({"fallback": False}) is limits


def test_the_fallback_never_raises_the_envelope(monkeypatch):
    monkeypatch.setenv("BEACON_CL_TIER", "free")
    assert q._limits({"fallback": True}) is q.FREE
    monkeypatch.setenv("BEACON_CL_TIER", "tier1")
    assert q._limits({"fallback": True}) is q.FREE


@pytest.mark.parametrize("bad", ["TIER1", "", "pro", " free"])
def test_any_other_tier_stops_check_with_exit_2(monkeypatch, tmp_path, capsys, bad):
    brief = tmp_path / "brief.md"
    brief.write_text("The rule is settled.", encoding="utf-8")
    monkeypatch.setenv("BEACON_CL_TIER", bad)
    before = len(conftest.ATTEMPTS)
    assert cli.main(["check", str(brief)]) == 2
    err = capsys.readouterr().err.strip()
    assert err == f'refusing to run: BEACON_CL_TIER must be "tier1" or "free" (unset means tier1); got {bad!r}'
    assert len(conftest.ATTEMPTS) == before


def test_a_relative_ledger_stops_check_with_exit_2(monkeypatch, tmp_path, capsys):
    brief = tmp_path / "brief.md"
    brief.write_text("The rule is settled.", encoding="utf-8")
    monkeypatch.setattr(q, "LEDGER", "")
    monkeypatch.setenv("BEACON_CL_LEDGER", "cl.json")
    assert cli.main(["check", str(brief)]) == 2
    assert "BEACON_CL_LEDGER is not an absolute path" in capsys.readouterr().err


# --- W-V and the README ------------------------------------------------------------------------

W_V = (
    "veriph.ai's CourtListener requests go through one accounted client, "
    "beacon.groundtruth.courtlistener_quota: one ledger file per machine "
    "(courtlistener-ledger.json in the veriph-ai settings folder, or "
    "BEACON_CL_LEDGER), one cross-process lock, a slot recorded BEFORE each "
    "request so a crash errs against us, and the rolling hour and day derived "
    "from request timestamps. CourtListenerSource takes a slot for every "
    "request, retries included. PARTIAL because the ledger sees only this "
    "machine: another machine or another program using the same token spends "
    "the same allowance unseen. The limits veriph.ai keeps (BEACON_CL_TIER) are "
    "its own, not read from the account. A full window stops the request and the "
    "check reads not checked; it is never read as evidence about the document."
)


def test_the_coverage_claim_is_w_v():
    from beacon import coverage

    claims = [c for c in coverage.COVERAGE if c.subject == "Online ground-truth requests and their quota"]
    assert len(claims) == 1
    assert claims[0].status is CoverageStatus.PARTIAL
    assert claims[0].statement == W_V
    assert claims[0].pinned_by == "tests/test_cl_ledger_path.py"
    assert "offline corpus" not in claims[0].statement


@pytest.mark.parametrize("opening", [
    "veriph.ai counts its CourtListener requests in a ledger file: ",
    "By default veriph.ai sends at most 300 requests in 24 hours, 75 in an hour, and one every 6.6 seconds",
    "The ledger also records how long CourtListener asked veriph.ai to wait",
])
def test_each_readme_paragraph_occurs_once(opening):
    assert (REPO / "README.md").read_text(encoding="utf-8").count(opening) == 1


def test_the_readme_dates_courtlistener_tiers_and_names_the_free_setting():
    text = (REPO / "README.md").read_text(encoding="utf-8")
    para = next(p for p in text.split("\n\n") if p.startswith("By default veriph.ai sends at most"))
    assert "On 2026-12-07" in para and "Free (non-members) 5, 50 and 125" in para
    assert "set `BEACON_CL_TIER=free`" in para
    # The numbers veriph.ai keeps are the module's.
    assert f"{q.TIER1['daily']} requests in 24 hours, {q.TIER1['hourly']} in an hour" in para
    assert f"to {q.FREE['daily']}, {q.FREE['hourly']} and {q.FREE['spacing']} seconds" in para


# --- S6: doctor --------------------------------------------------------------------------------


def _doctor(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(q, "LEDGER", "")
    monkeypatch.setattr(q, "LEDGER_LOCK", ".lock")
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cfg"))  # the settings folder on Windows
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    rc = cli.main(["doctor"])
    return rc, capsys.readouterr()


def test_doctor_names_the_default_ledger_and_envelope_and_creates_no_file(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("BEACON_CL_LEDGER", raising=False)
    monkeypatch.delenv("BEACON_CL_TIER", raising=False)
    _, out = _doctor(monkeypatch, capsys, tmp_path)
    path = tmp_path / "cfg" / "veriph-ai" / "courtlistener-ledger.json"
    line = next(x for x in out.out.splitlines() if "CourtListener ledger:" in x)
    assert line == (f"[  ok  ] CourtListener ledger: {path} (the default); limit tier1 (the default; "
                    "BEACON_CL_TIER=free lowers it): 300 a day, 75 an hour, one every 6.6 s; "
                    "requests: 0 in the last 24 hours, 0 in the last hour"), line
    assert not path.exists() and not Path(str(path) + ".lock").exists()


def test_doctor_counts_the_ledger_and_takes_no_slot(monkeypatch, capsys, tmp_path):
    led = tmp_path / "l" / "cl.json"
    now = time.time()
    _seed(led, history=[now - 7200, now - 60, now - 30])
    monkeypatch.setenv("BEACON_CL_LEDGER", str(led))
    monkeypatch.setenv("BEACON_CL_TIER", "free")
    _, out = _doctor(monkeypatch, capsys, tmp_path)
    line = next(x for x in out.out.splitlines() if "CourtListener ledger:" in x)
    assert f"{led} (from BEACON_CL_LEDGER); limit free (from BEACON_CL_TIER): 125 a day, 50 an hour, one every 12.5 s" in line
    assert line.endswith("requests: 3 in the last 24 hours, 2 in the last hour"), line
    assert len(_history(led)) == 3


@pytest.mark.parametrize("bad", ["pro", ""])
def test_doctor_refuses_an_invalid_tier_with_exit_2(monkeypatch, capsys, tmp_path, bad):
    monkeypatch.setenv("BEACON_CL_TIER", bad)
    rc, out = _doctor(monkeypatch, capsys, tmp_path)
    assert rc == 2
    assert out.err.strip() == f'refusing to run: BEACON_CL_TIER must be "tier1" or "free" (unset means tier1); got {bad!r}'


def test_the_doctor_token_probe_takes_one_slot(ledger, wire):
    ok, detail = asyncio.run(cli._probe_courtlistener("stub-token"))
    assert (ok, detail) == (True, "accepted")
    assert len(wire.sent) == 1 and len(_history(ledger)) == 1
    assert wire.sent[0].url.path == "/api/rest/v4/opinions/"


def test_the_doctor_token_probe_sends_nothing_when_the_window_is_full(ledger, wire):
    now = time.time()
    _seed(ledger, history=[now - 60 + i * 0.01 for i in range(75)])
    ok, detail = asyncio.run(cli._probe_courtlistener("stub-token"))
    assert ok is False
    assert detail.startswith("not checked: NOT CHECKED: veriph.ai's CourtListener limit for the last hour"), detail
    assert wire.sent == [] and len(_history(ledger)) == 75
