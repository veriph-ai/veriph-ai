"""Beacon — independent verification layer for AI-generated legal work product."""

from beacon.schema import (
    Authority,
    CheckClass,
    Claim,
    ConflictEntry,
    Determination,
    Finding,
    GateStatus,
    MatterContext,
    Severity,
    VerificationRequest,
    VerificationVerdict,
)

__version__ = "1.1.0"

__all__ = [
    "Authority",
    "CheckClass",
    "Claim",
    "ConflictEntry",
    "Determination",
    "Finding",
    "GateStatus",
    "MatterContext",
    "Severity",
    "VerificationRequest",
    "VerificationVerdict",
    "__version__",
]
