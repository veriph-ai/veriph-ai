"""Word write-back's writer: comments and colour inserted into a copy, never re-serialized.

Every .docx here is built in the test from XML strings, with intake's builders: no fixture file.
Each refusal or non-placement has a twin that is placed, so a test cannot pass because the
writer places nothing. All names here are made up.
"""
from __future__ import annotations

import hashlib
import io
import zipfile

import pytest

from beacon import docx_annotate as A
from beacon import docx_text as D
from test_docx_intake import W_NS, P, R, _doc, docx

DATE = "2026-12-05T20:00:00Z"


def _write(tmp_path, data: bytes, name: str = "brief.docx"):
    src = tmp_path / name
    src.write_bytes(data)
    return src, D.read_docx(src)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _item(text: str, words: str, colour="red", *, nth: int = 0, rank: int = 0, label=None, lines=None) -> A.Item:
    start = -1
    for _ in range(nth + 1):
        start = text.index(words, start + 1)
    return A.Item(start=start, end=start + len(words), author="veriph.ai FLAGGED", colour=colour,
                  lines=lines or ["FLAGGED: test"], rank=rank, label=label or words)


def _annotate(tmp_path, data: bytes, *picks, colour="red"):
    src, doc = _write(tmp_path, data)
    items = [_item(doc.text, w, colour) if isinstance(w, str) else w(doc.text) for w in picks]
    dest = tmp_path / "brief.annotated.docx"
    result = A.write_annotated(src, dest, text_sha256=_sha(doc.text), items=items, date=DATE)
    return src, dest, doc, result


def _part(path, name: str) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read(name).decode("utf-8")


