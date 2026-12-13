"""Read the text of a Word .docx with the standard library, and say where each paragraph came from.

A .docx is a zip of XML parts. This module reads the main document part, the footnotes and the
endnotes, and nothing else. It needs no other program and no sandbox like poppler's: it never runs
code from the file, never writes a part to disk, and never follows a link out of the file.

What the text is: what Word shows with tracked changes accepted, with one exception below.
  - Inserted text (`w:ins`, `w:moveTo`) is read; deleted text (`w:del`, `w:delText`, `w:moveFrom`)
    is not.
  - EXCEPTION: a tracked deletion of a paragraph mark is NOT joined. Word joins the two paragraphs
    when the change is accepted; this reader keeps them apart, counts each one, and prints a label
    line. Citations are still found across the break; the map and the label say what happened.
  - A field's result is read; its code (`w:instrText`, for example a TOA or a page field) is not.
  - Body paragraphs come first, in order, table cells included. Then the footnotes, in the order
    the body first refers to them, then the endnotes the same way. A note the body never refers to
    is not shown by Word and is not read. Separator notes are not read.
  - The footnote number in the body is left out, so a reference mark never joins a citation's page
    number. The paragraph map says which note each passage came from.
  - Paragraphs are joined by a blank line ("\\n\\n"). Empty paragraphs add nothing.
  - A tab or a position tab reads as "\\t", a line or page break as "\\n", a non-breaking hyphen
    as "-", and a soft hyphen as nothing. A carriage return in the text reads as "\\n", so the text
    `check` reads back is the text the map was built on.

What is NOT read, and how the record says so:
  - Text marked hidden on the run itself (`w:vanish`): not read, and counted on a label line.
    Text hidden by a style, or made invisible by colour or size, is NOT detected and is read.
  - Text boxes and shapes (`w:txbxContent`): not read, counted on a label line.
  - Comments: not read, counted on a label line.
  - Tracked changes: read as accepted, with a label line giving the counts.
  - Symbol characters (`w:sym`, for example a section sign set in a symbol font): not read,
    counted on a label line.
  - OUT OF SCOPE, and no line says so: headers, footers, the glossary, and math (`m:oMath`).

Fails closed. Each of these raises `NotWord` (the file is some other zip: no intake for it) or
`Refused` (a Word file that cannot be read safely), and no text is returned:
  - the zip is malformed, encrypted, has a duplicate part name or more than MAX_MEMBERS parts;
  - a part this module reads is over MAX_PART_B when inflated. The reader inflates each part
    itself and counts the bytes as they come, so a part whose header understates its size is
    stopped at the bound; a part whose real size or CRC differs from its header is refused;
  - compressed data is damaged, or uses a method other than stored or deflated;
  - the XML nests more than MAX_DEPTH elements deep (the walk is recursive);
  - a part holds a DOCTYPE or an ENTITY declaration (no Word part has one; it is how entity
    expansion attacks start), or is not UTF-8 (a NUL byte);
  - a part is not well-formed XML;
  - the main part is a macro-enabled document, a template, or Strict Open XML;
  - the file holds no text that was read.
Any other error while reading becomes a refusal too, never a traceback.

Noted, not built: the member-count bound is applied after zipfile has read the whole central
directory (a file near intake's input bound could list millions of entries); a part up to
MAX_PART_B is parsed whole by ElementTree, whose memory for that size is not measured; and one
walker collects note references, so a note referred to only from another note is read.
"""

from __future__ import annotations

import posixpath
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path

