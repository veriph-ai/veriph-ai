"""The garbled-text-layer LABEL.

The label means an OCR TEXT LAYER, so a page counts only when the image clause holds AND text is
shown in render mode 3 or 7 (H1), or shown in any mode before a later image that covers over half
the page (H2). H3 covers text in a VISIBLE mode shown AFTER such an image (all 9 converted misses
draw their OCR text that way). fired_by names every clause with pages ("h1", "h2+h3", ...). The
content-stream reader runs on qpdf.

The check labels and runs rather than refusing. Each synthetic shape gets the right state, and the
label reaches the CLI, intake.json and the record. The pdffonts/pdfimages parsers are tested
without poppler; everything else needs the pinned build.
"""

from __future__ import annotations

import json

import pytest

from beacon import cli, intake as I, pdf_sandbox as S, text_layer as L

import pdf_fixtures as F
from test_intake import POPPLER, QPDF, _pinned_available, _intake, _write, env, poppler  # noqa: F401
from test_store_build import isolated  # noqa: F401  (fixture)

needs_poppler = pytest.mark.skipif(_pinned_available() is not None, reason=str(_pinned_available()))

FONTS_HEAD = (b"name                                 type              encoding         emb sub uni object ID\n"
              b"------------------------------------ ----------------- ---------------- --- --- --- ---------\n")
IMAGES_HEAD = (b"page   num  type   width height color comp bpc  enc interp  object ID x-ppi y-ppi size ratio\n"
               b"--------------------------------------------------------------------------------------------\n")


def _home_apart(tmp_path, monkeypatch):
    """Point HOME at a new folder beside tmp_path. The sandbox denies the home folder, so when
    HOME and TMPDIR are one folder a fake tool in tmp_path is refused as inside the home before
    the version check this test is about."""
    home = tmp_path.parent / f"{tmp_path.name}-home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))


# ---------------------------------------------------------------- parsers (no poppler)


def test_sample_pages_are_scan_detects():
    assert L.sample_pages(5) == [0, 1, 2, 3, 4]
    assert L.sample_pages(100) == [int(i * 99 / 11) for i in range(12)]
    assert len(L.sample_pages(1000)) == L.SAMPLE


def test_pdffonts_columns_are_read_from_the_right():
    out = FONTS_HEAD + (b"AAAAAA+Times New Roman PS        TrueType          WinAnsi          yes yes yes      9  0\n"
                        b"Helvetica                            Type 1            Standard         no  no  no       3  0\n")
    assert L.parse_pdffonts(out) == (1, 1)
    assert L.parse_pdffonts(FONTS_HEAD) == (0, 0)


@pytest.mark.parametrize("bad", [b"garbage\n", FONTS_HEAD + b"Helvetica Type1 maybe no no 3 0\n"])
def test_pdffonts_output_that_does_not_parse_is_an_instrument_error(bad):
    with pytest.raises(S.InstrumentError):
        L.parse_pdffonts(bad)


def test_pdfimages_sizes_masks_and_unplaced_images():
    out = IMAGES_HEAD + (b"   1     0 image    2550  3300  gray    1   8  jpeg   no        10  0   300   300  1.2M  14%\n"
                         b"   1     1 smask    2550  3300  gray    1   8  image  no        11  0   300   300  9K  0.1%\n"
                         b"   1     2 mask     2550  3300  -       1   1  image  no        13  0   300   300  9K  0.1%\n"
                         b"   1     3 image       8     8  gray    1   8  image  no        12  0     0     0  64B 100%\n")
    assert L.parse_pdfimages(out, 1) == [(612.0, 792.0)]


def test_a_stencil_row_is_page_content():
    """A 1-bit image mask is how many black-and-white scans are drawn; an earlier version skipped it."""
    out = IMAGES_HEAD + b"   1     0 stencil  2550  3300  -       1   1  ccitt  no        10  0   300   300  60K  6%\n"
    assert L.parse_pdfimages(out, 1) == [(612.0, 792.0)]


def test_an_inline_image_row_is_one_field_short_and_still_page_content():
    """Poppler prints "[inline]" where the object and ID columns go. An earlier version read the
    short row as unparseable and sent the PDF to not_checked."""
    out = IMAGES_HEAD + b"   1     0 image    2550  3300  gray    1   8  image  no   [inline]   300   300  8M  100%\n"
    assert L.parse_pdfimages(out, 1) == [(612.0, 792.0)]


@pytest.mark.parametrize("bad", [b"nope\n", IMAGES_HEAD + b"   2     0 image 8 8 gray 1 8 image no 4 0 1 1 64B 1%\n",
                                 IMAGES_HEAD + b"   1     0 image 8 8\n"])
