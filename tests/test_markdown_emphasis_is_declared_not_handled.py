"""Markdown emphasis: declared unhandled in the EXTRACTOR.

A declared absence pinned by a test, so the production path cannot start
transforming input without someone deleting this file on purpose. The half that
strips the markers belongs to the evaluation code; it is tested in
`tests/test_lephantomcite_loader_strip.py`, which is not in a release.
"""

from __future__ import annotations

from beacon.extract import extract_citations


def test_the_extractor_does_not_strip_markers():
    """🔑 THE PINNED ABSENCE. `beacon.coverage` declares markdown unhandled and
    names this test. If someone adds stripping to the extractor, this fails —
    which is the intended signal to update the coverage claim in the same change
    rather than let the statement go stale."""
    wrapped = "(citing *Erie R. Co. v. Tompkins*, 304 U.S. 64 (1938))"
    names = [a.case_name for a in extract_citations(wrapped) if a.case_name]
    assert names == ["R. Co. v. Tompkins"], (
        "the extractor now handles markdown emphasis; update the CoverageClaim "
        "in beacon.coverage in this same change"
    )