#: The reader's version, recorded in intake.json. Change it whenever the text it gives changes.
VERSION = "1"
#: Inflated size bound for each part read (main document, notes, relationships, content types).
MAX_PART_B = 67_108_864  # 64 MiB
#: Zip member count bound. A long brief has a few dozen parts.
MAX_MEMBERS = 10_000
#: Element nesting bound for the recursive walk. Word nests tables a few levels; Python's
#: recursion limit is about 1,000 frames.
MAX_DEPTH = 256
#: Inflate step: the most output one zlib call may add before the bound is tested again.
_STEP = 1_048_576
#: A zip local file header: signature, version, flags, method, time, date, CRC, sizes, name and
#: extra lengths.
_LOCAL = struct.Struct("<4s5H3L2H")

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
STRICT_W = "http://purl.oclc.org/ooxml/wordprocessingml/main"
PKG_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
REL_STRICT_DOC = "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument"
REL_FOOTNOTES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes"
REL_ENDNOTES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/endnotes"
REL_COMMENTS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments"

MAIN_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
MAIN_REFUSED = {
    "application/vnd.ms-word.document.macroEnabled.main+xml": "a macro-enabled Word file (.docm)",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml": "a Word template (.dotx)",
    "application/vnd.ms-word.template.macroEnabledTemplate.main+xml": "a macro-enabled Word template (.dotm)",
}


def _w(tag: str) -> str:
    return f"{{{W}}}{tag}"


class NotWord(Exception):
    """A zip that is not a Word .docx. Intake holds it: there is no intake for that type."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Refused(Exception):
    """A Word file that cannot be read safely or holds no readable text."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Counts:
    """What the reader left out or read as accepted. Counts only: never the words."""

    insertions: int = 0
    deletions: int = 0
    hidden_chars: int = 0
    text_boxes: int = 0
    comments: int = 0
    paragraph_marks_deleted: int = 0
    symbols: int = 0
    footnotes_unreferenced: int = 0
    endnotes_unreferenced: int = 0


@dataclass
class DocxText:
    text: str
    #: One entry per passage: start and end offsets in `text`, the part ("body", "footnote",
    #: "endnote"), the paragraph number (1-based; in the body it counts every paragraph, empty
    #: ones and table cells included, in document order; in a note, the paragraphs of that note),
    #: and for a note its number: its order of first reference (1-based). That is the number Word
    #: shows only under default numbering (no restart per section, no custom marks).
    map: list[dict] = field(default_factory=list)
    counts: Counts = field(default_factory=Counts)
    paragraphs: int = 0
    footnotes: int = 0
    endnotes: int = 0
    #: The w:p element each map entry was read from, in map order. For Word write-back; never
    #: written to intake.json.
    sources: list = field(default_factory=list, repr=False, compare=False)


# ---------------------------------------------------------------- the package


class _Pkg:
    """The zip's directory (from zipfile) and a binary handle the parts are inflated from."""

    def __init__(self, zf: zipfile.ZipFile, fh, names: set[str]):
        self.zf, self.fh, self.names = zf, fh, names


def _read(pkg: _Pkg, name: str) -> bytes:
    """One part, inflated here with its output counted. zipfile is not asked for the data: it
    trusts the header's size, and a header that understates it would not be stopped."""
    info = pkg.zf.getinfo(name)
    if info.flag_bits & 0x1:
        raise Refused("the Word file is encrypted")
    if info.file_size > MAX_PART_B:
        raise Refused(f"part {name} is {info.file_size} bytes inflated, over the {MAX_PART_B} byte bound")
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise Refused(f"part {name} is compressed with method {info.compress_type}, which this reader does not read")
    fh = pkg.fh
    fh.seek(info.header_offset)
    head = fh.read(_LOCAL.size)
    if len(head) != _LOCAL.size or head[:4] != b"PK\x03\x04":
        raise Refused(f"the zip is malformed (no local header for part {name})")
    name_len, extra_len = _LOCAL.unpack(head)[-2:]
    fh.seek(info.header_offset + _LOCAL.size + name_len + extra_len)
    out = bytearray()

    def emit(piece: bytes) -> None:
        out.extend(piece)
        if len(out) > MAX_PART_B:
            raise Refused(f"part {name} inflates past the {MAX_PART_B} byte bound")

    inflate = zlib.decompressobj(-15) if info.compress_type == zipfile.ZIP_DEFLATED else None
    left = info.compress_size
    try:
        while left > 0:
            chunk = fh.read(min(65_536, left))
            if not chunk:
                raise Refused(f"the zip is malformed (part {name} is cut short)")
            left -= len(chunk)
            if inflate is None:
                emit(chunk)
                continue
            while True:
                piece = inflate.decompress(chunk, _STEP)
                emit(piece)
                chunk = inflate.unconsumed_tail
                if not chunk and len(piece) < _STEP:
                    break
        if inflate is not None:
            while True:  # output zlib still holds after the last input
                piece = inflate.decompress(b"", _STEP)
                emit(piece)
                if len(piece) < _STEP:
                    break
            if not inflate.eof:
                raise Refused(f"the zip is malformed (part {name}'s compressed data ends early)")
    except zlib.error:
        raise Refused(f"the zip is malformed (part {name}'s compressed data is damaged)") from None
    if len(out) != info.file_size:
        raise Refused(f"part {name} inflates to {len(out)} bytes; its header says {info.file_size}")
    if zlib.crc32(out) != info.CRC:
        raise Refused(f"part {name} fails its CRC check")
    return bytes(out)