def test_pdfimages_output_that_does_not_parse_or_names_another_page_is_an_error(bad):
    with pytest.raises(S.InstrumentError):
        L.parse_pdfimages(bad, 1)


def test_font_map_signal_carries_counts_never_words():
    row = L.font_map_signal(" ".join(F.LIGATURE_WORDS))
    assert row == {"fired": True, "max_words_one_letter": len(F.LIGATURE_WORDS)}
    assert L.font_map_signal("McNamee and SunTrust")["fired"] is False


# ---------------------------------------------------------------- the four shapes


def _text(pdf_bytes, tmp_path):
    p = tmp_path / "f.pdf"
    p.write_bytes(pdf_bytes)
    with S.workdir() as td:
        raw = S.tool_output("pdftotext", ["-q"], S.stage(str(p), td), "o.txt", td)
    return str(p), raw.decode("utf-8")


@needs_poppler
def test_a_scan_with_an_ocr_layer_is_labelled(poppler, tmp_path):
    row = L.assess(*_text(F.scan_with_ocr_layer(3), tmp_path))
    assert row["state"] == "labelled" and row["lines"] == [L.LABEL_SCAN]
    assert row["scan"]["image_clause"] and row["scan"]["font_clause"] and row["scan"]["fired"]
    assert row["scan"]["r4_form"] is True
    assert row["scan"]["h1_pages"] == 3 and row["scan"]["fired_by"] == "h1"
    assert row["scan"]["qpdf"]["version"] == S.PINNED_QPDF_VERSION and len(row["scan"]["qpdf"]["sha256"]) == 64


@needs_poppler
def test_a_scan_drawn_as_a_stencil_mask_is_labelled(poppler, tmp_path):
    row = L.assess(*_text(F.scan_with_ocr_layer(3, stencil=True), tmp_path))
    assert row["state"] == "labelled" and row["scan"]["image_clause_pages"] == 3


@needs_poppler
def test_the_scan_rule_needs_a_majority_of_pages(poppler, tmp_path):
    assert L.assess(*_text(F.scan_with_ocr_layer(4, image_pages=[1, 2]), tmp_path))["state"] == "not_labelled"
    assert L.assess(*_text(F.scan_with_ocr_layer(4, image_pages=[1, 2, 3]), tmp_path))["state"] == "labelled"


@needs_poppler
def test_an_embedded_font_ocr_layer_IS_labelled_now_that_the_font_clause_does_not_decide(poppler, tmp_path):
    """This was once pinned as NOT labelled, and an earlier run missed real scans exactly so. The font
    clause no longer decides; r4_form still records what the r4 rule would say."""
    row = L.assess(*_text(F.scan_with_ocr_layer(3, embedded_font=True), tmp_path))
    assert row["scan"]["image_clause"] is True and row["scan"]["font_clause"] is False
    assert row["scan"]["r4_form"] is False
    assert row["state"] == "labelled" and row["lines"] == [L.LABEL_SCAN]


@needs_poppler
def test_visible_text_over_a_full_page_image_IS_labelled_again_in_v4(poppler, tmp_path):
    """The pin FLIPS on purpose: an earlier rule labelled this, a later one did not (no hidden
    text), and H3 labels it again, because the corpus's missed OCR layers are drawn exactly so. Its
    known cost: a born-digital brief over a full-page background image is labelled too."""
    row = L.assess(*_text(F.scan_with_ocr_layer(3, render_mode=0), tmp_path))
    assert row["scan"]["image_clause"] is True and row["scan"]["h3_pages"] == 3
    assert row["scan"]["h1_pages"] == 0 and row["scan"]["h2_pages"] == 0
    assert row["state"] == "labelled" and row["lines"] == [L.LABEL_SCAN] and row["scan"]["fired_by"] == "h3"


@needs_poppler
def test_visible_text_without_a_page_image_is_not_labelled(poppler, tmp_path):
    row = L.assess(*_text(F.scan_with_ocr_layer(3, image_pages=[], render_mode=0), tmp_path))
    assert row["scan"]["image_clause_pages"] == 0 and row["scan"]["h3_pages"] == 0
    assert row["state"] == "not_labelled"


def test_the_label_does_not_say_hidden():
    """H3 text is drawn in a visible mode, so the line must not claim it is hidden."""
    assert "hidden" not in L.LABEL_SCAN.lower()


@needs_poppler
def test_mode_7_text_is_hidden_text(poppler, tmp_path):
    row = L.assess(*_text(F.scan_with_ocr_layer(3, render_mode=7), tmp_path))
    assert row["state"] == "labelled" and row["scan"]["fired_by"] == "h1"


