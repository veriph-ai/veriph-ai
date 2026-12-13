"""The ONLY accounted path to the CourtListener API. One credential, one ledger, one lock.

**Written after a measurement script bypassed the request counter:** *a quota counter that a script can go around is not a counter, it is a
convention.* **Moved here 2026-09-02 as its durable home:** *a scratch worktree is not something
durable should depend on, and the alternative — Beacon keeping a second implementation — is the thing
not to build.*

> ### 🔑 **A second implementation is a second LEDGER, and a per-ledger view of a shared window is structurally blind: each copy sees only its own traffic and reads the other's spending as a fact about the tier.**

**LIMITS** — FLP Tier 1 (confirmed live on the account page 2026-09-02:
**10/min, 75/hour, 300/day**). *The daily window SLIDES 24 hours from each request — measured, not
assumed: 300 spent on 09-01 produced a 429 at 00:01 the next day, and the account page showed no usage
row for that day at all, because throttled requests are not counted by the server.*

## Three defects found and fixed, all worth reading before touching this

1. 🔴 **The ledger was read-modify-write with an atomic replace — correct for ONE process, silently
   lossy for two.** *Measured: two processes accounting 25 requests each left the ledger reading 25 of
   50.* **A lost update makes the ledger think it has MORE window left than it has, which is the one
   direction the account-before-the-request rule exists to prevent.** *Fixed with an exclusive `flock`
   held across read-check-space-account-write, so a second caller waits and then spaces from the first
   caller's REAL timestamp rather than its own stale read; measured after, 50 of 50. `flock` releases on
   process death, so a crash cannot wedge the credential.*
2. 🔴 **A short `Retry-After` was read as "the tier is not live" and downgraded the whole day.** *That
   inference is unsound for a SHARED credential: this ledger sees only its own requests, so the server
   can be at the cap while we are far under it.* **It fired in production — one collision enforced a
   125/day ceiling that was never ours and put a run to sleep for 18.8 hours.** *Now a short
   `Retry-After` is recorded as a shared-window collision and honoured; the fallback engages only on
   three inside an hour. **Three is tier doubt; one is somebody else's request.***
3. 🔴 **The tier-doubt rule misdiagnosed AGAIN, ten minutes after being written.** *It engaged the
   free envelope and slept a run for 17.8 hours under a 125/day ceiling that was never ours.* **The
   cause was neither the tier nor a co-tenant: the spacing was exactly 6.00s — precisely ten requests
   per rolling minute — so the client was RIDING the cap, and each refusal carried `Retry-After: 1`.* *Now: refusals at or under
   `BOUNDARY_RETRY_AFTER` are boundary collisions, honoured and never counted toward tier doubt, and the
   spacing carries headroom.*

> ### 🔑 **Three of the four defects have ONE shape: a LOCAL OBSERVATION read as a CONCLUSION ABOUT THE WORLD.** *"My ledger is under every cap and I was refused" is equally consistent with the tier not being live, a co-tenant spending the window, and us riding a boundary — and the client twice picked one and downgraded itself under a ceiling that was never ours.* ⭐ **The server sends the field that discriminates. Read it instead of inferring from what the ledger cannot see.**

4. **`_load` rebuilt a fixed schema and so dropped its own forensics at the next save** — *the record of
   WHY a fallback engaged was erased by the run that engaged it.* Every key now carries forward.

## Two things added in the move

* ⭐ **`account()` is a seam.** *The locked read-check-space-account-write block is callable without
  making a request, which is what lets the cross-process lock be TESTED — and the defect it fixes is
  invisible to any single-process test.*
* ⭐ **`authenticated=False` is still accounted.** *Taking a one-off check to the anonymous path does
  not spare the shared resource, it moves the spend onto the per-IP bucket, **whose accounting nobody
  can read at all** — not here, not by the caller. The ledger governs the TOTAL
  across both paths; the path choice is a minor preference.*

**The ledger's path (ruled 2026-12-07).** `$BEACON_CL_LEDGER` names it, as an absolute path; a
relative one is refused. Unset, the ledger is `courtlistener-ledger.json` in the veriph-ai settings
folder (`user_settings.settings_dir()`), created owner-only. **Limit: the ledger sees only this
machine.** Two machines that use one token keep two ledgers, and neither sees the other's requests;
every process on one machine that uses the same path shares one count.

**The envelope (ruled 2026-12-07).** `$BEACON_CL_TIER` is `tier1` (the default) or `free`; any
other value is a refused configuration. `free` lowers the envelope to FREE. The tier-doubt fallback
still drops to FREE, and nothing raises the envelope above the setting.

**`CourtListenerSource` routes through this module** (since 2026-12-08): the client it builds for
itself sends through `_LedgerTransport`, which takes a slot through `account()` for every HTTP request
that leaves, retries included, and writes a 429's `Retry-After` to the ledger through
`record_server_wait()`. An injected client, a local-store answer and a cached opinion take none.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from beacon import netpolicy
from beacon.file_lock import exclusive, replace_with_retry
from beacon.private_files import keep_mode, make_dirs, open_private

#: A `Retry-After` at or below this is the per-minute boundary, not a window.
#: Measured 2026-09-02: boundary refusals carried 1s; an exhausted daily window
#: carried 9,610s.
BOUNDARY_RETRY_AFTER = 5.0

#: The ledger named by `$BEACON_CL_LEDGER` when this module was imported. Unset, `_ledger_path`
#: reads the variable again at each call and then falls back to the settings-folder default, so
#: a process that sets it later, or a test that moves the settings folder, is followed.
LEDGER_ENV = "BEACON_CL_LEDGER"
LEDGER_FILE = "courtlistener-ledger.json"
TIER_ENV = "BEACON_CL_TIER"
LEDGER = os.environ.get("BEACON_CL_LEDGER", "")
#: 🔴 DERIVED FROM `LEDGER`, NEVER SET INDEPENDENTLY — a hazard found on
#: switching over, 2026-09-02, and it had defeated the very fix it belongs to.
#: One copy derived the lock as `{CORPUS}/quota_ledger.lock`; this module derives
#: `LEDGER + ".lock"`. Same ledger, DIFFERENT lock file, so while one process ran
#: each copy the mutual exclusion did not exist and the lost-update defect was
#: live again THROUGH its own fix. Measured: two writers
#: on one lock name serialise (the second waits the full hold); on two names
#: both acquire within 0.2s.
#:
#: ⚠️ **A shared resource needs a shared NAME for its lock, not two rules that
#: happen to agree** — and ours did not even happen to agree. **A broken lock
#: looks exactly like a working one: nothing distinguishes them until two
#: writers overlap, which is the only case the lock exists for.**
LEDGER_LOCK = LEDGER + ".lock"
#: The credential file, if any: `$BEACON_ENV_FILE` names it, and an empty value counts as unset.
#: There is no default path. The credential belongs to the account holder and lives beside the
#: repo, not in it; `.env` is gitignored and tracked at zero paths. The failure mode is benign by
#: construction: no file falls through to `QuotaStop("no credential")`, so a wrong value cannot
#: leak a token and cannot silently succeed. Set `COURTLISTENER_API_TOKEN` and this is never read.
ENV_FILE = os.environ.get("BEACON_ENV_FILE") or None
#: The ONE credential name. A `BEACON_CL_TOKEN_VAR` override was built and
#: withdrawn on 2026-09-04: CourtListener issues one token per account, the
#: override had no caller, and an unused switch reads as evidence a second
#: credential exists. Had it stayed, an override with no ledger of its own
#: would have had to be refused — two credentials on one 300/day count.
TOKEN_VAR = "COURTLISTENER_API_TOKEN"
UA = netpolicy.user_agent()

#: ⚠️ SPACING IS A BUDGET, NOT A BOUNDARY. 60/10 = 6.0s is exactly ten requests
#: per rolling minute, which RIDES the per-minute cap: a spacing of exactly
#: 6.00s took three refusals ~2 minutes apart, each carrying `Retry-After: 1`.
#: 6.6s is ~9/minute and has run clean since.
TIER1 = {"spacing": 6.6, "hourly": 75, "daily": 300}
FREE = {"spacing": 12.5, "hourly": 50, "daily": 125}
HOUR, DAY = 3600, 86400
RESUME_SLOTS = 10  # on a full daily window, wait until this many slots age out
#: The values `$BEACON_CL_TIER` accepts, and the envelope each gives. Unset means tier1.
TIERS = {"tier1": TIER1, "free": FREE}
DEFAULT_TIER = "tier1"


class QuotaSettingInvalid(netpolicy.NetworkSettingInvalid):
    """`$BEACON_CL_LEDGER` or `$BEACON_CL_TIER` holds a value this module refuses. A subclass of
    the invalid BEACON_NETWORK error, so every place that stops a run for that setting stops it
    for these, with one line, before anything is sent."""


_LEDGER_RELATIVE = ("$BEACON_CL_LEDGER is not an absolute path; set it to the one ledger file every "
                    "user of this credential shares")


def tier_setting() -> tuple[str, str]:
    """The tier name and where it came from: "default" or "environment". Read at every call.
    Case-sensitive, nothing stripped: any value but `tier1` or `free` raises."""
    raw = os.environ.get(TIER_ENV)
    if raw is None:
        return DEFAULT_TIER, "default"
    if raw in TIERS:
        return raw, "environment"
    raise QuotaSettingInvalid(
        f'{TIER_ENV} must be "tier1" or "free" (unset means {DEFAULT_TIER}); got {raw!r}'
    )


def default_ledger_path() -> str:
    """The ledger when `$BEACON_CL_LEDGER` is unset: in the veriph-ai settings folder."""
    from beacon.user_settings import settings_dir

    return str(settings_dir() / LEDGER_FILE)


def ledger_setting() -> tuple[str, str]:
    """The ledger's path and where it came from: "environment" or "default". Read at every
    call. A relative path raises: it would name a different file in each working folder."""
    path = LEDGER or os.environ.get(LEDGER_ENV, "")
    if not path:
        return default_ledger_path(), "default"
    if not os.path.isabs(path):
        raise QuotaSettingInvalid(_LEDGER_RELATIVE)
    return path, "environment"


def _ledger_path() -> str:
    return ledger_setting()[0]


def _lock_path() -> str:
    """The lock's path: the module's `LEDGER_LOCK` when it was set with the ledger, else the
    ledger's path plus `.lock`. Never set apart from the ledger."""
    path = LEDGER_LOCK
    if path == ".lock":
        return _ledger_path() + ".lock"
    if not os.path.isabs(path):
        raise QuotaSettingInvalid(_LEDGER_RELATIVE)
    return path