def _xml(data: bytes, name: str) -> ET.Element:
    # UTF-8 only: a UTF-16 part would hide a DOCTYPE from the byte test below, and UTF-8 XML
    # never holds a NUL byte, while UTF-16 text always does.
    if b"\x00" in data:
        raise Refused(f"part {name} is not UTF-8 XML; this reader reads UTF-8 parts only")
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise Refused(f"part {name} holds a DOCTYPE or ENTITY declaration; no Word part has one")
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise Refused(f"part {name} is not well-formed XML ({e})") from None


def _rels(pkg: _Pkg, part: str) -> dict[str, str]:
    """Relationship type -> target part name, for one source part. External targets are dropped."""
    d, base = posixpath.split(part)
    rels_name = posixpath.join(d, "_rels", base + ".rels")
    if rels_name not in pkg.names:
        return {}
    out: dict[str, str] = {}
    for rel in _xml(_read(pkg, rels_name), rels_name).iter(f"{{{PKG_RELS}}}Relationship"):
        if rel.get("TargetMode") == "External":
            continue
        target = rel.get("Target") or ""
        full = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(d, target))
        if full.startswith("..") or full.startswith("/"):
            continue
        out.setdefault(rel.get("Type") or "", full)
    return out


def _content_type(pkg: _Pkg, part: str) -> str | None:
    if "[Content_Types].xml" not in pkg.names:
        raise NotWord("the zip has no [Content_Types].xml, so it is not an Office file")
    root = _xml(_read(pkg, "[Content_Types].xml"), "[Content_Types].xml")
    for o in root.iter(f"{{{CT}}}Override"):
        if (o.get("PartName") or "").lstrip("/") == part:
            return o.get("ContentType")
    ext = part.rsplit(".", 1)[-1].lower()
    for d in root.iter(f"{{{CT}}}Default"):
        if (d.get("Extension") or "").lower() == ext:
            return d.get("ContentType")
    return None


# ---------------------------------------------------------------- the text