@needs_poppler
def test_hidden_text_without_a_page_image_is_not_labelled(poppler, tmp_path):
    row = L.assess(*_text(F.scan_with_ocr_layer(3, image_pages=[]), tmp_path))
    assert row["scan"]["image_clause_pages"] == 0 and row["state"] == "not_labelled"


V3_EXPECT = {  # kind -> (state, fired_by)
    "under_image": ("labelled", "h2"),                 # text drawn first, the scan painted over it
    "form_ocr": ("labelled", "h1"),                    # Tr 3 inside a Form XObject
    "inline_ocr": ("labelled", "h1"),                  # an inline-image scan with a Tr 3 layer
    "image_no_text": ("not_labelled", None),           # a scan with no text layer
    # The visible text after the image is H3, so these label. fired_by keeps their earlier point:
    # "3 Tr ... Tj" inside inline image DATA is not drawn (else "h1+h3"); Tr 3 inside q/Q is
    # restored before the text (else "h1").
    "inline_data_ops": ("labelled", "h3"),
    "inline_data_ops_filtered": ("labelled", "h3"),
    "tr_restored": ("labelled", "h3"),
    "blank_after_image": ("not_labelled", None),       # strings of spaces are not a text layer
    "image_in_form_then_text": ("labelled", "h3"),     # the covering image drawn inside a Form
    "small_image_text_then_cover": ("labelled", "h2"), # text after a SMALL image is not H3
}


@needs_poppler
@pytest.mark.parametrize("kind", sorted(V3_EXPECT))
def test_v3_shapes(poppler, tmp_path, kind):
    row = L.assess(*_text(F.v3_fixture(kind), tmp_path))
    state, fired_by = V3_EXPECT[kind]
    assert row["state"] == state and row["scan"]["fired_by"] == fired_by
    assert row["scan"]["image_clause"] is True


@needs_poppler
def test_a_soft_masked_overlay_drawn_last_IS_labelled_the_known_cost(poppler, tmp_path):
    """Pinned as a known cost: born-digital text, then a full-page soft-masked image drawn last (a
    watermark, a FILED stamp). H2 cannot see transparency, so it fires. How often H2-only fires are
    contradicted on real briefs is measured, and H2-only must pass that bar alone."""
    row = L.assess(*_text(F.v3_fixture("softmask_overlay"), tmp_path))
    assert row["state"] == "labelled" and row["scan"]["fired_by"] == "h2"


@needs_poppler
def test_a_self_drawing_form_is_not_checked_never_clean(poppler, tmp_path):
    row = L.assess(*_text(F.v3_fixture("self_form"), tmp_path))
    assert row["state"] == "not_checked" and row["scan"] is None


@needs_poppler
def test_qpdf_unset_or_failing_is_not_checked_never_clean(poppler, tmp_path, monkeypatch):
    pdf = F.scan_with_ocr_layer(3)
    monkeypatch.delenv(S.QPDF_ENV)
    assert L.assess(*_text(pdf, tmp_path))["state"] == "not_checked"
    monkeypatch.setenv(S.QPDF_ENV, QPDF)
    monkeypatch.setattr(S, "qpdf_stdout", lambda *a, **k: (_ for _ in ()).throw(S.InstrumentError("x")))
    assert L.assess(*_text(pdf, tmp_path))["state"] == "not_checked"
    monkeypatch.setattr(S, "qpdf_stdout", lambda *a, **k: b"{}")
    assert L.assess(*_text(pdf, tmp_path))["state"] == "not_checked"


@needs_poppler
def test_qpdf_at_another_version_is_refused(poppler, tmp_path, monkeypatch):
    _home_apart(tmp_path, monkeypatch)
    fake = tmp_path / "qpdf"
    fake.write_text("#!/bin/sh\necho 'qpdf version 12.4.2'\n")
    fake.chmod(0o700)
    monkeypatch.setenv(S.QPDF_ENV, str(fake))
    with pytest.raises(S.InstrumentError, match="pinned"):
        S.qpdf_tool()
    row = L.assess(*_text(F.scan_with_ocr_layer(3), tmp_path))
    why = f"qpdf is not the pinned {S.PINNED_QPDF_VERSION}: qpdf version 12.4.2"
    assert row["state"] == "not_checked" and row["lines"] == [L.LABEL_NOT_CHECKED.format(why=why)]


@needs_poppler
def test_a_born_digital_brief_is_not_labelled_and_prints_nothing(poppler, tmp_path):
    """No all-clear line is printed. The row and its counts still exist."""
    row = L.assess(*_text(F.brief(3), tmp_path))
    assert row["state"] == "not_labelled" and row["lines"] == []
    assert row["scan"]["image_clause_pages"] == 0 and row["scan"]["sampled"] == 3