def _ensure_folder(path: str) -> None:
    """Create the ledger's folder owner-only when it is missing. The default folder is made as
    `veriph-ai token` makes it (user_settings), so on Windows it gets the same one-user DACL."""
    folder = os.path.dirname(path)
    if os.path.isdir(folder):
        return
    if path == default_ledger_path():
        from pathlib import Path

        from beacon.user_settings import _private_dir

        _private_dir(Path(folder))
    else:
        make_dirs(folder)


@contextlib.contextmanager
def _ledger_lock():
    """Exclusive across PROCESSES. Released by the OS if a holder dies, so a
    crash cannot wedge the credential."""
    # The path is checked first, so a relative ledger makes no file.
    # `exclusive` makes the lock file 0600 when it is new; an existing one keeps its mode.
    lock = _lock_path()
    _ensure_folder(lock)
    with exclusive(lock):
        yield


class QuotaStop(Exception):
    """Budget reached or the server refuses.

    `retry_in` (seconds) is set whenever waiting will help — rolling hour,
    rolling day, server `Retry-After`. It is None only for a soft budget the
    caller set, a missing credential, or a 429 that persists with no
    `Retry-After`.
    """

    def __init__(self, msg: str, retry_in: float | None = None, *, kind: str | None = None,
                 used: int | None = None, cap: int | None = None):
        super().__init__(msg)
        self.retry_in = retry_in
        #: "hour", "day", "server" (a Retry-After in force), "soft" or None.
        self.kind = kind
        self.used = used
        self.cap = cap


