"""Where Beacon's local data folder is: one setting, so a move of the folder is one setting
and not a path edit in every file.

`$BEACON_DATA_ROOT` names the folder; there is no default. A path derived from the setting
survives later moves of the folder.

A SET but EMPTY `$BEACON_DATA_ROOT` raises rather than being treated as unset: a configured
value that is wrong must say so.

⚠️ No module reads the root at import. A caller that keeps the result of `data_root()` keeps that
value; set the variable before the call.
"""
from __future__ import annotations

import os
from pathlib import Path

DATA_ROOT_ENV = "BEACON_DATA_ROOT"
_UNSET = f"${DATA_ROOT_ENV} is not set; set it to the folder that holds veriph.ai's local data"
_EMPTY = f"${DATA_ROOT_ENV} is set but empty; set it to the folder that holds veriph.ai's local data"


def data_root() -> Path:
    configured = os.environ.get(DATA_ROOT_ENV)
    if configured is None:
        raise ValueError(_UNSET)
    if not configured:
        raise ValueError(_EMPTY)
    return Path(configured)


def data_root_if_set() -> Path | None:
    """`data_root()` when the variable is set, `None` when it is unset. An empty value raises."""
    configured = os.environ.get(DATA_ROOT_ENV)
    if configured is None:
        return None
    if not configured:
        raise ValueError(_EMPTY)
    return Path(configured)