def _highlighted(path) -> list[tuple[str, str]]:
    """(text, highlight) for each run with text in the main part, in order."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(_part(path, "word/document.xml"))
    out = []
    for run in root.iter(f"{{{W_NS}}}r"):
        t = "".join(x.text or "" for x in run.iter(f"{{{W_NS}}}t"))
        if not t:
            continue
        hl = run.find(f"{{{W_NS}}}rPr/{{{W_NS}}}highlight")
        out.append((t, hl.get(f"{{{W_NS}}}val") if hl is not None else None))
    return out


BRIEF = docx(P(R("The rule is settled. See Alder v. Birch, 512 F.3d 101 (9th Cir. 2008), and others.")))


def test_a_citation_inside_one_run_is_split_out_and_coloured(tmp_path):
    _src, dest, doc, result = _annotate(tmp_path, BRIEF, "512 F.3d 101")
    assert result.comments_written == 1 and result.not_anchored == []
    assert _highlighted(dest) == [
        ("The rule is settled. See Alder v. Birch, ", None),
        ("512 F.3d 101", "red"),
        (" (9th Cir. 2008), and others.", None),
    ]
    assert D.read_docx(dest).text == doc.text
    comments = _part(dest, "word/comments.xml")
    assert 'w:author="veriph.ai FLAGGED"' in comments and "FLAGGED: test" in comments


def test_the_original_file_is_not_changed(tmp_path):
    src, _dest, _, _ = _annotate(tmp_path, BRIEF, "512 F.3d 101")
    assert src.read_bytes() == BRIEF


def test_every_original_byte_stays_in_order(tmp_path):
    _src, dest, _, _ = _annotate(tmp_path, BRIEF, "512 F.3d 101")
    before = zipfile.ZipFile(io.BytesIO(BRIEF)).read("word/document.xml")
    after = zipfile.ZipFile(dest).read("word/document.xml")
    it = iter(after)
    assert all(b in it for b in before), "the original bytes are a subsequence of the copy's"


def test_untouched_parts_are_byte_equal_and_the_comments_part_is_wired(tmp_path):
    extra = {"word/media/image1.png": b"\x89PNG not really"}
    data = docx(P(R("See Alder v. Birch, 512 F.3d 101.")), extra=extra)
    _, dest, _, _ = _annotate(tmp_path, data, "512 F.3d 101")
    with zipfile.ZipFile(io.BytesIO(data)) as a, zipfile.ZipFile(dest) as b:
        assert b.read("word/media/image1.png") == a.read("word/media/image1.png")
        assert set(b.namelist()) == set(a.namelist()) | {"word/comments.xml"}
    assert 'Target="comments.xml"' in _part(dest, "word/_rels/document.xml.rels")
    assert 'PartName="/word/comments.xml"' in _part(dest, "[Content_Types].xml")


def test_an_item_that_is_a_whole_run_is_marked_outside_it(tmp_path):
    data = docx(P(R("See "), R("Alder v. Birch", "<w:i/>"), R(", 512 F.3d 101.")))
    _, dest, _, _ = _annotate(tmp_path, data, "Alder v. Birch")
    xml = _part(dest, "word/document.xml")
    assert xml.count("<w:r>") + xml.count("<w:r ") == 4, "three runs and the reference run: no split"
    assert _highlighted(dest)[1] == ("Alder v. Birch", "red")
    assert "<w:i/><w:highlight" in xml


def test_an_item_across_runs_colours_each_and_keeps_the_schema_order(tmp_path):
    data = docx(P(R("See "), R("Alder v.", "<w:b/><w:u w:val=\"single\"/>"), R(" Birch, 512 F.3d 101.")))
    _, dest, _, _ = _annotate(tmp_path, data, "Alder v. Birch")
    assert [h for _, h in _highlighted(dest)] == [None, "red", "red", None]
    xml = _part(dest, "word/document.xml")
    assert '<w:b/><w:highlight w:val="red"/><w:u w:val="single"/>' in xml


def test_a_run_with_its_own_highlight_keeps_it_and_is_reported(tmp_path):
    data = docx(P(R("See "), R("Alder v. Birch", '<w:highlight w:val="cyan"/>'), R(", 512 F.3d 101.")))
    _, dest, _, result = _annotate(tmp_path, data, "Alder v. Birch")
    assert _highlighted(dest)[1] == ("Alder v. Birch", "cyan")
    assert result.uncoloured == ["Alder v. Birch"]
    assert result.comments_written == 1


def test_a_run_with_shading_is_not_coloured_and_its_twin_is(tmp_path):
    shaded = docx(P(R("See Alder v. Birch, 512 F.3d 101.", '<w:shd w:val="clear" w:fill="FFFF00"/>')))
    _, dest, _, result = _annotate(tmp_path, shaded, "512 F.3d 101")
    assert all(h is None for _, h in _highlighted(dest)) and result.uncoloured == ["512 F.3d 101"]
    (tmp_path / "twin").mkdir()
    _, dest2, _, result2 = _annotate(tmp_path / "twin", docx(P(R("See Alder v. Birch, 512 F.3d 101."))), "512 F.3d 101")
    assert ("512 F.3d 101", "red") in _highlighted(dest2) and result2.uncoloured == []


def test_no_colour_writes_no_highlight(tmp_path):
    _, dest, _, result = _annotate(tmp_path, BRIEF, "512 F.3d 101", colour=None)
    assert all(h is None for _, h in _highlighted(dest))
    assert "highlight" not in _part(dest, "word/document.xml")
    assert result.comments_written == 1


def test_a_split_inside_text_preserves_the_edge_space(tmp_path):
    body = '<w:p><w:r><w:t>See Alder v. Birch, 512 F.3d 101 here.</w:t></w:r></w:p>'
    data = docx("", doc_xml=_doc(body))
    _, dest, _, _ = _annotate(tmp_path, data, "512 F.3d 101")
    xml = _part(dest, "word/document.xml")
    assert '<w:t xml:space="preserve">See Alder v. Birch, </w:t>' in xml


def test_entities_and_wide_characters_are_counted_as_one_character(tmp_path):
    data = docx(P(R("Smith &amp; Jones — Ünal, 512 F.3d 101 &#167; 3.")))
    _, dest, _, _ = _annotate(tmp_path, data, "512 F.3d 101")
    assert ("512 F.3d 101", "red") in _highlighted(dest)


def test_an_item_in_a_footnote_is_marked_in_the_footnotes_part(tmp_path):
    body = P(R("The rule."), '<w:r><w:footnoteReference w:id="1"/></w:r>')
    data = docx(body, footnotes={"1": P(R("See Alder v. Birch, 512 F.3d 101."))})
    _, dest, _, result = _annotate(tmp_path, data, "512 F.3d 101")
    assert result.not_anchored == []
    assert "commentReference" in _part(dest, "word/footnotes.xml")
    assert "commentReference" not in _part(dest, "word/document.xml")


def test_an_item_from_the_body_into_a_note_is_not_placed_and_its_twin_is(tmp_path):
    body = P(R("The rule is settled."), '<w:r><w:footnoteReference w:id="1"/></w:r>')
    data = docx(body, footnotes={"1": P(R("See Alder v. Birch, 512 F.3d 101."))})

    def across(text):
        return A.Item(start=text.index("settled"), end=text.index("Alder") + 5, author="a",
                      colour="red", lines=["x"], label="across")

    _, _dest, _, result = _annotate(tmp_path, data, across, "settled")
    assert result.not_anchored == [("across", "it crosses from the body into a note, or between notes")]
    assert result.comments_written == 1


def test_an_item_across_two_body_paragraphs_is_one_range(tmp_path):
    data = docx(P(R("First part of it.")) + P(R("Second part.")))

    def both(text):
        return A.Item(start=text.index("part of"), end=text.index("Second") + 6, author="a",
                      colour="yellow", lines=["x"], label="both")

    _, _dest, _, result = _annotate(tmp_path, data, both)
    assert result.not_anchored == [] and result.comments_written == 1


def test_existing_comments_are_kept_and_new_ids_follow_them(tmp_path):
    data = docx(P(R("See Alder v. Birch, 512 F.3d 101.")), comments=3)
    _, dest, _, _ = _annotate(tmp_path, data, "512 F.3d 101")
    comments = _part(dest, "word/comments.xml")
    assert comments.count("COMMENTTEXT") == 3
    assert 'w:id="3"' in comments and "commentReference w:id=\"3\"" in _part(dest, "word/document.xml")


def test_a_document_with_another_prefix_gets_inserts_in_that_prefix(tmp_path):
    body = (f'<x:document xmlns:x="{W_NS}"><x:body><x:p><x:r><x:t xml:space="preserve">'
            f'See Alder v. Birch, 512 F.3d 101.</x:t></x:r></x:p></x:body></x:document>')
    data = docx("", doc_xml=body)
    _, dest, _, _ = _annotate(tmp_path, data, "512 F.3d 101")
    xml = _part(dest, "word/document.xml")
    assert "<x:commentReference x:id=" in xml and "<w:" not in xml


def test_overlapping_items_take_the_lower_ranks_colour(tmp_path):
    def sentence(text):
        return A.Item(start=0, end=text.index("others.") + 7, author="a", colour="green", lines=["x"], rank=5, label="s")

    def cite(text):
        return _item(text, "512 F.3d 101", "red", rank=0)

    _, dest, _, _ = _annotate(tmp_path, BRIEF, sentence, cite)
    assert ("512 F.3d 101", "red") in _highlighted(dest)
    assert ("The rule is settled. See Alder v. Birch, ", "green") in _highlighted(dest)


# --- finding 7: an item inside a sentence colours its own words (decisions 2026-12-06) ---------


def _sentence(colour, rank):
    def make(text):
        return A.Item(start=0, end=text.index("others.") + 7, author="a", colour=colour, lines=["x"],
                      rank=rank, label="sentence")
    return make


def test_a_verified_item_inside_a_grey_sentence_is_green_on_its_own_words(tmp_path):
    # Ranks as annotate gives them: UNVERIFIED 3, VERIFIED 5.
    _, dest, _, _ = _annotate(tmp_path, BRIEF, _sentence("lightGray", 3),
                              lambda t: _item(t, "512 F.3d 101", "green", rank=5))
    got = _highlighted(dest)
    assert ("512 F.3d 101", "green") in got, got
    assert ("The rule is settled. See Alder v. Birch, ", "lightGray") in got, got
    assert (" (9th Cir. 2008), and others.", "lightGray") in got, got


def test_a_flagged_item_inside_a_verified_sentence_is_red_on_its_own_words(tmp_path):
    _, dest, _, _ = _annotate(tmp_path, BRIEF, _sentence("green", 5),
                              lambda t: _item(t, "512 F.3d 101", "red", rank=0))
    got = _highlighted(dest)
    assert ("512 F.3d 101", "red") in got and ("The rule is settled. See Alder v. Birch, ", "green") in got, got


def test_where_items_partly_overlap_the_shorter_colours_the_shared_words(tmp_path):
    # The shorter item has the higher rank, so the old rule would have coloured the shared words red.
    def short(t):
        return _item(t, "Birch, 512 F.3d 101", "green", rank=5)

    def long(t):
        return _item(t, "512 F.3d 101 (9th Cir. 2008), and", "red", rank=0)

    _, dest, _, _ = _annotate(tmp_path, BRIEF, short, long)
    got = _highlighted(dest)
    # The writer splits runs at every item edge, so the green words come back as two runs.
    assert ("Birch, ", "green") in got and ("512 F.3d 101", "green") in got, got
    assert (" (9th Cir. 2008), and", "red") in got, got


def test_items_of_equal_span_take_the_lower_ranks_colour(tmp_path):
    _, dest, _, _ = _annotate(tmp_path, BRIEF, lambda t: _item(t, "512 F.3d 101", "green", rank=5, label="a"),
                              lambda t: _item(t, "512 F.3d 101", "lightGray", rank=3, label="b"))
    assert ("512 F.3d 101", "lightGray") in _highlighted(dest)


def test_a_text_other_than_the_one_read_is_refused(tmp_path):
    src, doc = _write(tmp_path, BRIEF)
    with pytest.raises(A.Refused, match="clean-up"):
        A.write_annotated(src, tmp_path / "out.docx", text_sha256=_sha(doc.text + "x"),
                          items=[_item(doc.text, "512 F.3d 101")], date=DATE)
    assert not (tmp_path / "out.docx").exists()
    A.write_annotated(src, tmp_path / "out.docx", text_sha256=_sha(doc.text),
                      items=[_item(doc.text, "512 F.3d 101")], date=DATE)
    assert (tmp_path / "out.docx").exists()


def test_an_existing_destination_is_never_overwritten(tmp_path):
    src, doc = _write(tmp_path, BRIEF)
    (tmp_path / "out.docx").write_bytes(b"keep")
    with pytest.raises(A.Refused, match="never overwritten"):
        A.write_annotated(src, tmp_path / "out.docx", text_sha256=_sha(doc.text),
                          items=[_item(doc.text, "512 F.3d 101")], date=DATE)
    assert (tmp_path / "out.docx").read_bytes() == b"keep"


def test_comment_text_cannot_inject_markup(tmp_path):
    def evil(text):
        return _item(text, "512 F.3d 101", lines=['</w:t></w:r><w:r><w:t>x & "y" \x01'])

    _, dest, _, _ = _annotate(tmp_path, BRIEF, evil)
    comments = _part(dest, "word/comments.xml")
    assert "&lt;/w:t&gt;" in comments and "\x01" not in comments


# ---------------------------------------------------------------- each check fires (guard proofs)
# Each test breaks the writer in one way and requires the named check to refuse the copy, and
# no file to be left behind. Check 1 compares the writer's splice with itself; checks 2 to 4
# are the independent ones, and they are proved here.


def _refused(tmp_path, monkeypatch, match, data=BRIEF, **patches):
    for name, fn in patches.items():
        monkeypatch.setattr(A, name, fn)
    src, doc = _write(tmp_path, data)
    dest = tmp_path / "out.docx"
    with pytest.raises(A.Refused, match=match):
        A.write_annotated(src, dest, text_sha256=_sha(doc.text), items=[_item(doc.text, "512 F.3d 101")], date=DATE)
    assert not dest.exists()
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_check_2_fires_when_an_untouched_part_changes(tmp_path, monkeypatch):
    real = zipfile.ZipFile.writestr

    def writestr(self, zinfo, data, *a, **k):
        name = getattr(zinfo, "filename", zinfo)
        if name == "_rels/.rels":
            data = data + b" "
        return real(self, zinfo, data, *a, **k)

    monkeypatch.setattr(zipfile.ZipFile, "writestr", writestr)
    _refused(tmp_path, monkeypatch, "check 2")


def test_check_5_fires_on_a_comments_part_that_does_not_parse(tmp_path, monkeypatch):
    real = A._comment
    _refused(tmp_path, monkeypatch, "check 5", _comment=lambda *a: real(*a)[:-5])


def test_check_3_fires_when_text_is_added(tmp_path, monkeypatch):
    def highlight(wq, colour):
        return b"<" + wq + b"highlight/></" + wq + b"rPr><" + wq + b"t>x</" + wq + b"t><" + wq + b"rPr>"

    _refused(tmp_path, monkeypatch, "check 3", _highlight=highlight)


def test_check_4_fires_when_an_anchor_is_one_character_off(tmp_path, monkeypatch):
    real = A._Placer.point

    def point(self, c, *, end):
        return real(self, c - 1 if end else c, end=end)

    monkeypatch.setattr(A._Placer, "point", point)
    _refused(tmp_path, monkeypatch, "check 4")


def test_check_7_fires_on_a_wrong_colour(tmp_path, monkeypatch):
    real = A._rpr_copy
    _refused(tmp_path, monkeypatch, "check 7", _rpr_copy=lambda part, run, colour: real(part, run, "green" if colour else "yellow"))


def _spliced_with_a_space(real):
    """A splice that also adds a space inside <w:body>: valid XML and the same text, so only
    check 1 (inserts only) can see it."""
    def splice(data, ins):
        out = real(data, ins)
        return out.replace(b"<w:body>", b"<w:body >", 1) if b"<w:body>" in data else out
    return splice


def test_check_1_fires_when_a_part_changes_other_than_by_inserts(tmp_path, monkeypatch):
    _refused(tmp_path, monkeypatch, "check 1", _splice=_spliced_with_a_space(A._splice))


def _spliced_with_a_trailing_space(real):
    """A splice that also adds a space in the part's last tag, after every insert. Each insert is
    still where it was put, so check 1's per-insert refusal passes; only its whole-part
    comparison can see the change."""
    def splice(data, ins):
        out = real(data, ins)
        if b"<w:body>" not in data:
            return out
        end = out.rindex(b"</w:document>")
        assert end > max((byte for byte, _, _ in ins), default=0), "the change must come after every insert"
        return out[:end] + b"</w:document >" + out[end + len(b"</w:document>"):]
    return splice


def test_check_1_whole_part_comparison_fires_when_every_insert_is_in_place(tmp_path, monkeypatch):
    _refused(tmp_path, monkeypatch, "check 1 failed: .* changed other than by inserts",
             _splice=_spliced_with_a_trailing_space(A._splice))
