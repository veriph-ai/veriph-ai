"""The quota ledger must not lose an update when two PROCESSES share it.

🔴 THE DEFECT this pins (found and fixed 2026-09-02): the
ledger did read-modify-write with an atomic replace — correct for one process,
silently lossy for two. Measured then: two processes accounting 25 requests each
left the ledger reading 25 of 50.

**And the loss runs in the dangerous direction.** A dropped update makes the
ledger believe it has MORE window left than it has, which is precisely what the
account-before-the-request rule exists to prevent. The credential is shared
between sessions, so the cost of believing it lands on somebody else.

⚠️ **These tests run REAL SUBPROCESSES.** A single-process test cannot see this
defect at all — `flock` is uncontended within one process and threads would not
reproduce the file interleaving. And the test carries its own NEGATIVE control:
an unlocked accounting function, run identically, must LOSE updates. Without
that, a passing locked run is indistinguishable from a run whose processes never
overlapped.

⏱️ **The writers now meet at a barrier, and every failure reports the loop
windows it measured.** The control used to fail on a busy machine because one
writer's import ended more than one loop length after the other's, so the loops
never overlapped and nothing was lost. The barrier removes that race: each
writer publishes `ready.<k>` after its imports and waits, polling at
`BARRIER_POLL`, until both are present. Each writer prints one JSON line with
its own loop window and the iterations it actually ran — counted in the loop,
not the number it was asked to run; `_loop_report` renders those windows, the
start gap, the ready gap and the overlap. The gaps are REPORTED, never
asserted — a literal time limit fails under load for reasons that have nothing
to do with the code (this file's own docstrings record that lesson).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

WRITERS = 2
PER_WRITER = 40

#: Seconds between checks in the writer barrier. The loop is tens of
#: milliseconds long, so a coarse poll would reintroduce the non-overlap this
#: barrier exists to remove: a writer must start within ~1 ms of the last one
#: becoming ready.
BARRIER_POLL = 0.001
#: How long a writer will wait for its partner before exiting non-zero, counted
#: from the moment the writer created its own ready file.
BARRIER_TIMEOUT = 30.0
#: The forced delay for the late writer in
#: `test_the_barrier_makes_a_late_writer_overlap`. It is longer than the whole
#: unlocked loop, so without the barrier the two loops cannot overlap.
LATE_DELAY = 0.5
#: One deadline for the pair of writers `_run` starts, counted from the moment
#: they are started. It is not a timing assertion — it only stops a wedged run
#: from hanging forever.
RUN_DEADLINE = 300.0

#: The barrier both writers get: imports, then the delay, then the ready file,
#: then a POLLING wait for both ready files. The poll is deliberately a
#: `time.sleep(BARRIER_POLL)` loop rather than a blocking primitive: a blocking
#: wait with a coarser wake-up would let a writer start late again.
#:
#: A timed-out writer names the ready files it is still missing and exits
#: non-zero; the message goes to stderr so the single stdout line stays JSON.
_BARRIER_PRELUDE = """
import json, sys, time
from pathlib import Path

_k = {k}
_barrier = Path({barrier!r})
time.sleep({delay!r})          # the forced delay: after the imports, before ready
_ready_at = time.time()
(_barrier / ("ready." + str(_k))).write_text(str(_ready_at))
_deadline = _ready_at + {barrier_timeout!r}
while True:
    _have = [_i for _i in range({writers}) if (_barrier / ("ready." + str(_i))).exists()]
    if len(_have) == {writers}:
        break
    if time.time() > _deadline:
        _missing = [_barrier / ("ready." + str(_i)) for _i in range({writers}) if _i not in _have]
        print("barrier timeout: waiting for " + ", ".join(str(_p) for _p in _missing),
              file=sys.stderr)
        sys.exit(2)
    time.sleep({barrier_poll!r})
"""

_LOCKED = """
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, {src!r})
import beacon.groundtruth.courtlistener_quota as q
q.TIER1.update(spacing=0.0, hourly=10**6, daily=10**6)   # the caps are not what is under test
""" + _BARRIER_PRELUDE + """
_first = time.time()
_ran = 0
for _ in range({n}):
    q.account()
    _ran += 1
_last = time.time()
print(json.dumps({{"k": _k, "pid": os.getpid(), "ready": _ready_at,
                   "first": _first, "last": _last, "iterations": _ran}}), flush=True)
