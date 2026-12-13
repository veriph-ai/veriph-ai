"""Default folders and the audit log file name: the 1.2 names, and the old ones still read.

In 1.2 the default data and cache folders are named veriph-ai, and the logs written in the
working folder are veriph-ai-audit.jsonl (a check run), veriph-ai-call-log (the MCP server) and
veriph-ai-lookup-log (its lookup tool). Each typed name keeps working for one
release: where the new default does not exist and the old one does, the old one is used, and
doctor says so. Nothing is moved, copied or created here. The old names stop being read in 1.3.

Environment variables (BEACON_*) and the package name keep their names; a path named in an
environment variable is used as given and never falls back.
"""

from __future__ import annotations

import os
from pathlib import Path

NEW = "veriph-ai"
OLD = "beacon"
AUDIT_FILE = "veriph-ai-audit.jsonl"
OLD_AUDIT_FILE = "beacon-audit.jsonl"
CALL_LOG = "veriph-ai-call-log"
OLD_CALL_LOG = "beacon-call-log"
LOOKUP_LOG = "veriph-ai-lookup-log"
OLD_LOOKUP_LOG = "beacon-lookup-log"
STORE_FILE = "beacon.sqlite"


def prefer(new: Path, old: Path) -> Path:
    """The new path, unless it does not exist and the old one does."""
    return old if (not new.exists() and old.exists()) else new


def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"))


def _cache_home() -> Path:
    return Path("~/.cache").expanduser()


def store_paths() -> list[Path]:
    """Where a local store is looked for, new folder first."""
    return [_data_home() / name / "courtlistener" / STORE_FILE for name in (NEW, OLD)]


def statute_dirs() -> list[Path]:
    """Where a statute index is looked for, new folder first."""
    return [_data_home() / name / "statutes" for name in (NEW, OLD)]


def opinion_cache() -> Path:
    return prefer(_cache_home() / NEW / "opinions", _cache_home() / OLD / "opinions")


def snapshot_dir() -> Path:
    return prefer(_cache_home() / NEW / "snapshots", _cache_home() / OLD / "snapshots")


def _in_working_folder(new: str, old: str) -> str:
    return "./" + prefer(Path(new), Path(old)).name


def audit_log() -> str:
    """The check run's default audit log, in the working folder."""
    return _in_working_folder(AUDIT_FILE, OLD_AUDIT_FILE)


def call_log() -> str:
    """The MCP server's default call log, in the working folder."""
    return _in_working_folder(CALL_LOG, OLD_CALL_LOG)


def lookup_log() -> str:
    """The lookup tool's default log, in the working folder."""
    return _in_working_folder(LOOKUP_LOG, OLD_LOOKUP_LOG)


def fallbacks() -> list[str]:
    """One sentence for each default that is read from its old name now. Empty when none is."""
    pairs = [
        ("BEACON_LOCAL_STORE", "local store", *store_paths()),
        ("BEACON_STATUTE_DIR", "statute index", *statute_dirs()),
        ("BEACON_OPINION_CACHE", "opinion cache", _cache_home() / NEW / "opinions", _cache_home() / OLD / "opinions"),
        ("BEACON_SNAPSHOT_DIR", "snapshot cache", _cache_home() / NEW / "snapshots", _cache_home() / OLD / "snapshots"),
        ("BEACON_AUDIT_LOG", "audit log", Path(AUDIT_FILE).absolute(), Path(OLD_AUDIT_FILE).absolute()),
        ("BEACON_CALL_LOG", "MCP call log", Path(CALL_LOG).absolute(), Path(OLD_CALL_LOG).absolute()),
        ("BEACON_LOOKUP_LOG", "lookup log", Path(LOOKUP_LOG).absolute(), Path(OLD_LOOKUP_LOG).absolute()),
    ]
    return [f"{label}: reading the old name {old}; rename it to {new} (the old name is read through 1.2)"
            for env, label, new, old in pairs
            if not os.environ.get(env) and prefer(new, old) == old]