def _token() -> str:
    """The credential: environment first, then ENV_FILE — the exact name in
    either place, never a substring (`COURTLISTENER_API_TOKEN_OLD=` must not
    read as the token)."""
    from_env = os.environ.get(TOKEN_VAR)
    if from_env:
        return from_env.strip()
    if ENV_FILE is not None:
        try:
            with open(ENV_FILE, encoding="utf-8") as fh:
                for line in fh:
                    # Exact name, not a substring — but the real .env writes
                    # `export NAME=value`, and the first form of this test required
                    # the line to START with the name, so the DEFAULT credential
                    # stopped being found in the file. Counted, not assumed: three
                    # export lines, zero bare NAME= lines (2026-09-04). Strip the
                    # optional `export ` first.
                    bare = line.strip()
                    if bare.startswith("export "):
                        bare = bare[len("export "):].lstrip()
                    if bare.startswith(TOKEN_VAR + "="):
                        return bare.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            pass
    if ENV_FILE is None:
        raise QuotaStop(f"no credential: {TOKEN_VAR} is not set, and BEACON_ENV_FILE names no file; "
                        "nothing runs without one")
    raise QuotaStop(f"no credential — {TOKEN_VAR} is set in neither the environment nor {ENV_FILE}; nothing runs without one")


def _load() -> dict:
    path = _ledger_path()
    led = {"history": [], "fallback": False, "server_window_opens_at": 0.0,
           "day": time.strftime("%Y-%m-%d"), "requests": 0}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            old = json.load(fh)
        # Carry EVERY key forward: rebuilding a fixed schema silently dropped
        # the forensics (last_429, fallback_cleared) at the next save, so the
        # record of why a fallback engaged was erased by the run that engaged it.
        led.update(old)
        led["history"] = old.get("history") or old.get("recent") or []
        led["fallback"] = bool(old.get("fallback", False))
        led["server_window_opens_at"] = float(old.get("server_window_opens_at") or 0.0)
        led["day"] = old.get("day", led["day"])
        led["requests"] = int(old.get("requests", 0))
    now = time.time()
    led["history"] = [t for t in led["history"] if now - t < DAY]
    today = time.strftime("%Y-%m-%d")
    if led["day"] != today:  # informational calendar count only; the caps roll
        led["day"], led["requests"] = today, 0
    return led