"""

#: The SAME work without the lock — read, pause, write — using a private temp
#: file so the failure it demonstrates is the LOST UPDATE and not the shared
#: temp-name crash that writing this test uncovered separately.
_UNLOCKED = """
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, {src!r})
import beacon.groundtruth.courtlistener_quota as q
from beacon.file_lock import replace_with_retry
""" + _BARRIER_PRELUDE + """
# Unlocked, but written the way the product writes: on Windows a file another
# process holds open cannot be replaced or opened for a moment (WinError 5), so
# the replace waits as the product's does and a read that meets it is tried
# again. Neither makes the cycle atomic, so updates are still lost.
def _load_retry():
    for _try in range(2000):
        try:
            return q._load()
        except PermissionError:
            time.sleep(0.001)
    return q._load()
_first = time.time()
_ran = 0
for _ in range({n}):
    led = _load_retry()
    time.sleep(0.001)          # the read-to-write gap every RMW cycle has
    led["history"].append(time.time())
    led["requests"] += 1
    tmp = q.LEDGER + ".unlocked." + str(os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(led, fh)
    replace_with_retry(tmp, q.LEDGER)
    _ran += 1
_last = time.time()
print(json.dumps({{"k": _k, "pid": os.getpid(), "ready": _ready_at,
                   "first": _first, "last": _last, "iterations": _ran}}), flush=True)
"""


def _run(script: str, ledger: Path, n: int, barrier: Path,
         delays: tuple[float, float] = (0.0, 0.0)) -> list[dict]:
    """Start both writers behind the barrier and return their JSON reports.

    Every writer is waited for before any exit code is asserted: a first writer
    that fails would otherwise leave the second one waiting for the barrier
    until `BARRIER_TIMEOUT`. One `RUN_DEADLINE` deadline covers all writers
    together, counted from when they are started; on expiry every writer still
    running is killed, every writer is reaped, and the call fails with each
    writer's stderr.

    Every failure raised here starts with `recorded <counted> of
    <WRITERS * PER_WRITER>`: a non-zero exit, a missing JSON line and the
    deadline all fail inside this helper, and the previous form left their
    messages without the count the contended tests report.
    """
    src = str(Path(__file__).resolve().parents[1] / "src")
    env = dict(os.environ, BEACON_CL_LEDGER=str(ledger))
    barrier = Path(barrier)
    barrier.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + RUN_DEADLINE
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", script.format(
                src=src, n=n, k=k, barrier=str(barrier), delay=delays[k],
                barrier_timeout=BARRIER_TIMEOUT, barrier_poll=BARRIER_POLL,
                writers=WRITERS,
            )],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for k in range(WRITERS)
    ]

    collected: dict[int, tuple[str, str]] = {}
    timed_out: int | None = None
    for k, p in enumerate(procs):
        try:
            collected[k] = p.communicate(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            timed_out = k
            break

    if timed_out is not None:
        for j, victim in enumerate(procs):
            if j in collected:
                continue
            if victim.poll() is None:
                victim.kill()
            collected[j] = victim.communicate()
        stderr_by_writer = "".join(
            f"\nwriter {j} stderr (last 1500 chars):\n{collected[j][1][-1500:]}"
            for j in range(WRITERS)
        )
        pytest.fail(
            f"recorded {_recorded(ledger)} of {WRITERS * PER_WRITER}: writers "
            f"did not all finish within {RUN_DEADLINE:g} s of being started; "
            f"every writer still running was killed (writer {timed_out} hit "
            f"the deadline){stderr_by_writer}"
        )

    failed = [k for k, p in enumerate(procs) if p.returncode != 0]
    if failed:
        detail = "".join(
            f"\nwriter {k} exited {procs[k].returncode}; stderr (last 1500 "
            f"chars):\n{collected[k][1][-1500:]}"
            for k in failed
        )
        pytest.fail(
            f"recorded {_recorded(ledger)} of {WRITERS * PER_WRITER}: "
            f"{len(failed)} of {WRITERS} writers exited non-zero{detail}"
        )

    reports = []
    for k, p in enumerate(procs):
        out, err = collected[k]
        lines = [line for line in out.splitlines() if line.strip()]
        assert lines, (
            f"recorded {_recorded(ledger)} of {WRITERS * PER_WRITER}: writer "
            f"{k} printed no JSON report; stderr (last 1500 chars):\n"
            f"{err[-1500:]}"
        )
        try:
            reports.append(json.loads(lines[-1]))
        except json.JSONDecodeError as exc:
            raise AssertionError(
                f"recorded {_recorded(ledger)} of {WRITERS * PER_WRITER}: "
                f"writer {k} last stdout line is not JSON ({exc}): "
                f"{lines[-1][:500]!r}"
            )
    return sorted(reports, key=lambda report: report["k"])


def _loop_report(reports: list[dict]) -> str:
    """Both loop windows (relative to the earliest start), the start gap, the
    ready gap and the overlap, all in milliseconds. Reported, never asserted."""
    base = min(report["first"] for report in reports)
    windows = "; ".join(
        f"writer {report['k']} pid {report['pid']}: loop "
        f"{1000.0 * (report['first'] - base):.1f}.."
        f"{1000.0 * (report['last'] - base):.1f} ms, "
        f"{report['iterations']} iterations"
        for report in reports
    )
    a, b = reports
    start_gap = 1000.0 * abs(a["first"] - b["first"])
    ready_gap = 1000.0 * abs(a["ready"] - b["ready"])
    overlap = 1000.0 * max(
        0.0, min(a["last"], b["last"]) - max(a["first"], b["first"])
    )
    return (f"{windows}; start gap {start_gap:.1f} ms; "
            f"ready gap {ready_gap:.1f} ms; overlap {overlap:.1f} ms")


def _assert_writer_reports(reports: list[dict], counted: int) -> None:
    """Two distinct writers, each having run the full loop. Checked BEFORE any
    count assertion: a writer that ran no iterations would otherwise let the
    control pass (40 is fewer than 80)."""
    expected = WRITERS * PER_WRITER
    pids = sorted(report["pid"] for report in reports)
    assert len(set(pids)) == WRITERS, (
        f"recorded {counted} of {expected}: the writers did not have distinct "
        f"pids ({pids})\n{_loop_report(reports)}"
    )
    iterations = [report["iterations"] for report in reports]
    assert iterations == [PER_WRITER] * WRITERS, (
        f"recorded {counted} of {expected}: iterations {iterations}, expected "
        f"{PER_WRITER} per writer\n{_loop_report(reports)}"
    )


def _count(ledger: Path) -> int:
    return len(json.loads(ledger.read_text(encoding="utf-8"))["history"])


def _recorded(ledger: Path) -> int:
    """The ledger's total at this moment, read the way the tests read it.

    Zero when the file does not exist yet — a writer can fail before its first
    save, and `_count` would otherwise raise `FileNotFoundError` while a failure
    message is being built. A ledger that is not valid JSON is treated the same
    way: the message must still carry the count, not replace it with a second
    exception.
    """
    try:
        return _count(ledger)
    except (FileNotFoundError, json.JSONDecodeError):
        return 0


@pytest.fixture
def ledger(tmp_path) -> Path:
    return tmp_path / "quota_ledger.json"


@pytest.fixture
def barrier(tmp_path) -> Path:
    d = tmp_path / "barrier"
    d.mkdir()
    return d


def test_the_harness_can_see_a_lost_update(ledger, barrier):
    """NEGATIVE CONTROL. Unlocked read-modify-write across two processes must
    lose updates here. If it does not, the processes are not overlapping and the
    locked test below proves nothing."""
    reports = _run(_UNLOCKED, ledger, PER_WRITER, barrier)
    counted = _count(ledger)
    _assert_writer_reports(reports, counted)
    assert counted < WRITERS * PER_WRITER, (
        f"recorded {counted} of {WRITERS * PER_WRITER} — the writers overlapped "
        "and still lost nothing, so this file is not exercising contention and "
        f"the locked assertion carries no information\n{_loop_report(reports)}"
    )


def test_two_processes_lose_nothing_under_the_lock(ledger, barrier):
    """The overlap is REPORTED in the failure message and never asserted.

    A locked run whose loops did not overlap carries no information about the
    lock, but asserting an overlap would put a timing failure back into the
    real locked test — and this change exists to remove timing failures. If a
    failure here ever reports a zero overlap, read it: the run, not the lock,
    is what to doubt.
    """
    reports = _run(_LOCKED, ledger, PER_WRITER, barrier)
    counted = _count(ledger)
    _assert_writer_reports(reports, counted)
    assert counted == WRITERS * PER_WRITER, (
        f"recorded {counted} of {WRITERS * PER_WRITER} — the lock lost an update\n"
        f"{_loop_report(reports)}"
    )


def test_the_barrier_makes_a_late_writer_overlap(ledger, barrier):
    """Without the barrier this is the check that fails: writer 0's import
    finishes and it sleeps LATE_DELAY, so by the time its loop starts writer 1
    has already finished its own and nothing is lost. With the barrier writer 1
    waits for writer 0's ready file, both loops overlap and the unlocked ledger
    loses updates again."""
    reports = _run(_UNLOCKED, ledger, PER_WRITER, barrier,
                   delays=(LATE_DELAY, 0.0))
    counted = _count(ledger)
    _assert_writer_reports(reports, counted)
    assert counted < WRITERS * PER_WRITER, (
        f"recorded {counted} of {WRITERS * PER_WRITER} — a delayed writer lost "
        "nothing even with the barrier, so the barrier did not make the loops "
        f"overlap\n{_loop_report(reports)}"
    )


def test_the_ledger_is_written_before_the_request_not_after(ledger):
    """`account()` is the seam that makes the two tests above possible, and it
    exists because accounting must survive a crash between the slot and the
    call: a ledger that errs runs HIGH, against us, never low."""
    import beacon.groundtruth.courtlistener_quota as q

    os.environ["BEACON_CL_LEDGER"] = str(ledger)
    # ⚠️ Restore what was FOUND, never a literal. The first version of this test
    # put back `spacing=6.0` — correct when written and stale within the hour,
    # when the measured spacing moved to 6.6 for headroom. It then failed the
    # headroom test through test-order pollution rather than through anything
    # about the module: a fact with a shelf life, quoted past its date.
    saved_ledger, saved_lock = q.LEDGER, q.LEDGER_LOCK
    saved_spacing = q.TIER1["spacing"]
    try:
        q.LEDGER, q.LEDGER_LOCK = str(ledger), str(ledger) + ".lock"
        q.TIER1["spacing"] = 0.0
        before = q.requests_last_24h()
        q.account()  # no network call happens here at all
        assert q.requests_last_24h() == before + 1
    finally:
        q.TIER1["spacing"] = saved_spacing
        q.LEDGER, q.LEDGER_LOCK = saved_ledger, saved_lock
        os.environ.pop("BEACON_CL_LEDGER", None)


def test_the_tier_and_its_fallback_are_the_measured_numbers():
    """The limits are read from Free Law Project's published tier table
    (10/min, 75/hour, 300/day) and the window SLIDES from each request. A
    constant that drifts from the account page is a silent over-spend."""
    import beacon.groundtruth.courtlistener_quota as q

    assert q.TIER1["hourly"] == 75 and q.TIER1["daily"] == 300
    assert q.FREE["daily"] < q.TIER1["daily"]
    assert q.DAY == 86400 and q.HOUR == 3600


def test_the_spacing_leaves_headroom_under_the_per_minute_cap():
    """🔴 SPACING IS A BUDGET, NOT A BOUNDARY. 60/10 = 6.0s is EXACTLY ten
    requests per rolling minute, which rides the cap: spacing measured at exactly
    6.00s took three refusals about two minutes apart, each carrying `Retry-After: 1`. The old tier-doubt rule then read
    those as evidence the tier was not live and slept a run for 17.8 hours
    under a ceiling that was never ours.

    Asserted as the PROPERTY rather than the constant, so a future limit change
    cannot restore the boundary by arithmetic."""
    import beacon.groundtruth.courtlistener_quota as q

    per_minute = 60.0 / q.TIER1["spacing"]
    assert per_minute < 10, f"{per_minute:.2f}/min rides the ten-a-minute cap"
    assert 60.0 / q.FREE["spacing"] < 5


def test_a_boundary_refusal_never_counts_toward_tier_doubt():
    """The server sends the field that discriminates and the first two versions
    of this rule both ignored it. A `Retry-After` of a second means 'you are a
    second early'; an exhausted window returned 9,610 seconds (measured
    2026-09-02). Only the second kind may raise doubt about the tier."""
    import beacon.groundtruth.courtlistener_quota as q

    assert q.BOUNDARY_RETRY_AFTER <= 5.0
    source = Path(q.__file__).read_text(encoding="utf-8")
    # The branches moved from `get` into `_accounted` on 2026-09-04 when `post`
    # was added and the request path was shared. The PROPERTY pinned here is the
    # order of the two branches; the anchor names where they live. On 2026-12-08 they
    # moved again, into `_classify_429`, which `_accounted` and CourtListenerSource's
    # counted transport both call.
    anchor = source.index("def _classify_429(")
    boundary = source.index("boundary_collisions", anchor)
    shared = source.index("shared_window_collisions", anchor)
    assert boundary < shared, (
        "the boundary branch must be tested BEFORE the shared-window branch, or "
        "a one-second refusal accumulates toward the tier fallback again"
    )


# --------------------------------------------------------------------------
# The lock's NAME, which is the part that broke.
# --------------------------------------------------------------------------

_HOLDER = """
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, {src!r})
import beacon.groundtruth.courtlistener_quota as q
q.LEDGER_LOCK = {lock!r}
""" + _BARRIER_PRELUDE + """
with q._ledger_lock():
    print(json.dumps({{"k": _k, "ready": _ready_at, "acquired": time.time()}}), flush=True)
    time.sleep({hold})
