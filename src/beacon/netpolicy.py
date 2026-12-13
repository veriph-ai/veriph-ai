"""Whether Beacon may contact a host other than this machine.

`BEACON_NETWORK` is the one setting. It is read at every call, never cached, so
a process that changes it between requests sees the change.

Off is the default and wins over every other setting. Off is: unset, or exactly
``off``. On is: exactly ``on``. One exception, for CourtListener lookups only
(`lookups_enabled`): when the variable is unset, the answer `veriph-ai token` stored
decides. Anything else is invalid: the check is
case-sensitive and strips nothing, and an invalid value raises rather than
being read as either state.

The reasons below are the shared spelling between code and tests. Each names
`BEACON_NETWORK` so a reader can tell "not asked" from "asked and found
nothing".
"""

from __future__ import annotations

import ipaddress
import os

NETWORK_ENV = "BEACON_NETWORK"
OWN_NETWORKS_ENV = "BEACON_OWN_NETWORKS"

LOCAL_HOST_OFF = (
    "NOT RUN: BEACON_NETWORK is off, and the model's address is not on this "
    "machine, a private or link-local range, or a range BEACON_OWN_NETWORKS "
    "names; nothing was sent"
)

#: Names `veriph-ai token --lookups on` first, the step the install page teaches, and keeps
#: the variable as the alternative (ruled 2026-12-01).
NETWORK_OFF = (
    "NOT CHECKED: lookups are off; run veriph-ai token --lookups on (or set "
    "BEACON_NETWORK=on) to use the CourtListener API, or set BEACON_LOCAL_STORE"
)
DOCUMENT_NETWORK_OFF = "NOT CHECKED: BEACON_NETWORK is off; the document was not fetched"
QUOTA_NETWORK_OFF = (
    "NOT RUN: BEACON_NETWORK is off; the quota tool sends nothing to CourtListener"
)
SEARCH_NOT_CONFIGURED = (
    "NOT SEARCHED: the local search index is not configured (BEACON_DATA_ROOT is "
    "unset or empty) and BEACON_NETWORK is off"
)
SEARCH_NOT_USABLE = (
    "NOT SEARCHED: the local search index is not usable ({error}) and "
    "BEACON_NETWORK is off"
)
RATE_LIMITED = (
    "NOT CHECKED: CourtListener rate limit reached (HTTP 429) after {retries} "
    "retries; this source sends no more requests"
)
#: W-S1a (ruled 2026-12-07): the ledger's own window is full, so nothing was sent.
#: `{window}` is "the last hour" or "the last 24 hours".
QUOTA_STOP = (
    "NOT CHECKED: veriph.ai's CourtListener limit for {window} is reached ({used} of {cap}); "
    "no request was sent. Lookups can resume in about {minutes} minutes"
)
#: W-S1b: a Retry-After CourtListener sent is still in force, so nothing was sent.
QUOTA_STOP_WAIT = (
    "NOT CHECKED: CourtListener asked veriph.ai to wait (HTTP 429); no request was sent. "
    "Lookups can resume in about {minutes} minutes"
)
MODEL_NETWORK_OFF = (
    "NOT RUN: BEACON_NETWORK is off; this verifier sends to a model on another host"
)


class NetworkSettingInvalid(ValueError):
    """`BEACON_NETWORK` holds a value that is neither `on` nor `off`."""


class OwnNetworksInvalid(ValueError):
    """`BEACON_OWN_NETWORKS` holds an entry that is not an allowed range."""


#: The seven blocks a `BEACON_OWN_NETWORKS` entry may lie inside. `ipaddress`'s
#: own `is_private` and `is_global` cover different sets, so they are not used.
_OWN_NETWORK_BLOCKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)

#: The addresses a local-model client may reach with the network off and no
#: `BEACON_OWN_NETWORKS` setting: this machine, private, link-local and
#: unique-local. `100.64.0.0/10` is deliberately absent; it needs listing.
_OFFLINE_ALLOWED_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def network_enabled() -> bool:
    """True only for exactly ``on``; False for unset or exactly ``off``.

    Any other value raises `NetworkSettingInvalid`. The environment is read on
    every call and nothing is cached. This gates every send except CourtListener
    lookups (`lookups_enabled`): model calls, document fetches and the quota tool.
    The answer `veriph-ai token` stores never turns it on.
    """
    value = os.environ.get(NETWORK_ENV)
    if value is None or value == "off":
        return False
    if value == "on":
        return True
    raise NetworkSettingInvalid(
        f'BEACON_NETWORK must be "on" or "off" (unset means off); got {value!r}'
    )