def _save(led: dict) -> None:
    """Atomic replace through a PER-PROCESS temp file.

    🔴 Found 2026-09-02 while writing the cross-process test: the temp name was
    a single shared `LEDGER + ".tmp"`, so two writers wrote the same file and
    the first `os.replace` consumed it — the second then failed with
    `FileNotFoundError`. Every caller inside `account()` holds the lock, so this
    could not fire there; `clear_fallback` did not, and an operator clearing the
    fallback while a run was accounting could crash it or lose its write. The
    pid suffix makes the temp file private, and `clear_fallback` now takes the
    lock like everything else.
    """
    path = _ledger_path()
    tmp = f"{path}.tmp.{os.getpid()}"
    with open_private(tmp, "w", encoding="utf-8") as fh:
        json.dump(led, fh, indent=1)
    keep_mode(tmp, path)
    replace_with_retry(tmp, path)


def _limits(led: dict) -> dict:
    """The envelope in force: the tier-doubt fallback, then the setting. Never above the setting."""
    if led["fallback"]:
        return FREE
    return TIERS[tier_setting()[0]]


def requests_today() -> int:
    """Requests in the calendar day (informational; the caps are rolling)."""
    return _load()["requests"]


def requests_last_24h() -> int:
    return len(_load()["history"])


def in_fallback() -> bool:
    return _load()["fallback"]


def clear_fallback(reason: str) -> None:
    """Operator action with a stated reason (e.g. the account page shows the
    tier live). Recorded in the ledger. Takes the lock: it is a writer like any
    other, and an operator does this WHILE a run is going."""
    with _ledger_lock():
        led = _load()
        led["fallback"] = False
        led["fallback_cleared"] = {"at": time.time(), "reason": reason}
        _save(led)


