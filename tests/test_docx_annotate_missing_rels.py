"""A Word file whose main document has no relationships part still gets its annotated copy.

The writer refused such a file ("no relationships part for its main document"), so no
annotated copy was written. The comments part needs only one relationship from the main
document, so the writer now creates `word/_rels/document.xml.rels` holding just that, and
adds the `rels` Default content type when the package has none. A relationships part that is
present but does not parse is still refused.

Word always writes the part, so only hand-built or unusual files lack it. Every file here is
built from XML strings; the names are made up.
"""
from __future__ import annotations

import io
import zipfile

import pytest

from beacon import docx_annotate as A
from beacon import docx_text as D
from docx_package_check import problems
from test_docx_annotate import BRIEF, DATE, _item, _part, _sha, _write

RELS = "word/_rels/document.xml.rels"
RELS_DEFAULT = '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'


def _without(data: bytes, name: str, replace: dict[str, str] | None = None) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            if info.filename == name:
                continue
            body = src.read(info.filename)
            if replace and info.filename in replace:
                body = replace[info.filename].encode("utf-8")
            dst.writestr(info, body)
    return out.getvalue()


def _annotate(tmp_path, data: bytes):
    src, doc = _write(tmp_path, data)
    dest = tmp_path / "brief.annotated.docx"
    result = A.write_annotated(src, dest, text_sha256=_sha(doc.text),
                               items=[_item(doc.text, "512 F.3d 101")], date=DATE)
    return src, dest, doc, result


NO_RELS = _without(BRIEF, RELS)


def test_the_input_really_has_no_relationships_part():
    with zipfile.ZipFile(io.BytesIO(NO_RELS)) as z:
        assert RELS not in z.namelist()
    with zipfile.ZipFile(io.BytesIO(BRIEF)) as z:
        assert RELS in z.namelist()


def test_a_missing_relationships_part_is_created_with_only_the_comments_relationship(tmp_path):
    src, dest, doc, result = _annotate(tmp_path, NO_RELS)
    assert result.comments_written == 1 and result.not_anchored == []
    rels = _part(dest, RELS)
    assert rels.count("<Relationship ") == 1
    assert f'Type="{D.REL_COMMENTS}"' in rels and 'Target="comments.xml"' in rels
    assert D.read_docx(dest).text == doc.text
    assert src.read_bytes() == NO_RELS


def test_only_the_comments_and_relationships_parts_are_added(tmp_path):
    _, dest, _, _ = _annotate(tmp_path, NO_RELS)
    with zipfile.ZipFile(io.BytesIO(NO_RELS)) as a, zipfile.ZipFile(dest) as b:
        assert set(b.namelist()) == set(a.namelist()) | {"word/comments.xml", RELS}
        for name in a.namelist():
            if name not in ("[Content_Types].xml", "word/document.xml"):  # the two parts with inserts
                assert b.read(name) == a.read(name), name


def test_the_rels_default_is_added_once_when_missing(tmp_path):
    assert "Extension=\"rels\"" not in zipfile.ZipFile(io.BytesIO(NO_RELS)).read("[Content_Types].xml").decode()
    _, dest, _, _ = _annotate(tmp_path, NO_RELS)
    ct = _part(dest, "[Content_Types].xml")
    assert ct.count('Extension="rels"') == 1
    assert 'PartName="/word/comments.xml"' in ct


def test_an_existing_rels_default_is_not_repeated(tmp_path):
    ct = zipfile.ZipFile(io.BytesIO(NO_RELS)).read("[Content_Types].xml").decode()
    with_default = _without(NO_RELS, "", {"[Content_Types].xml": ct.replace("<Default ", RELS_DEFAULT + "<Default ", 1)})
    _, dest, _, _ = _annotate(tmp_path, with_default)
    assert _part(dest, "[Content_Types].xml").count('Extension="rels"') == 1


def test_a_file_that_had_the_part_gains_no_rels_default(tmp_path):
    # The twin: with the part present, nothing changes in how the content types are written.
    _, dest, _, _ = _annotate(tmp_path, BRIEF)
    assert 'Extension="rels"' not in _part(dest, "[Content_Types].xml")
    assert _part(dest, RELS).count("<Relationship ") == 1


def test_the_copy_passes_the_package_checks_as_the_twin_does(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    _, made, _, _ = _annotate(tmp_path / "a", NO_RELS)
    _, twin, _, _ = _annotate(tmp_path / "b", BRIEF)
    # The test builder writes no `rels` Default, so the twin's .rels parts lack a content type.
    # The created part brings that Default, so the copy has no problem the twin lacks, and none at all.
    assert set(problems(made)) <= set(problems(twin))
    assert problems(made) == []


@pytest.mark.parametrize("broken", [
    '<?xml version="1.0"?><Relationships xmlns="x">',
    "not xml at all",
])
def test_a_relationships_part_that_is_present_but_broken_is_still_refused(tmp_path, broken):
    # Intake refuses it first, so no text is checked and no copy can be asked for; the writer,
    # handed the file anyway, refuses too, and writes nothing.
    data = _without(BRIEF, "", {RELS: broken})
    src = tmp_path / "brief.docx"
    src.write_bytes(data)
    with pytest.raises(D.Refused, match=r"document\.xml\.rels"):
        D.read_docx(src)
    dest = tmp_path / "out.docx"
    with pytest.raises((A.Refused, D.Refused)):
        A.write_annotated(src, dest, text_sha256="0" * 64, items=[], date=DATE)
    assert not dest.exists()
