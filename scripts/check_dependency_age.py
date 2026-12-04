"""Age quarantine for Python dependencies.

Most malicious package versions are caught and pulled within hours or days of
publication. Requiring a version to have aged in the wild therefore filters a
large class of supply-chain attack **with no knowledge of the specific attack,
no signature, and no advisory** — which is the only defence that works on the
day of the compromise rather than the day after.

The keyv/cacheable worm (2026-08-04) published between 09:30 and 10:15 UTC and
self-propagated within the hour. **Any age gate above a few hours stops it dead.**

Pattern taken from Swan Bitcoin's published CI hardening, adapted from npm
to pip. ⚠️ That source is vendor self-description and untested; the *mechanism* is
sound on its own terms, which is why this exists.

**It checks what is INSTALLED, not what is declared.** Declared dependencies are
the smaller risk: `keyv` reached this machine as a transitive dependency of
`eslint` and `got`, named in no manifest. The rule generalises — check the
resolved tree, not the manifest.

    python scripts/check_dependency_age.py                 # default 14 days
    python scripts/check_dependency_age.py --days 30
    python scripts/check_dependency_age.py --json          # for CI
"""

from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from importlib import metadata

PYPI = "https://pypi.org/pypi/{name}/json"

#: Packages knowingly allowed to be newer than the gate. Each entry needs a
#: reason and a date — an exception without a stated reason is indistinguishable
#: from an oversight, and one without a date never gets revisited.
ALLOWLIST: dict[str, tuple[str, str]] = {
    # "package": ("why", "YYYY-MM-DD"),
}


def installed_packages() -> dict[str, str]:
    out = {}
    for dist in metadata.distributions():
        name = dist.metadata["Name"]
        if name:
            out[name.lower().replace("_", "-")] = dist.version
    return out


def release_date(name: str, version: str, timeout: float) -> datetime | None:
    """Upload time of this exact version, or None if PyPI cannot tell us."""
    try:
        with urllib.request.urlopen(PYPI.format(name=name), timeout=timeout) as r:
            data = json.load(r)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None
    files = data.get("releases", {}).get(version) or []
    stamps = [f.get("upload_time_iso_8601") for f in files if f.get("upload_time_iso_8601")]
    if not stamps:
        return None
    return min(datetime.fromisoformat(s.replace("Z", "+00:00")) for s in stamps)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=14,
                    help="minimum age in days (default 14)")
    ap.add_argument("--timeout", type=float, default=8.0)
    ap.add_argument("--json", action="store_true", dest="as_json")
    a = ap.parse_args()

    cutoff = datetime.now(UTC) - timedelta(days=a.days)
    pkgs = installed_packages()

    too_new, unknown, allowed = [], [], []
    for name, version in sorted(pkgs.items()):
        when = release_date(name, version, a.timeout)
        if when is None:
            unknown.append((name, version))
            continue
        if when > cutoff:
            age = (datetime.now(UTC) - when).days
            entry = (name, version, when.date().isoformat(), age)
            (allowed if name in ALLOWLIST else too_new).append(entry)

    if a.as_json:
        print(json.dumps({
            "gate_days": a.days, "checked": len(pkgs),
            "too_new": too_new, "unknown": unknown, "allowed": allowed,
        }, indent=2))
        return 1 if too_new else 0

    print(f"age gate: {a.days} days · {len(pkgs)} installed packages checked\n")

    if too_new:
        print(f"⛔ {len(too_new)} package(s) newer than the gate:")
        for n, v, d, age in too_new:
            print(f"    {n}=={v}  published {d}  ({age}d old)")
        print()

    if allowed:
        print(f"allow-listed despite being newer ({len(allowed)}):")
        for n, v, d, age in allowed:
            why, since = ALLOWLIST[n]
            print(f"    {n}=={v}  ({age}d)  — {why} [{since}]")
        print()

    # Never silently drop these. A package PyPI cannot date is not a package
    # that passed; it is one that was not checked, and the difference is the
    # whole point of the exercise.
    if unknown:
        print(f"⚠️  {len(unknown)} package(s) NOT CHECKED — no PyPI release date "
              f"(local, editable, or private):")
        for n, v in unknown[:20]:
            print(f"    {n}=={v}")
        if len(unknown) > 20:
            print(f"    … and {len(unknown) - 20} more")
        print()

    if not too_new:
        print(f"✅ no installed package is newer than {a.days} days"
              + (f" ({len(unknown)} unverifiable — see above)" if unknown else ""))
    return 1 if too_new else 0


if __name__ == "__main__":
    raise SystemExit(main())