def account(soft_budget: int | None = None) -> dict:
    """Take ONE slot: check every window, space, and record it — before the
    request is made, so a crash leaves the ledger high, never low.

    ⭐ Separated from `get()` so the cross-process lock can be tested without
    touching the network. The defect it guards — a lost update between two
    processes — cannot be seen by any single-process test.

    Returns what the ledger saw, for a caller that needs it in 429 forensics.
    Raises `QuotaStop` rather than making the caller check a return value.
    """
    with _ledger_lock():
        led = _load()
        lim = _limits(led)
        now = time.time()
        hist = led["history"]
        if led["server_window_opens_at"] > now:
            raise QuotaStop("server Retry-After in force",
                            retry_in=led["server_window_opens_at"] - now + 2, kind="server")
        if soft_budget is not None and led["requests"] >= soft_budget:
            raise QuotaStop(f"soft budget reached ({led['requests']} today)", kind="soft")
        if len(hist) >= lim["daily"]:
            k = min(RESUME_SLOTS, len(hist)) - 1
            wait = DAY - (now - hist[k]) + 2
            raise QuotaStop(f"rolling-day ceiling {lim['daily']} reached — "
                            f"{RESUME_SLOTS} slots free in ~{int(wait)}s",
                            retry_in=max(5.0, wait), kind="day", used=len(hist), cap=lim["daily"])
        recent = [t for t in hist if now - t < HOUR]
        if len(recent) >= lim["hourly"]:
            wait = HOUR + 10 - (now - recent[0])
            raise QuotaStop(f"rolling-hour ceiling {lim['hourly']} reached — "
                            f"retryable in ~{int(wait)}s", retry_in=max(5.0, wait),
                            kind="hour", used=len(recent), cap=lim["hourly"])
        last = hist[-1] if hist else 0.0
        gap = lim["spacing"] - (time.time() - last)
        if gap > 0:
            # Held INSIDE the lock on purpose: a second caller waits and then
            # spaces from this caller's real timestamp, not its own stale read.
            time.sleep(gap)
        led["requests"] += 1
        led["history"].append(time.time())
        # ⭐ Per-UTC-day tally, kept beside history and never pruned with it.
        # `history` is pruned at 24 hours, so after the fact the ledger cannot
        # reproduce the server's CALENDAR-day counts — and the account page
        # reports by day. This is the only way that page becomes evidence
        # against the ledger rather than a screenshot beside it. UTC is a choice
        # stated, not the server's known boundary.
        from datetime import datetime, timezone
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        led.setdefault("daily", {})[day] = led.get("daily", {}).get(day, 0) + 1
        _save(led)
        return {"hour": len(recent) + 1, "day": len(led["history"])}


def record_server_wait(seconds: float, url: str = "") -> None:
    """Record a 429 that CourtListenerSource received, as `_accounted` records the quota tool's:
    the same discrimination (`_classify_429`), so a boundary wait never counts toward tier
    doubt, and a third short wait inside an hour engages the fallback. Every process on this
    ledger then waits for it. A later wait already recorded is kept."""
    with _ledger_lock():
        led = _load()
        before = led["server_window_opens_at"]
        led["last_429"] = {"at": time.time(), "retry_after": seconds, "url": url,
                           "retry_after_source": "header", "via": "CourtListenerSource"}
        _classify_429(led, seconds)
        led["server_window_opens_at"] = max(before, led["server_window_opens_at"])
        _save(led)


def stop_text(exc: QuotaStop) -> str:
    """The served words for a stop (netpolicy W-S1a and W-S1b)."""
    import math

    minutes = max(1, math.ceil((exc.retry_in or 0) / 60))
    if exc.kind in ("hour", "day"):
        window = "the last hour" if exc.kind == "hour" else "the last 24 hours"
        return netpolicy.QUOTA_STOP.format(window=window, used=exc.used, cap=exc.cap, minutes=minutes)
    return netpolicy.QUOTA_STOP_WAIT.format(minutes=minutes)


def status() -> dict:
    """What doctor prints: the ledger, its source, the envelope and the requests seen. Takes no
    slot and creates no file: a missing ledger reads as no requests, and the lock is taken only
    when its file already exists."""
    path, source = ledger_setting()
    tier, tier_source = tier_setting()
    led = {"history": [], "fallback": False}
    if os.path.exists(path):
        lock = _lock_path()
        guard = exclusive(lock) if os.path.exists(lock) else contextlib.nullcontext()
        with guard:
            led = _load()
    now = time.time()
    return {"path": path, "source": source, "tier": tier, "tier_source": tier_source,
            "fallback": bool(led["fallback"]), "limits": _limits(led),
            "day": len(led["history"]), "hour": len([t for t in led["history"] if now - t < HOUR])}


#: Body keys a throttled 429 may carry. The endpoint's documentation spells it
#: `wait_util`; the sensible spelling is `wait_until`; both are read.
_WAIT_KEYS = ("wait_until", "wait_util")


def _wait_from_body(exc: urllib.error.HTTPError) -> tuple[float | None, str | None]:
    """(seconds to wait, which key supplied it) from a 429's JSON body, or (None, None)."""
    try:
        raw = exc.read()
        payload = json.loads(raw.decode("utf-8")) if raw else {}
    except (ValueError, UnicodeDecodeError, OSError):
        return None, None
    if not isinstance(payload, dict):
        return None, None
    for key in _WAIT_KEYS:
        value = payload.get(key)
        if not value:
            continue
        try:
            from datetime import datetime, timezone
            when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return max(0.0, (when - datetime.now(timezone.utc)).total_seconds()), f"body:{key}"
        except ValueError:
            return None, None
    return None, None


