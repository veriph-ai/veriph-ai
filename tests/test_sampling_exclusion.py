"""Structural enforcement of the sampling-exclusion rule.

MCP's `sampling` primitive lets a server request model inference back through the
calling client. It is convenient — the server needs no model credentials of its
own — and for a verification layer it is fatal. A Claude-hosted agent that calls
Beacon would have Beacon's "independent" check answered by the same Claude
conversation that produced the text under review. Same-class self-check, exactly
what the layer exists to prevent, reintroduced at the protocol level.

Convention will not hold this line. A future contributor adding a feature will
reach for sampling because it is the path of least resistance, and the resulting
verdict will look identical to a real one. So the rule is enforced here: if
anything in the verification path acquires a sampling dependency, this fails.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "beacon"

#: Modules that may never obtain inference through the caller.
#: mcp_server.py is on this list deliberately — it is the module with a live MCP
#: session in scope, and therefore the one place where reaching for sampling is
#: both easy and plausible.
VERIFICATION_PATH = (
    "verifier",
    "checks",
    "gate.py",
    "schema.py",
    "mcp_server.py",
)

#: MCP's sampling primitive is `sampling/createMessage`; the Python SDK surfaces
#: it as create_message on the server session, plus these type names.
FORBIDDEN_SYMBOLS = {
    "create_message",
    "CreateMessageRequest",
    "CreateMessageResult",
    "SamplingMessage",
    "request_sampling",
}


def _verification_path_files() -> list[Path]:
    files: list[Path] = []
    for entry in VERIFICATION_PATH:
        target = SRC / entry
        if target.is_dir():
            files.extend(sorted(target.rglob("*.py")))
        elif target.exists():
            files.append(target)
    return files


def test_verification_path_files_exist() -> None:
    """Guard against the guard silently covering nothing."""
    files = _verification_path_files()
    assert len(files) >= 5, f"expected the verification path to have modules, got {files}"


@pytest.mark.parametrize("path", _verification_path_files(), ids=lambda p: p.name)
def test_no_sampling_dependency(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    for node in ast.walk(tree):
        # `from mcp... import ...` / `from ... import sampling`
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if "sampling" in module.lower():
                pytest.fail(
                    f"{path.name}:{node.lineno} imports from {module!r}. Sampling "
                    "routes inference through the calling client and voids verifier "
                    "independence."
                )
            for alias in node.names:
                if alias.name in FORBIDDEN_SYMBOLS or "sampling" in alias.name.lower():
                    pytest.fail(
                        f"{path.name}:{node.lineno} imports {alias.name!r} from "
                        f"{module!r}. This is an MCP sampling primitive and must not "
                        "appear in the verification path."
                    )

        # `import mcp.server.session` etc.
        if isinstance(node, ast.Import):
            for alias in node.names:
                if "sampling" in alias.name.lower():
                    pytest.fail(
                        f"{path.name}:{node.lineno} imports {alias.name!r}; sampling "
                        "is excluded from the verification path."
                    )

        # `session.create_message(...)`
        if isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_SYMBOLS:
            pytest.fail(
                f"{path.name}:{node.lineno} calls .{node.attr}(), an MCP sampling "
                "primitive. Beacon's verifier must use its own separately "
                "provisioned inference path."
            )


def test_verifier_identity_declares_no_proxying() -> None:
    """The shipped verifiers must attest that they are not proxied."""
    from beacon.verifier.base import AnthropicVerifier, StubVerifier

    for verifier in (StubVerifier(), AnthropicVerifier()):
        identity = verifier.identity
        assert identity.proxied_through_caller is False
        assert identity.separately_provisioned is True
        verifier.assert_independent()


def test_proxied_verifier_is_rejected() -> None:
    """A verifier that admits to proxying must not be able to produce a verdict."""
    from beacon.verifier.base import (
        IndependenceViolation,
        ModelTier,
        StubVerifier,
        VerifierIdentity,
    )

    class ProxiedVerifier(StubVerifier):
        @property
        def identity(self) -> VerifierIdentity:
            return VerifierIdentity(
                provider="caller",
                model="whatever-the-client-runs",
                tier=ModelTier.REASONING,
                proxied_through_caller=True,
            )

    with pytest.raises(IndependenceViolation, match="proxied"):
        ProxiedVerifier().assert_independent()