"""


HOLD = 0.6


def _acquire_gap(lock_a: str, lock_b: str, barrier: Path, hold: float = HOLD,
                 delays: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
    """Start two holders behind their own barrier and return both gaps.

    Returns `(gap, ready_gap)`: the gap between the two `"acquired"` times and
    the gap between the two `"ready"` times. The barrier folder is created here,
    without `exist_ok`, so a caller that reuses a folder fails loudly instead of
    measuring against ready files left by an earlier call.
    """
    src = str(Path(__file__).resolve().parents[1] / "src")
    barrier = Path(barrier)
    barrier.mkdir(parents=True)
    deadline = time.monotonic() + RUN_DEADLINE
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _HOLDER.format(
                src=src, lock=lock, hold=hold, k=k, barrier=str(barrier),
                delay=delays[k], barrier_timeout=BARRIER_TIMEOUT,
                barrier_poll=BARRIER_POLL, writers=WRITERS,
            )],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for k, lock in enumerate((lock_a, lock_b))
    ]

    collected: dict[int, tuple[str, str]] = {}
    timed_out: int | None = None
    for k, p in enumerate(procs):
        try:
            collected[k] = p.communicate(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            timed_out = k
            break

    if timed_out is not None:
        for j, victim in enumerate(procs):
            if j in collected:
                continue
            if victim.poll() is None:
                victim.kill()
            collected[j] = victim.communicate()
        detail = "".join(
            f"\nholder {j} stderr (last 1000 chars):\n{collected[j][1][-1000:]}"
            for j in range(WRITERS)
        )
        pytest.fail(
            f"holders did not both finish within {RUN_DEADLINE:g} s of being "
            f"started; every holder still running was killed (holder "
            f"{timed_out} hit the deadline){detail}"
        )

    failed = [k for k, p in enumerate(procs) if p.returncode != 0]
    if failed:
        detail = "".join(
            f"\nholder {k} exited {procs[k].returncode}; stderr (last 1000 "
            f"chars):\n{collected[k][1][-1000:]}"
            for k in failed
        )
        pytest.fail(
            f"{len(failed)} of {WRITERS} holders exited non-zero{detail}"
        )

    stamps = []
    for k in range(WRITERS):
        out, err = collected[k]
        lines = [line for line in out.splitlines() if line.strip()]
        assert lines, (
            f"holder {k} printed no JSON report; stderr (last 1000 chars):\n"
            f"{err[-1000:]}"
        )
        try:
            report = json.loads(lines[-1])
        except json.JSONDecodeError as exc:
            raise AssertionError(
                f"holder {k} last stdout line is not JSON ({exc}): "
                f"{lines[-1][:500]!r}"
            )
        stamps.append((report["acquired"], report["ready"]))
    return abs(stamps[0][0] - stamps[1][0]), abs(stamps[0][1] - stamps[1][1])


@pytest.fixture(scope="module")
def lock_gaps(tmp_path_factory) -> tuple[tuple[float, float], tuple[float, float]]:
    """Both measurements, taken on ONE machine in ONE run so they can be
    compared rather than thresholded, with both pairs of holders meeting at
    their own barrier.

    🔑 A LITERAL THRESHOLD IS A FACT WITH A SHELF LIFE — the lesson from the
    spacing constant, aimed at a timing assertion. The barrier
    takes the holders' start and import times out of the comparison: `same`
    stays near `HOLD`, and only `different` moves with load, so `same /
    different` survives what `< 0.3s` cannot. The discriminating property was
    never "under 300ms"; it is "two names do not serialise while one name does",
    and that is a comparison.
    """
    d = tmp_path_factory.mktemp("locks")
    shared = str(d / "shared.lock")
    return (
        _acquire_gap(shared, shared, d / "barrier-same"),
        _acquire_gap(str(d / "a.lock"), str(d / "b.lock"), d / "barrier-different"),
    )


def test_one_lock_name_serialises_two_processes(lock_gaps):
    """LOAD-ROBUST: load can only make this gap longer, never shorter — so this
    one cannot flake, and it BLOCKS.

    ⭐ It also tests OUR code rather than the kernel's, and that was settled by
    mutation rather than argument: deleting the `fcntl.flock` call from `_ledger_lock`
    while leaving the
    context manager's shape intact fails this test and
    `test_two_processes_lose_nothing_under_the_lock`, and passes every other
    test in this file including the derivation assertion. A lock that no longer
    locks is invisible to a name check.
    """
    (same, same_ready), (different, different_ready) = lock_gaps
    print(f"gaps: same {same * 1000:.1f} ms, different {different * 1000:.1f} ms, "
          f"ready gaps {same_ready * 1000:.1f} ms and {different_ready * 1000:.1f} ms")
    assert same >= HOLD * 0.6, (
        f"two writers on ONE lock acquired {same:.2f}s apart with a {HOLD}s hold — "
        f"the lock is not excluding; ready gaps {same_ready * 1000:.1f} ms and "
        f"{different_ready * 1000:.1f} ms"
    )


def test_two_lock_names_do_not_exclude_each_other(lock_gaps):
    """POSITIVE CONTROL, and it is the defect itself.

    Another copy of this module derived the lock as `<dir>/quota_ledger.lock` while this
    module derives `<ledger>.lock`. Same ledger, two names — so for the window
    in which one process ran each, the mutual exclusion did not exist and the
    lost-update defect was live again THROUGH its own fix.

    Asserted RELATIVE to the serialised gap rather than against a fixed number:
    this is the load-fragile direction (scheduling delay pushes the gap UP), and
    a control that goes red under load reports "the harness cannot be trusted",
    which is the most confusing possible failure.
    """
    (same, same_ready), (different, different_ready) = lock_gaps
    print(f"gaps: same {same * 1000:.1f} ms, different {different * 1000:.1f} ms, "
          f"ready gaps {same_ready * 1000:.1f} ms and {different_ready * 1000:.1f} ms")
    assert different < same / 3, (
        f"two DIFFERENT lock names took {different:.2f}s apart against {same:.2f}s "
        f"for one name — they appear to be serialising, which is impossible; the "
        f"harness is wrong and the test above proves nothing; ready gaps "
        f"{same_ready * 1000:.1f} ms and {different_ready * 1000:.1f} ms"
    )


def test_the_barrier_makes_a_late_holder_meet(tmp_path):
    """Without the barrier this is the check that fails: holder 0 sleeps
    `LATE_DELAY` after its imports, so by the time it takes its lock holder 1
    has already done so and the two acquisitions are about `LATE_DELAY` apart
    for two names as well as one. With the barrier holder 1 waits for holder 0's
    ready file, both holders take their locks together and only the shared name
    serialises."""
    shared = str(tmp_path / "late-shared.lock")
    same, same_ready = _acquire_gap(
        shared, shared, tmp_path / "late-same-barrier", delays=(LATE_DELAY, 0.0))
    different, different_ready = _acquire_gap(
        str(tmp_path / "late-a.lock"), str(tmp_path / "late-b.lock"),
        tmp_path / "late-different-barrier", delays=(LATE_DELAY, 0.0))
    print(f"gaps: same {same * 1000:.1f} ms, different {different * 1000:.1f} ms, "
          f"ready gaps {same_ready * 1000:.1f} ms and {different_ready * 1000:.1f} ms")
    assert different < same / 3, (
        f"two DIFFERENT lock names took {different:.2f}s apart against {same:.2f}s "
        f"for one name — they appear to be serialising, which is impossible; the "
        f"barrier did not make the late holder meet the other; ready gaps "
        f"{same_ready * 1000:.1f} ms and {different_ready * 1000:.1f} ms"
    )


def test_the_lock_name_is_derived_from_the_ledger_name():
    """The derivation is the guarantee. A lock path set independently — even to
    something sensible — reintroduces the two-names hazard the moment anything
    else derives it differently.

    Both halves are asserted on purpose: the runtime value catches a WRONG name,
    the source line catches a RIGHT name assembled the wrong way, and neither
    check sees the other's failure.
    """
    import beacon.groundtruth.courtlistener_quota as q

    assert q.LEDGER_LOCK == q.LEDGER + ".lock"
    source = Path(q.__file__).read_text(encoding="utf-8")
    assert 'LEDGER_LOCK = LEDGER + ".lock"' in source, (
        "the lock name must be derived from LEDGER in the source, not assembled "
        "from parts that another implementation could assemble differently"
    )