class _Walk:
    """Walks one part's XML and returns its paragraphs' text, counting what it leaves out."""

    def __init__(self, counts: Counts):
        self.counts = counts
        self.note_refs: dict[str, list[str]] = {"footnote": [], "endnote": []}
        #: Every w:p read, in the order `paragraphs` returns their text.
        self.paragraph_elements: list[ET.Element] = []

    # Hooks for a subclass that needs to know where each piece of text came from (Word
    # write-back, `beacon.docx_annotate`). Here they do nothing, so the text is the same.
    def _para_start(self, p: ET.Element) -> None:
        pass

    def _emit(self, out: list[str], child: ET.Element, piece: str) -> None:
        out.append(piece)

    def _mark(self, el: ET.Element) -> None:
        pass

    def paragraphs(self, el: ET.Element) -> list[str]:
        """Text of every paragraph under el, in order (one string per w:p, empty ones included)."""
        out: list[str] = []
        self._blocks(el, out, 0)
        return out

    def _blocks(self, el: ET.Element, out: list[str], depth: int) -> None:
        depth = _deeper(depth)
        for child in el:
            tag = child.tag
            if tag == _w("p"):
                parts: list[str] = []
                self.paragraph_elements.append(child)
                self._para_start(child)
                self._inline(child, parts, hidden=False, depth=depth)
                out.append("".join(parts))
                mark = child.find(f"{_w('pPr')}/{_w('rPr')}")
                if mark is not None and (mark.find(_w("del")) is not None or mark.find(_w("moveFrom")) is not None):
                    self.counts.paragraph_marks_deleted += 1
            elif tag in (_w("sectPr"), _w("sdtPr"), _w("tblPr"), _w("trPr"), _w("tcPr"), _w("tblGrid")):
                continue
            elif tag in (_w("del"), _w("moveFrom")):
                self.counts.deletions += 1
            elif tag == f"{{{MC}}}AlternateContent":
                self._alternate(child, out, block=True, depth=depth)
            else:
                self._blocks(child, out, depth)

    def _alternate(self, el: ET.Element, out: list, *, block: bool, depth: int, hidden: bool = False) -> None:
        """Markup compatibility: read the first Choice only, never the Fallback (it repeats it)."""
        choice = el.find(f"{{{MC}}}Choice")
        if choice is None:
            choice = el.find(f"{{{MC}}}Fallback")
        if choice is None:
            return
        if block:
            self._blocks(choice, out, depth)
        else:
            self._inline(choice, out, hidden=hidden, depth=depth)

    def _inline(self, el: ET.Element, out: list[str], *, hidden: bool, depth: int) -> None:
        depth = _deeper(depth)
        for child in el:
            tag = child.tag
            if tag == _w("r"):
                self._run(child, out, hidden, depth)
            elif tag in (_w("pPr"), _w("rPr")):
                continue
            elif tag in (_w("del"), _w("moveFrom")):
                self.counts.deletions += 1
            elif tag in (_w("ins"), _w("moveTo")):
                self.counts.insertions += 1
                self._inline(child, out, hidden=hidden, depth=depth)
            elif tag == _w("commentReference"):
                continue
            elif tag in (_w("commentRangeStart"), _w("commentRangeEnd")):
                self._mark(child)
            elif tag == f"{{{MC}}}AlternateContent":
                self._alternate(child, out, block=False, hidden=hidden, depth=depth)
            elif tag == _w("txbxContent"):
                self.counts.text_boxes += 1
            elif tag == _w("p"):
                # A paragraph nested in inline content (a text box's body, reached without
                # w:txbxContent) is not read.
                continue
            else:
                self._inline(child, out, hidden=hidden, depth=depth)

    def _run(self, run: ET.Element, out: list[str], hidden: bool, depth: int) -> None:
        rpr = run.find(_w("rPr"))
        if rpr is not None:
            v = rpr.find(_w("vanish"))
            if v is not None and v.get(_w("val"), "true") not in ("0", "false", "off"):
                hidden = True
        for child in run:
            tag = child.tag
            piece = None
            if tag == _w("t"):
                # A carriage return becomes a line feed here, so `check`, which reads the text back
                # with newline translation, sees the same offsets the map gives.
                piece = (child.text or "").replace("\r\n", "\n").replace("\r", "\n")
            elif tag in (_w("tab"), _w("ptab")):
                piece = "\t"
            elif tag in (_w("br"), _w("cr")):
                piece = "\n"
            elif tag == _w("noBreakHyphen"):
                piece = "-"
            elif tag == _w("softHyphen"):
                piece = ""
            elif tag == _w("delText"):
                self.counts.deletions += 1
            elif tag == _w("sym"):
                if not hidden:
                    self.counts.symbols += 1
            elif tag in (_w("footnoteReference"), _w("endnoteReference")):
                if not hidden:
                    kind = "footnote" if tag == _w("footnoteReference") else "endnote"
                    self.note_refs[kind].append(child.get(_w("id")) or "")
            elif tag in (_w("drawing"), _w("pict"), _w("object")) or tag == f"{{{MC}}}AlternateContent":
                self.counts.text_boxes += sum(1 for _ in _boxes(child, depth))
            if piece is None:
                continue
            if hidden:
                self.counts.hidden_chars += len(piece)
            else:
                self._emit(out, child, piece)