@needs_poppler
def test_a_ligature_text_is_labelled_by_s2(poppler, tmp_path):
    row = L.assess(*_text(F.ligature_brief(3), tmp_path))
    assert row["state"] == "labelled" and row["lines"] == [L.LABEL_FONT_MAP]
    assert row["scan"]["fired"] is False


@needs_poppler
def test_a_malformed_pdfimages_output_is_not_checked_never_clean(poppler, tmp_path, monkeypatch):
    real = S.tool_stdout
    monkeypatch.setattr(S, "tool_stdout",
                        lambda name, *a, **k: b"junk\n" if name == "pdfimages" else real(name, *a, **k))
    row = L.assess(*_text(F.brief(3), tmp_path))
    assert row["state"] == "not_checked" and row["scan"] is None
    assert row["lines"][0].startswith("Whether this PDF's text layer reads correctly could not be checked (")
    assert len(row["lines"]) == 1


@needs_poppler
def test_not_checked_still_carries_s2(poppler, tmp_path, monkeypatch):
    monkeypatch.setattr(L, "scan_signal", lambda pdf: (_ for _ in ()).throw(S.InstrumentError("x")))
    row = L.assess(*_text(F.ligature_brief(3), tmp_path))
    assert row["state"] == "not_checked" and row["lines"][1] == L.LABEL_FONT_MAP


# ---------------------------------------------------------------- the label reaches all three places


@needs_poppler
def test_the_label_is_in_the_cli_and_intake_json(env, capsys):
    rc = _intake(_write(env / "scan.pdf", F.scan_with_ocr_layer(3)), env / "out")
    assert rc in cli.EXIT_CODES.values()
    rec = json.loads((env / "out" / I.RECORD_NAME).read_text())
    assert rec["text_layer"]["state"] == "labelled" and rec["text_layer"]["lines"] == [L.LABEL_SCAN]
    out = capsys.readouterr().out
    assert out.count(L.LABEL_SCAN) == 2                      # intake's summary, and beside the status
    status_at = out.index("STATUS:")
    assert L.LABEL_SCAN in out[status_at:out.index("audit event:")]


@needs_poppler
def test_a_wrong_qpdf_reads_not_checked_end_to_end(env, capsys, monkeypatch):
    """A qpdf at any version but the pinned one gives not_checked with its line, in intake.json and
    on screen, so a wrong binary cannot change a result silently. The scan fixture would read
    labelled under the pinned qpdf."""
    _home_apart(env, monkeypatch)
    fake = env / "qpdf"
    fake.write_text("#!/bin/sh\necho 'qpdf version 12.4.2'\n")
    fake.chmod(0o700)
    monkeypatch.setenv(S.QPDF_ENV, str(fake))
    rc = _intake(_write(env / "scan.pdf", F.scan_with_ocr_layer(3)), env / "out")
    assert rc in cli.EXIT_CODES.values()
    rec = json.loads((env / "out" / I.RECORD_NAME).read_text())
    why = f"qpdf is not the pinned {S.PINNED_QPDF_VERSION}: qpdf version 12.4.2"
    line = L.LABEL_NOT_CHECKED.format(why=why)
    assert rec["text_layer"]["state"] == "not_checked" and rec["text_layer"]["lines"] == [line]
    out = capsys.readouterr().out
    assert out.count(line) == 2 and L.LABEL_SCAN not in out


@needs_poppler
def test_the_tools_are_hashed_into_the_record(env):
    _intake(_write(env / "b.pdf", F.brief(3)), env / "out")
    rec = json.loads((env / "out" / I.RECORD_NAME).read_text())
    assert set(rec["converter"]["binaries_sha256"]) == set(S.TOOLS) >= {"pdffonts", "pdfimages"}


@needs_poppler
def test_nothing_prints_for_a_clean_brief_in_the_cli_and_intake_json_keeps_counts(env, capsys):
    _intake(_write(env / "b.pdf", F.brief(3)), env / "out")
    rec = json.loads((env / "out" / I.RECORD_NAME).read_text())
    assert rec["text_layer"]["state"] == "not_labelled" and rec["text_layer"]["lines"] == []
    assert rec["text_layer"]["scan"]["sampled"] == 3              # the counts stay in intake.json
    out = capsys.readouterr().out
    assert "text layer" not in out.lower()
    for line in (L.LABEL_SCAN, L.LABEL_FONT_MAP):
        assert line not in out
    assert not hasattr(L, "LABEL_NOT_LABELLED")