def _classify_429(led: dict, retry_after: float | None) -> tuple[str, float | None, bool]:
    """Record one 429 in the ledger `led` (loaded, under the lock) and say what it was.

    Returns the stop message, the retry delay, and whether this 429 engaged the tier-doubt
    fallback. The caller saves the ledger. One copy, shared by the quota tool's `_accounted`
    and by CourtListenerSource's counted transport (`record_server_wait`), so the
    Retry-After discrimination below cannot drift between them.
    """
    if retry_after is not None and retry_after <= BOUNDARY_RETRY_AFTER:
        # 🔑 THE SERVER SENDS THE FIELD THAT DISCRIMINATES. A
        # `Retry-After` of a second or two means "you are a second
        # early" — a per-minute boundary we are riding. An exhausted
        # window returns thousands (9,610s, measured 2026-09-02). This
        # is OURS to fix by spacing, and it must never accumulate
        # toward doubt about the tier.
        boundary = [t for t in led.get("boundary_collisions", [])
                    if time.time() - t < HOUR]
        boundary.append(time.time())
        led["boundary_collisions"] = boundary
        led["server_window_opens_at"] = time.time() + retry_after
        return (f"429 (Retry-After {retry_after:g}s) — per-minute "
                f"boundary, {len(boundary)} in the last hour; widen the "
                "spacing rather than doubting the tier", retry_after + 2, False)
    if retry_after is not None and retry_after <= 60:
        # A short Retry-After while OUR ledger is under every cap does
        # not mean the tier is wrong: the credential is shared and this
        # ledger sees only its own requests. Three inside an hour is
        # tier doubt; one is somebody else's request.
        collisions = [t for t in led.get("shared_window_collisions", [])
                      if time.time() - t < HOUR]
        collisions.append(time.time())
        led["shared_window_collisions"] = collisions
        led["server_window_opens_at"] = time.time() + retry_after
        engaged = len(collisions) >= 3 and not led["fallback"]
        if engaged:
            led["fallback"] = True
        return (f"429 (Retry-After {int(retry_after)}s) — shared-window "
                f"collision {len(collisions)} in the last hour", retry_after + 2, engaged)
    if retry_after is None:
        return "429 with no Retry-After", None, False
    led["server_window_opens_at"] = time.time() + retry_after
    return (f"429: server window opens in {int(retry_after)}s "
            f"(ledger saw {len(led['history'])} in 24h)", retry_after + 2, False)


def _accounted(req: urllib.request.Request, url: str, seen: dict) -> dict:
    """The ONE accounted request path. `get` and `post` both end here.

    🔑 Extracted 2026-09-04 when `post` was added for `citation-lookup`. The
    alternative — copying the forty lines below into `post` — is two copies of
    the Retry-After discrimination that agree today, and that discrimination
    (a 2-second boundary is OURS; a 9,610-second window is the tier) is exactly
    the kind of logic that drifts when duplicated. One path, one place to fix.
    `tests/test_quota_post_and_claims_fingerprint.py` asserts by inspection
    that neither `get` nor `post` carries a 429 branch of its own.
    """
    # Checked on every request, before the socket is opened. The quota tool does
    # not honour the CourtListenerSource rate-limit stop.
    if not netpolicy.network_enabled():
        raise RuntimeError(netpolicy.QUOTA_NETWORK_OFF)
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code != 429:
            raise
        retry_after = exc.headers.get("Retry-After")
        retry_after = float(retry_after) if retry_after and retry_after.strip().isdigit() else None
        retry_source = "header" if retry_after is not None else None
        if retry_after is None:
            # 🔑 `citation-lookup` throttles on its own — 60 valid citations a
            # minute, separate from the daily cap — and reports it with NO
            # Retry-After header: a 429 whose JSON BODY carries an ISO-8601
            # datetime. Read only the header and that 429 classes as
            # "no Retry-After", non-retryable, and a run that needed one
            # minute is truncated.
            # ⚠️ The documentation spells the key `wait_util`. Whether that is
            # the docs' typo or the API's, a parser keyed on one spelling is a
            # query that cannot match the other, so both are accepted and the
            # one seen is recorded.
            retry_after, retry_source = _wait_from_body(exc)
        with _ledger_lock():
            led = _load()
            # ⭐ `seen` is the ledger's OWN account of the window at the moment
            # the slot was taken — its prediction, recorded beside the
            # server's Retry-After so a disagreement between them is a fact
            # on the first occurrence, not a guess. It is recorded for an
            # endpoint (`citation-lookup`) suspected of carrying its own
            # throttle separate from the 300/day.
            led["last_429"] = {"at": time.time(), "retry_after": retry_after, "url": url,
                               "retry_after_source": retry_source,
                               "method": req.get_method(),
                               "ledger_24h": len(led["history"]), "ledger_hour": seen["hour"],
                               "ledger_seen_at_slot": seen}
            msg, retry_in, engaged = _classify_429(led, retry_after)
            if engaged:
                print("Third short Retry-After inside an hour while under every cap — "
                      "tier may not be as assumed; FALLING BACK to the free envelope. "
                      "Report this.", flush=True)
            _save(led)
        if retry_in is None:
            raise QuotaStop(msg) from exc
        raise QuotaStop(msg, retry_in=retry_in) from exc