def _deeper(depth: int) -> int:
    if depth >= MAX_DEPTH:
        raise Refused(f"the Word file nests its XML more than {MAX_DEPTH} elements deep")
    return depth + 1


def _boxes(el: ET.Element, depth: int):
    """Text boxes under a drawing, counting an mc:AlternateContent pair once (its Choice)."""
    depth = _deeper(depth)
    if el.tag == f"{{{MC}}}AlternateContent":
        choice = el.find(f"{{{MC}}}Choice")
        if choice is None:
            choice = el.find(f"{{{MC}}}Fallback")
        if choice is not None:
            yield from _boxes(choice, depth)
        return
    if el.tag == _w("txbxContent"):
        yield el
        return
    for child in el:
        yield from _boxes(child, depth)


def _notes(pkg: _Pkg, rels, rel_type, kind, walk: _Walk, parse=None, sources=None) -> tuple[dict[str, list[str]], int]:
    """id -> paragraphs for the real notes of one kind, and how many real notes there are."""
    parse = parse or _xml
    sources = {} if sources is None else sources
    part = rels.get(rel_type)
    if not part or part not in pkg.names:
        return {}, 0
    root = parse(_read(pkg, part), part)
    out: dict[str, list[str]] = {}
    for note in root.findall(_w(kind)):
        if note.get(_w("type")) in ("separator", "continuationSeparator", "continuationNotice"):
            continue
        first = len(walk.paragraph_elements)
        out[note.get(_w("id")) or ""] = walk.paragraphs(note)
        sources[note.get(_w("id")) or ""] = walk.paragraph_elements[first:]
    return out, len(out)


def read_docx(path: Path) -> DocxText:
    """The text of a .docx and its paragraph map. Raises NotWord or Refused, never anything else;
    never returns empty text."""
    try:
        with open(path, "rb") as fh:
            try:
                zf = zipfile.ZipFile(fh)
            except (zipfile.BadZipFile, OSError) as e:
                raise Refused(f"the zip is malformed ({type(e).__name__})") from None
            with zf:
                infos = zf.infolist()
                if len(infos) > MAX_MEMBERS:
                    raise Refused(f"the zip has {len(infos)} parts, over the {MAX_MEMBERS} bound")
                names_list = [i.filename for i in infos]
                names = set(names_list)
                if len(names) != len(names_list):
                    raise Refused("the zip has two parts with one name")
                return _read_package(_Pkg(zf, fh, names))
    except (NotWord, Refused):
        raise
    except RecursionError:
        raise Refused("the Word file nests its XML too deep to read") from None
    except Exception as e:  # fail closed: any other error is a refusal, never a traceback
        raise Refused(f"the Word file could not be read ({type(e).__name__})") from None