def lookups_enabled() -> bool:
    """Whether CourtListener lookups may be sent: `BEACON_NETWORK` when it is set
    (same rules as `network_enabled`), else the answer `veriph-ai token` stored, else
    off (W-TOKEN K3). Read on every call, so `veriph-ai token --lookups off` holds
    from the next call. The stored answer enables CourtListener lookups ONLY, never
    a model send (ruled 2026-12-01: it keeps the question's sentence,
    "Citations you check will be sent to CourtListener", true)."""
    from beacon.user_settings import resolve_lookups

    return resolve_lookups()[0]


def own_networks() -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """The ranges `BEACON_OWN_NETWORKS` names, in order, duplicates kept.

    The setting is read on every call. Unset or empty gives no range. Entries
    are comma-separated literal addresses or CIDR ranges, each wholly inside
    one of the seven blocks above; a name, a scope id or any other entry
    raises `OwnNetworksInvalid`, and nothing is resolved.
    """
    value = os.environ.get(OWN_NETWORKS_ENV)
    if value is None or not value.strip():
        return ()
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for raw in value.split(","):
        entry = raw.strip()
        if not entry:
            continue
        if "%" in entry:
            raise OwnNetworksInvalid(
                f"{OWN_NETWORKS_ENV}: {entry!r} holds a scope id (%), which "
                "is not accepted"
            )
        try:
            network = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            raise OwnNetworksInvalid(
                f"{OWN_NETWORKS_ENV}: {entry!r} is not a literal address or "
                "CIDR range; nothing is resolved"
            ) from None
        if not any(
            network.version == block.version and network.subnet_of(block)
            for block in _OWN_NETWORK_BLOCKS
        ):
            raise OwnNetworksInvalid(
                f"{OWN_NETWORKS_ENV}: {entry!r} is not wholly inside a "
                "private, shared, link-local or unique-local range"
            )
        networks.append(network)
    return tuple(networks)


def host_allowed_offline(host: str) -> bool:
    """Whether a local-model client may send to `host` with the network off.

    `host` is the text `httpx.URL(url).host` gives. The rule judges that text
    only and resolves nothing. `own_networks()` is read first, so an invalid
    setting raises for every host.
    """
    own = own_networks()
    if host == "localhost":
        return True
    text = host
    bracketed = text.startswith("[") and text.endswith("]")
    if bracketed:
        text = text[1:-1]
    if "%" in text:
        return False
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    if bracketed and not isinstance(address, ipaddress.IPv6Address):
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    if any(
        address.version == network.version and address in network
        for network in _OFFLINE_ALLOWED_NETWORKS
    ):
        return True
    return any(
        address.version == network.version and address in network
        for network in own
    )


def user_agent() -> str:
    """The one User-Agent Beacon sends, read from the installed package version."""
    import beacon

    return f"veriph-ai/{beacon.__version__}"


CLOUD_MODEL_ENV = "BEACON_CLOUD_MODEL"


def cloud_model() -> str | None:
    """None for unset or exactly ``off``; ``anthropic`` or ``openai`` for exactly that value.

    Any other value raises `NetworkSettingInvalid`, the empty value included.
    The setting is read at every call, case-sensitive, and nothing is stripped.
    """
    value = os.environ.get(CLOUD_MODEL_ENV)
    if value is None or value == "off":
        return None
    if value in ("anthropic", "openai"):
        return value
    raise NetworkSettingInvalid(
        f'BEACON_CLOUD_MODEL must be "anthropic", "openai" or "off" (unset means off); '
        f"got {value!r}"
    )


NO_MODEL = "BEACON_LOCAL_VERIFIER_URL or BEACON_CLOUD_MODEL"
NO_LOCAL_MODEL_NAME = "BEACON_LOCAL_VERIFIER_MODEL"
NO_LOCAL_MODEL_URL = "BEACON_LOCAL_VERIFIER_URL"
NO_MODEL_SETTINGS = frozenset({NO_MODEL, NO_LOCAL_MODEL_NAME, NO_LOCAL_MODEL_URL})

LOCAL_ADVERSE_UNMEASURED = (
    "This finding came from a local model. This use of a local model for the "
    "adverse-authority check is not measured, so it is never FLAGGED: a finding "
    "that would be FLAGGED reads UNVERIFIED, with the model's note kept. No "
    "accuracy figure applies to it."
)
LOCAL_ADVERSE_CAPPED_PREFIX = "UNVERIFIED (a local model's suggestion, not measured): "

#: The same cap for any other verifier not on the gate's measured list
#: (`gate.ADVERSE_MEASURED_VERIFIERS`), for example a cloud provider whose use
#: for this check has not passed a measurement. `{model}` is the verifier's
#: provider and model, as its identity gives them.
UNMEASURED_ADVERSE = (
    "This finding came from {model}. This model's use for the adverse-authority "
    "check is not measured, so it is never FLAGGED: a finding that would be "
    "FLAGGED reads UNVERIFIED, with the model's note kept. No accuracy figure "
    "applies to it."
)
UNMEASURED_ADVERSE_CAPPED_PREFIX = "UNVERIFIED (a model's suggestion, not measured for this check): "