def get(url: str, soft_budget: int | None = None, *, authenticated: bool = True) -> dict:
    """One accounted, spaced, hourly-and-daily-capped GET.

    `authenticated=False` still takes a slot: an anonymous request does not
    spare the shared resource, it moves the spend to the per-IP bucket, whose
    accounting nobody can read. The ledger governs the TOTAL.
    """
    seen = account(soft_budget)
    headers = {"User-Agent": UA}
    if authenticated:
        headers["Authorization"] = f"Token {_token()}"
    return _accounted(urllib.request.Request(url, headers=headers), url, seen)


def post(url: str, data: dict, soft_budget: int | None = None, *, authenticated: bool = True,
         encoding: str = "form") -> dict:
    """One accounted, spaced, hourly-and-daily-capped POST — same ledger, same
    lock, same 429 path as `get`, because a second client on one ledger is the
    hazard this project has paid for six times.

    Built for `POST /api/rest/v4/citation-lookup/`, which normalises the
    citation SERVER-side — so "154 f4th 1289" and "154 F.4th 1289" resolve the
    same way with no normaliser of ours in the path. A `search` query would
    need one, and a normaliser brings the empty-query hazard: a query that
    could not match looks like one that found nothing.

    🔴 ENCODING IS FORM BY DEFAULT — corrected 2026-09-04 after eight live
    requests. The first version sent a JSON body. The endpoint's documented
    example is `curl --data 'text=…'` — application/x-www-form-urlencoded —
    and a form-reading view handed a JSON body sees NO `text` field at all.
    The documented response for text with no citations is `[]`. So eight
    certain positives returned `[]`, which is exactly what an empty text
    returns, and the plants were never tested. The first body was built from a
    proposal's `data={"text": …}` and read as JSON, when in the `requests` idiom
    `data=` IS form-encoded. The fix is from the endpoint's documentation, not
    from the report of the failure. `encoding="json"` remains for an endpoint
    that documents it.

    The endpoint takes up to 250 citations / 64,000 characters in one `text`
    and returns a LIST of entries, one per citation found; callers posting one
    citation read `entries[0]`.
    """
    seen = account(soft_budget)
    if encoding == "form":
        body = urllib.parse.urlencode(data).encode("utf-8")
        ctype = "application/x-www-form-urlencoded"
    elif encoding == "json":
        body = json.dumps(data).encode("utf-8")
        ctype = "application/json"
    else:
        raise ValueError(f"encoding must be 'form' or 'json', not {encoding!r}")
    headers = {"User-Agent": UA, "Content-Type": ctype}
    if authenticated:
        headers["Authorization"] = f"Token {_token()}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    return _accounted(req, url, seen)


def probe(url: str = "https://www.courtlistener.com/api/rest/v4/parties/?docket=4148&page_size=1") -> dict:
    """One accounted request that REPORTS what the server said instead of raising."""
    try:
        get(url)
        return {"ok": True, "retry_in": None, "opens_at": None}
    except QuotaStop as exc:
        opens = (time.strftime("%Y-%m-%d %H:%M %Z", time.localtime(time.time() + exc.retry_in))
                 if exc.retry_in else None)
        return {"ok": False, "msg": str(exc), "retry_in": exc.retry_in, "opens_at": opens}