def _read_package(pkg: _Pkg, walk_cls: type[_Walk] | None = None, parse=None) -> DocxText:
    """The text and map of an opened package. `walk_cls` and `parse` are for Word write-back,
    which needs each piece's element and byte position; the text is the same either way."""
    parse = parse or _xml
    names = pkg.names
    if "_rels/.rels" not in names:
        raise NotWord("the zip has no package relationships, so it is not an Office file")
    pkg_rels = _rels(pkg, "")
    if REL_STRICT_DOC in pkg_rels:
        raise Refused("the Word file is saved as Strict Open XML, which this reader does not read")
    main = pkg_rels.get(REL_DOC)
    if not main or main not in names:
        raise NotWord("the zip names no main document part, so it is not a Word file")
    ctype = _content_type(pkg, main)
    if ctype in MAIN_REFUSED:
        raise Refused(f"the file is {MAIN_REFUSED[ctype]}; save it as a Word document (.docx)")
    if ctype != MAIN_DOCX:
        raise NotWord(f"the main part's type is {ctype or 'not stated'}, not a Word document")
    root = parse(_read(pkg, main), main)
    if root.tag.startswith(f"{{{STRICT_W}}}"):
        raise Refused("the Word file is saved as Strict Open XML, which this reader does not read")
    if root.tag != _w("document"):
        raise NotWord("the main part is not a Word document")
    body = root.find(_w("body"))
    counts = Counts()
    walk = (walk_cls or _Walk)(counts)
    body_paras = walk.paragraphs(body) if body is not None else []
    body_sources = list(walk.paragraph_elements)

    rels = _rels(pkg, main)
    note_sources: dict[str, dict[str, list]] = {"footnote": {}, "endnote": {}}
    foot, n_foot = _notes(pkg, rels, REL_FOOTNOTES, "footnote", walk, parse, note_sources["footnote"])
    end, n_end = _notes(pkg, rels, REL_ENDNOTES, "endnote", walk, parse, note_sources["endnote"])
    comments = rels.get(REL_COMMENTS)
    if comments and comments in names:
        counts.comments = len(_xml(_read(pkg, comments), comments).findall(_w("comment")))

    chunks: list[str] = []
    entries: list[dict] = []
    sources: list = []
    pos = 0

    def add(text: str, entry: dict, source) -> None:
        nonlocal pos
        if not text.strip():
            return
        if chunks:
            chunks.append("\n\n")
            pos += 2
        chunks.append(text)
        entries.append({"start": pos, "end": pos + len(text), **entry})
        sources.append(source)
        pos += len(text)

    for i, t in enumerate(body_paras, 1):
        add(t, {"part": "body", "paragraph": i}, body_sources[i - 1])
    shown = {}
    for kind, notes in (("footnote", foot), ("endnote", end)):
        order: list[str] = []
        for ref in walk.note_refs[kind]:
            if ref in notes and ref not in order:
                order.append(ref)
        shown[kind] = len(order)
        for number, ref in enumerate(order, 1):
            for i, t in enumerate(notes[ref], 1):
                add(t, {"part": kind, "note": number, "paragraph": i}, note_sources[kind][ref][i - 1])
    counts.footnotes_unreferenced = n_foot - shown["footnote"]
    counts.endnotes_unreferenced = n_end - shown["endnote"]

    text = "".join(chunks)
    if not text.strip():
        raise Refused("the Word file holds no text that was read")
    return DocxText(text=text, map=entries, counts=counts, paragraphs=len(body_paras),
                    footnotes=shown["footnote"], endnotes=shown["endnote"], sources=sources)


def _n(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def label_lines(c: Counts) -> list[str]:
    """The fixed lines printed beside the status and in every record. Nothing prints when nothing fired."""
    lines = []
    if c.insertions or c.deletions:
        lines.append(f"This Word file has tracked changes. The text checked reads them as accepted "
                     f"({_n(c.insertions, 'insertion', 'insertions')} read, "
                     f"{_n(c.deletions, 'deletion', 'deletions')} left out).")
    if c.paragraph_marks_deleted:
        lines.append(f"This Word file has {_n(c.paragraph_marks_deleted, 'tracked deletion', 'tracked deletions')} "
                     f"of a paragraph break. Word joins those paragraphs when the change is accepted; "
                     f"the text checked keeps them apart.")
    if c.hidden_chars:
        lines.append(f"This Word file holds hidden text ({_n(c.hidden_chars, 'character', 'characters')}). "
                     f"It was not checked.")
    if c.text_boxes:
        lines.append(f"This Word file has {_n(c.text_boxes, 'text box', 'text boxes')}. Their text was not checked.")
    if c.comments:
        lines.append(f"This Word file has {_n(c.comments, 'comment', 'comments')}. They were not checked.")
    if c.symbols:
        lines.append(f"This Word file has {_n(c.symbols, 'symbol character', 'symbol characters')} "
                     f"(such as a section sign set in a symbol font). They were not read.")
    return lines
