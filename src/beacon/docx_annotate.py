"""Write a copy of a Word .docx with a comment, and a status colour, on each identified item.

The original file is never opened for writing. The copy is built by INSERTING bytes into the
original parts and never re-serializing one: ElementTree, which intake reads with, renames
namespace prefixes when it writes and drops declarations that only `mc:Ignorable` names, and
Word refuses such a part. So every byte of every original part stays, in order.

What is inserted, and only this:
  - a run holding `w:commentReference` just after an item's last character: a point anchor,
    with no comment range around the item. Word for Mac draws a comment range's shading over
    the highlight, so a range would hide the item's color (decisions 2026-12-06, point anchors);
  - a run split where an item's edge falls inside a run: the run is closed and reopened with a
    byte copy of its start tag and its `w:rPr`. A split inside `w:t` also gives the original
    `w:t` an `xml:space="preserve"`, so Word keeps a space at the edge;
  - a `w:highlight` in the run properties of each run inside a coloured item. A run that
    already has a highlight or a shading of its own is never coloured; its item keeps its
    comment;
  - the comments part, and its relationship and content type when the file has none. A main
    document with no relationships part gets one, holding only that relationship, and the
    package gets the `rels` Default content type if it has none. A relationships part that is
    present but does not parse is still refused.

Where each character came from is found by the intake reader's own walk (`docx_text._Walk`,
through its hooks), over a tree parsed with expat, which gives each tag's byte offset. So the
text this module places items in is, by construction, the text `check` read.

Fails closed. The copy is written to a temporary name beside the destination and kept only
when every one of these holds; otherwise it is deleted and `Refused` names the first failure:
  1. inserts only: each touched part, with the inserted byte strings taken out, is the original;
  2. every other part's bytes are the original's, and no part is added or dropped except the
     comments part and, when the file had none, the main document's relationships part;
  3. the copy reads to the same text and paragraph map as the original;
  4. every comment's anchor sits just after its item's last character;
  5. every part written parses, with intake's DOCTYPE and entity refusals;
  7. every character's highlight is its item's colour, or what the original had.
(Check 6, the comment words, and check 8, the counts, are the caller's: `beacon.annotate`.)

An item that cannot be placed is not guessed at. It is returned in `not_anchored` with the
reason, and the caller lists it on the summary comment:
  - it crosses from the body into a note, or from one note into another;
  - an edge falls in text whose characters cannot be matched to bytes (a CDATA section, a
    carriage return written as a character reference), or in a `w:t` marked
    `xml:space="default"`;
  - an edge falls between paragraphs.
"""

from __future__ import annotations

import bisect
import hashlib
import os
import posixpath
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from beacon import docx_text as D

#: The write-back's version, recorded in intake.json. Change it whenever the file it writes changes.
VERSION = "1"

W = D.W
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
COMMENTS_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"
RELS_TYPE = "application/vnd.openxmlformats-package.relationships+xml"
RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

#: Word's highlight names. A status maps to one of these; nothing else is written.
HIGHLIGHTS = frozenset({"red", "yellow", "lightGray", "green"})

#: Run properties that come AFTER `w:highlight` in the schema's order. Word refuses a `w:rPr`
#: whose children are out of order, so the highlight goes before the first of these.
_AFTER_HIGHLIGHT = frozenset({
    "u", "effect", "bdr", "shd", "fitText", "vertAlign", "rtl", "cs", "em", "lang",
    "eastAsianLayout", "specVanish", "oMath", "rPrChange",
})

#: The parts the walk reads text from.
_TEXT_PARTS = ("body", "footnote", "endnote")


class Refused(Exception):
    """The copy could not be written safely. Nothing was kept."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Item:
    """One thing to comment on: its characters in the read text, and what the comment says."""

    start: int
    end: int
    author: str
    #: One of HIGHLIGHTS, or None for no colour.
    colour: str | None
    #: The comment's paragraphs, in order; or a function given (not_anchored, uncoloured) that
    #: returns them, for a comment that reports on the others (the summary).
    lines: list[str] | Callable[[list[tuple[str, str]], list[str]], list[str]]
    #: Priority among overlapping coloured items OF EQUAL SPAN: lower wins the colour. Where
    #: spans differ, the shorter item (the innermost) colours its own characters.
    rank: int = 0
    #: How the caller names this item when it cannot be placed.
    label: str = ""
    #: The copy is refused when this item cannot be placed.
    required: bool = False


@dataclass
class Result:
    path: Path
    sha256: str
    comments_written: int
    #: (label, reason) for each item not placed.
    not_anchored: list[tuple[str, str]] = field(default_factory=list)
    #: Labels of placed items one of whose runs could not be coloured (the author's own highlight
    #: or shading, or an empty run-properties element).
    uncoloured: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- parsing with byte offsets


@dataclass
class _Offsets:
    open_start: int
    open_end: int
    close_start: int
    close_end: int
    empty: bool


@dataclass
class _Part:
    name: str
    data: bytes
    offs: dict
    #: The prefix bound to the WordprocessingML namespace on the root, with its colon, or b"".
    wq: bytes | None
    root: ET.Element | None = None


def _tag_end(data: bytes, start: int) -> int:
    """The index just past the '>' that closes the tag opening at `start`, quotes respected."""
    quote = 0
    i = start + 1
    n = len(data)
    while i < n:
        b = data[i]
        if quote:
            if b == quote:
                quote = 0
        elif b in (0x22, 0x27):
            quote = b
        elif b == 0x3E:
            return i + 1
        i += 1
    raise Refused("a part ends inside a tag")


def _qname(data: bytes, start: int) -> bytes:
    """The qualified name of the tag opening at `start` (after '<' or '</')."""
    i = start + 1
    if data[i:i + 1] == b"/":
        i += 1
    j = i
    while j < len(data) and data[j] not in b" \t\r\n/>":
        j += 1
    return data[i:j]


def _parse(data: bytes, name: str, parts: dict[str, _Part]) -> ET.Element:
    """Parse one part as intake does, and record each element's byte offsets."""
    D._xml(data, name)  # the same refusals as intake: DOCTYPE, ENTITY, NUL, not well-formed
    tb = ET.TreeBuilder()
    offs: dict = {}
    pending: list = []
    root_decls: dict[str, str] = {}
    p = expat.ParserCreate(namespace_separator="}")
    p.buffer_text = True

    def qn(tag: str) -> str:
        return "{" + tag if "}" in tag else tag

    def start(tag, attrs):
        el = tb.start(qn(tag), {qn(k): v for k, v in attrs.items()})
        at = p.CurrentByteIndex
        oe = _tag_end(data, at)
        empty = data[oe - 2:oe] == b"/>"
        offs[el] = _Offsets(at, oe, oe if empty else -1, oe if empty else -1, empty)
        pending.append(el)

    def end(tag):
        el = tb.end(qn(tag))
        pending.pop()
        o = offs[el]
        if not o.empty:
            o.close_start = p.CurrentByteIndex
            o.close_end = _tag_end(data, o.close_start)

    def ns(prefix, uri):
        if not pending:  # declared on the document element
            root_decls[prefix or ""] = uri

    p.StartElementHandler = start
    p.EndElementHandler = end
    p.CharacterDataHandler = tb.data
    p.StartNamespaceDeclHandler = ns
    try:
        p.Parse(data, True)
    except expat.ExpatError as e:
        raise Refused(f"part {name} is not well-formed XML ({e})") from None
    root = tb.close()
    wq = None
    for prefix, uri in root_decls.items():
        if uri == W:
            wq = (prefix + ":").encode() if prefix else b""
            break
    parts[name] = _Part(name, data, offs, wq, root)
    return root


# ---------------------------------------------------------------- where each character came from


class _TraceWalk(D._Walk):
    """Intake's walk, recording for each paragraph the element and run of every piece of text,
    and where each comment range marker sits among them."""

    def __init__(self, counts):
        super().__init__(counts)
        self.trace: dict = {}
        self._cur: list | None = None
        self._run_el = None

    def _para_start(self, p):
        self._cur = self.trace.setdefault(p, [])

    def _run(self, run, out, hidden, depth):
        prev, self._run_el = self._run_el, run
        if self._cur is not None:
            for ref in run.iter(f"{{{W}}}commentReference"):
                self._cur.append(("mark", ref, "", None))
        try:
            super()._run(run, out, hidden, depth)
        finally:
            self._run_el = prev

    def _emit(self, out, child, piece):
        super()._emit(out, child, piece)
        if self._cur is not None:
            self._cur.append(("text", child, piece, self._run_el))

    def _mark(self, el):
        if self._cur is not None:
            self._cur.append(("mark", el, "", None))


@dataclass
class _Read:
    doc: D.DocxText
    walk: _TraceWalk
    parts: dict[str, _Part]
    #: For each map entry, the part name it was read from.
    entry_part: list[str]
    infos: list[zipfile.ZipInfo]
    raw: dict[str, bytes]


def _read(path: Path) -> _Read:
    parts: dict[str, _Part] = {}
    walks: list[_TraceWalk] = []

    class Walk(_TraceWalk):
        def __init__(self, counts):
            super().__init__(counts)
            walks.append(self)

    try:
        with open(path, "rb") as fh:
            try:
                zf = zipfile.ZipFile(fh)
            except (zipfile.BadZipFile, OSError) as e:
                raise Refused(f"the zip is malformed ({type(e).__name__})") from None
            with zf:
                infos = zf.infolist()
                if len(infos) > D.MAX_MEMBERS:
                    raise Refused(f"the zip has {len(infos)} parts, over the {D.MAX_MEMBERS} bound")
                names = {i.filename for i in infos}
                if len(names) != len(infos):
                    raise Refused("the zip has two parts with one name")
                pkg = D._Pkg(zf, fh, names)
                doc = D._read_package(pkg, walk_cls=Walk, parse=lambda d, n: _parse(d, n, parts))
                raw = {i.filename: D._read(pkg, i.filename) for i in infos if not i.is_dir()}
    except (Refused, D.Refused, D.NotWord) as e:
        raise Refused(e.reason) from None
    except RecursionError:
        raise Refused("the Word file nests its XML too deep to read") from None
    walk = walks[0]
    owner = {}
    for part in parts.values():
        for el in part.offs:
            if el.tag == f"{{{W}}}p":
                owner[el] = part.name
    entry_part = [owner[p] for p in doc.sources]
    return _Read(doc, walk, parts, entry_part, [i for i in infos if not i.is_dir()], raw)


# ---------------------------------------------------------------- characters to bytes


def _char_bytes(part: _Part, t: ET.Element) -> list[int] | None:
    """The byte offset of each character of a w:t's text, then the offset of its end; None when
    the bytes cannot be matched to the characters one for one."""
    o = part.offs[t]
    if o.empty:
        return [o.open_end]
    raw = part.data[o.open_end:o.close_start]
    out: list[int] = []
    text: list[str] = []
    i, n = 0, len(raw)
    while i < n:
        b = raw[i]
        if b == 0x26:  # &
            j = raw.find(b";", i)
            if j < 0:
                return None
            ref = raw[i + 1:j].decode("ascii", "replace")
            if ref.startswith("#x") or ref.startswith("#X"):
                ch = chr(int(ref[2:], 16))
            elif ref.startswith("#"):
                ch = chr(int(ref[1:]))
            else:
                ch = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}.get(ref)
                if ch is None:
                    return None
            out.append(i)
            text.append(ch)
            i = j + 1
        elif b == 0x0D:  # a raw CR, normalized by the parser
            out.append(i)
            text.append("\n")
            i += 2 if raw[i + 1:i + 2] == b"\n" else 1
        elif b == 0x3C:  # markup inside text: CDATA or a comment
            return None
        else:
            width = 1 if b < 0x80 else 2 if b < 0xE0 else 3 if b < 0xF0 else 4
            out.append(i)
            text.append(raw[i:i + width].decode("utf-8"))
            i += width
    s = "".join(text)
    if s != (t.text or "") or "\r" in s:
        return None
    return [o.open_end + x for x in out] + [o.close_start]


@dataclass
class _Point:
    """Where a marker goes: outside any run at `byte`, or by splitting `run` at `byte` (inside
    `t`'s text when `t` is set)."""

    part: str
    byte: int
    run: ET.Element | None = None
    t: ET.Element | None = None
    #: The global text offset of the first character after the point.
    char: int = 0


class _NotPlaced(Exception):
    pass


class _Placer:
    def __init__(self, r: _Read):
        self.r = r
        self.starts = [e["start"] for e in r.doc.map]
        self.cache: dict = {}
        # global char offset -> (part, run, child, k)
        self.events: list[list] = []
        for j, p in enumerate(r.doc.sources):
            pieces = [ev for ev in r.walk.trace.get(p, []) if ev[0] == "text"]
            if "".join(ev[2] for ev in pieces) != r.doc.text[r.doc.map[j]["start"]:r.doc.map[j]["end"]]:
                raise Refused("the reader's trace does not match its text")
            self.events.append(pieces)
        self.parent: dict = {}
        for part in r.parts.values():
            if part.root is not None:
                for el in part.root.iter():
                    for c in el:
                        self.parent[c] = el

    def entry(self, c: int, *, end: bool) -> int:
        """The map entry holding character c (for an end, character c - 1)."""
        x = c - 1 if end else c
        j = bisect.bisect_right(self.starts, x) - 1
        if j < 0 or not (self.r.doc.map[j]["start"] <= x < self.r.doc.map[j]["end"]):
            raise _NotPlaced("an edge falls between paragraphs")
        return j

    def same_container(self, a: int, b: int) -> bool:
        ea, eb = self.r.doc.map[a], self.r.doc.map[b]
        return ea["part"] == eb["part"] and ea.get("note") == eb.get("note")

    def _locate(self, j: int, k: int):
        """The text event holding paragraph character k of entry j, and k within it."""
        at = 0
        for ev in self.events[j]:
            n = len(ev[2])
            if n and at <= k < at + n:
                return ev, k - at
            at += n
        raise _NotPlaced("an edge could not be found in its paragraph")

    def _bytes(self, part: _Part, t: ET.Element) -> list[int]:
        if t not in self.cache:
            self.cache[t] = _char_bytes(part, t)
        if self.cache[t] is None:
            raise _NotPlaced("an edge falls in text whose characters cannot be matched to bytes")
        return self.cache[t]

    def _inside_t(self, part: _Part, run, t, k: int, char: int) -> _Point:
        if t.get(XML_SPACE) not in (None, "preserve"):
            raise _NotPlaced("an edge falls in text marked xml:space=\"default\"")
        return _Point(part.name, self._bytes(part, t)[k], run, t, char)

    def point(self, c: int, *, end: bool) -> _Point:
        j = self.entry(c, end=end)
        part = self.r.parts[self.r.entry_part[j]]
        if part.wq is None:
            raise _NotPlaced("the part declares no WordprocessingML prefix on its root")
        base = self.r.doc.map[j]["start"]
        if not end:
            (_, child, piece, run), k = self._locate(j, c - base)
            if k > 0:
                return self._inside_t(part, run, child, k, c)
            kids = list(run)
            before = kids[:kids.index(child)]
            if all(x.tag == f"{{{W}}}rPr" for x in before):
                return _Point(part.name, part.offs[run].open_start, char=c)
            return _Point(part.name, part.offs[child].open_start, run, None, c)
        (_, child, piece, run), k = self._locate(j, c - 1 - base)
        if k < len(piece) - 1:
            return self._inside_t(part, run, child, k + 1, c)
        kids = list(run)
        if kids[-1] is child:
            return _Point(part.name, part.offs[run].close_end, char=c)
        return _Point(part.name, part.offs[child].close_end, run, None, c)


# ---------------------------------------------------------------- building the inserts


def _esc(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def _xml_text(s: str) -> str:
    """Text Word can hold: XML 1.0 characters only. Others become a space."""
    return "".join(
        ch if ch in "\t\n" or 0x20 <= ord(ch) <= 0xD7FF or 0xE000 <= ord(ch) <= 0xFFFD
        or 0x10000 <= ord(ch) <= 0x10FFFF else " "
        for ch in s
    )


def _rpr_of(run: ET.Element) -> ET.Element | None:
    first = next(iter(run), None)
    return first if first is not None and first.tag == f"{{{W}}}rPr" else None


def _keeps_own_colour(part: _Part, run: ET.Element) -> bool:
    """A run this writer never colours: it has a highlight or a shading of its own, or its run
    properties are an empty element, which an insert cannot add to."""
    rpr = _rpr_of(run)
    return rpr is not None and (
        rpr.find(f"{{{W}}}highlight") is not None or rpr.find(f"{{{W}}}shd") is not None or part.offs[rpr].empty
    )


def _highlight_at(part: _Part, rpr: ET.Element) -> int:
    """The byte at which a w:highlight goes in this w:rPr, keeping the schema's order."""
    for child in rpr:
        if child.tag.startswith(f"{{{W}}}") and child.tag[len(W) + 2:] in _AFTER_HIGHLIGHT:
            return part.offs[child].open_start
    return part.offs[rpr].close_start


def _highlight(wq: bytes, colour: str) -> bytes:
    return b"<" + wq + b"highlight " + wq + b'val="' + colour.encode() + b'"/>'


def _rpr_copy(part: _Part, run: ET.Element, colour: str | None) -> bytes:
    """The run properties for a run opened by a split: a byte copy, with a highlight added when
    the run's piece is coloured."""
    rpr = _rpr_of(run)
    wq = part.wq
    if rpr is None:
        return b"<" + wq + b"rPr>" + _highlight(wq, colour) + b"</" + wq + b"rPr>" if colour else b""
    o = part.offs[rpr]
    copy = part.data[o.open_start:o.close_end]
    if not colour:
        return copy
    if o.empty:
        q = _qname(part.data, o.open_start)
        return b"<" + q + b">" + _highlight(wq, colour) + b"</" + q + b">"
    at = _highlight_at(part, rpr) - o.open_start
    return copy[:at] + _highlight(wq, colour) + copy[at:]


def _splice(data: bytes, ins: list[tuple[int, int, bytes]]) -> bytes:
    """The part with each insert put at its byte offset. `ins` is sorted."""
    pieces, at = [], 0
    for byte, _, b in ins:
        pieces.append(data[at:byte])
        pieces.append(b)
        at = byte
    pieces.append(data[at:])
    return b"".join(pieces)


def write_annotated(src: Path, dest: Path, *, text_sha256: str, items: list[Item], date: str) -> Result:
    """Write `dest`, a copy of `src` with a comment on each item. Raises Refused; never leaves a
    partial file. `text_sha256` is the digest of the text the items' offsets are into: the copy
    is refused unless the file reads to exactly that text."""

    if dest.exists():
        raise Refused(f"{dest.name} exists; an annotated copy is never overwritten")
    r = _read(src)
    if hashlib.sha256(r.doc.text.encode("utf-8")).hexdigest() != text_sha256:
        raise Refused("the text that was checked is not the text read from this Word file "
                      "(the court-filing clean-up changed it), so no position can be trusted")
    placer = _Placer(r)

    placed: list[tuple[int, Item, _Point, _Point]] = []
    not_anchored: list[tuple[str, str]] = []
    for item in items:
        try:
            if not (0 <= item.start < item.end <= len(r.doc.text)):
                raise _NotPlaced("its position is outside the text")
            a, b = placer.entry(item.start, end=False), placer.entry(item.end, end=True)
            if not placer.same_container(a, b):
                raise _NotPlaced("it crosses from the body into a note, or between notes")
            p0, p1 = placer.point(item.start, end=False), placer.point(item.end, end=True)
        except _NotPlaced as e:
            if item.required:
                raise Refused(f"the {item.label} comment could not be placed: {e}") from None
            not_anchored.append((item.label, str(e)))
            continue
        placed.append((len(placed), item, p0, p1))

    # The comments part: the existing one, or a new one.
    main_name = next(n for n, p in r.parts.items() if p.root is not None and p.root.tag == f"{{{W}}}document")
    d, base = posixpath.split(main_name)
    rels_name = posixpath.join(d, "_rels", base + ".rels")
    # No relationships part: one is created below with only the comments relationship. Word
    # always writes this part, so only a hand-built or unusual file lacks it.
    rels_part = _part_of(r, rels_name) if rels_name in r.raw else None
    existing_target = None
    for rel in (rels_part.root if rels_part is not None else []):
        if rel.get("Type") == D.REL_COMMENTS and rel.get("TargetMode") != "External":
            existing_target = posixpath.normpath(posixpath.join(d, rel.get("Target") or ""))
    first_id = 0
    comments_name = existing_target or posixpath.join(d, "comments.xml")
    if existing_target is not None:
        if existing_target not in r.raw:
            raise Refused("the Word file names a comments part it does not hold")
        cpart = _part_of(r, existing_target)
        if cpart.offs[cpart.root].empty:
            raise Refused("the Word file's comments part is an empty element, which cannot take an insert")
        ids = [int(c.get(f"{{{W}}}id")) for c in cpart.root if (c.get(f"{{{W}}}id") or "").lstrip("-").isdigit()]
        first_id = max(ids, default=-1) + 1
    elif comments_name in r.raw:
        raise Refused(f"the Word file holds a part named {comments_name} that is not its comments part")

    # Colour by character: the innermost coloured item placed over it, so an item inside a
    # sentence shows its own colour on its own words and the sentence's colour fills the rest;
    # among items of equal span, the lower rank (decisions 2026-12-06, finding 7). Before this
    # the lower rank always won, and a VERIFIED item inside any coloured sentence was never green.
    colour_at: dict[int, tuple[tuple[int, int], str]] = {}
    for _, item, _, _ in placed:
        if item.colour:
            if item.colour not in HIGHLIGHTS:
                raise Refused(f"{item.colour} is not a highlight this writer uses")
            key = (item.end - item.start, item.rank)
            for c in range(item.start, item.end):
                if c not in colour_at or key < colour_at[c][0]:
                    colour_at[c] = (key, item.colour)

    def colour(c: int) -> str | None:
        hit = colour_at.get(c)
        return hit[1] if hit else None

    # The original's run for each character, to colour and to check against.
    run_at: dict[int, tuple[str, ET.Element]] = {}
    for j, pieces in enumerate(placer.events):
        at = r.doc.map[j]["start"]
        for ev in pieces:
            for c in range(at, at + len(ev[2])):
                run_at[c] = (r.entry_part[j], ev[3])
            at += len(ev[2])

    # Inserts, by part: byte -> list of (order, bytes); split points by part and byte.
    inserts: dict[str, list[tuple[int, int, bytes]]] = {}
    groups: dict[tuple[str, int], dict] = {}

    def group(pt: _Point) -> dict:
        g = groups.setdefault((pt.part, pt.byte), {"point": pt, "ends": [], "starts": []})
        if pt.run is not None and g["point"].run is None:
            g["point"] = pt
        return g

    for n, (_, _item, p0, p1) in enumerate(placed):
        cid = first_id + n
        group(p0)["starts"].append(cid)
        group(p1)["ends"].append(cid)

    uncoloured: set[int] = set()
    preserved: set = set()
    for (pname, byte), g in groups.items():
        part = r.parts[pname]
        wq = part.wq
        pt: _Point = g["point"]
        # A point anchor: the reference run only. An item's start still splits its run (for
        # the color), but nothing is written there.
        markers = b"".join(
            b"<" + wq + b"r><" + wq + b'commentReference ' + wq + b'id="%d"/></' % cid + wq + b"r>"
            for cid in sorted(g["ends"])
        )
        ins = inserts.setdefault(pname, [])
        if pt.run is None:
            ins.append((byte, 1, markers))
            continue
        run = pt.run
        ro = part.offs[run]
        rq = _qname(part.data, ro.open_start)
        new_colour = None if _keeps_own_colour(part, run) else colour(pt.char)
        piece = b"</" + rq + b">" + markers + part.data[ro.open_start:ro.open_end] + _rpr_copy(part, run, new_colour)
        if pt.t is not None:
            to = part.offs[pt.t]
            tq = _qname(part.data, to.open_start)
            piece = b"</" + tq + b">" + piece + b"<" + tq + b' xml:space="preserve">'
            if pt.t.get(XML_SPACE) is None and pt.t not in preserved:
                ins.append((to.open_end - 1, 0, b' xml:space="preserve"'))
                preserved.add(pt.t)  # one attribute per w:t, however many splits
        ins.append((byte, 1, piece))

    # Colour each run's first piece in place: in its own w:rPr, or a new one after its start tag.
    first_char: dict[ET.Element, int] = {}
    for c in sorted(run_at):
        first_char.setdefault(run_at[c][1], c)
    for run, c0 in first_char.items():
        col = colour(c0)
        pname = run_at[c0][0]
        part = r.parts[pname]
        if not col or _keeps_own_colour(part, run):
            continue
        rpr = _rpr_of(run)
        if rpr is None:
            inserts.setdefault(pname, []).append(
                (part.offs[run].open_end, 0, b"<" + part.wq + b"rPr>" + _highlight(part.wq, col) + b"</" + part.wq + b"rPr>"))
        else:
            inserts.setdefault(pname, []).append((_highlight_at(part, rpr), 0, _highlight(part.wq, col)))

    # Which placed items lost colour somewhere: a character whose original run keeps its own
    # colour, or sits in a run whose first piece could not be coloured.
    for n, (_, item, _, _) in enumerate(placed):
        if not item.colour:
            continue
        for c in range(item.start, item.end):
            if (c in run_at and colour(c) == item.colour
                    and _keeps_own_colour(r.parts[run_at[c][0]], run_at[c][1])):
                uncoloured.add(n)
                break

    # The comments. A comment that reports on the others is written now that they are placed.
    uncoloured_labels = [placed[n][1].label for n in sorted(uncoloured)]
    for _, item, _, _ in placed:
        if callable(item.lines):
            item.lines = item.lines(list(not_anchored), list(uncoloured_labels))
    new_parts: dict[str, bytes] = {}
    if existing_target is not None:
        cpart = r.parts[existing_target]
        if cpart.wq is None:
            raise Refused("the comments part declares no WordprocessingML prefix on its root")
        comment_xml = b"".join(_comment(first_id + n, item, date, cpart.wq) for n, (_, item, _, _) in enumerate(placed))
        inserts.setdefault(existing_target, []).append((cpart.offs[cpart.root].close_start, 2, comment_xml))
    else:
        comment_xml = b"".join(_comment(first_id + n, item, date, b"w:") for n, (_, item, _, _) in enumerate(placed))
        new_parts[comments_name] = (
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
            b'<w:comments xmlns:w="' + W.encode() + b'">' + comment_xml + b"</w:comments>"
        )
        target = posixpath.relpath(comments_name, d).encode()
        if rels_part is None:
            new_parts[rels_name] = (
                b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
                b'<Relationships xmlns="' + RELS_NS.encode() + b'"><Relationship Id="rIdVA1" Type="'
                + D.REL_COMMENTS.encode() + b'" Target="' + target + b'"/></Relationships>'
            )
        else:
            rid = _free_id(rels_part.root)
            rq = _qname(rels_part.data, rels_part.offs[rels_part.root].open_start)
            prefix = rq[:rq.index(b":") + 1] if b":" in rq else b""
            inserts.setdefault(rels_name, []).append((
                rels_part.offs[rels_part.root].close_start, 2,
                b"<" + prefix + b'Relationship Id="' + rid.encode() + b'" Type="' + D.REL_COMMENTS.encode()
                + b'" Target="' + target + b'"/>'))
        ct = _part_of(r, "[Content_Types].xml")
        cq = _qname(ct.data, ct.offs[ct.root].open_start)
        prefix = cq[:cq.index(b":") + 1] if b":" in cq else b""
        inserts.setdefault("[Content_Types].xml", []).append((
            ct.offs[ct.root].close_start, 2,
            b"<" + prefix + b'Override PartName="/' + comments_name.encode() + b'" ContentType="'
            + COMMENTS_TYPE.encode() + b'"/>'))
        if rels_part is None and not any(
                el.tag.rsplit("}", 1)[-1] == "Default" and (el.get("Extension") or "").lower() == "rels"
                for el in ct.root):
            inserts["[Content_Types].xml"].append((
                ct.offs[ct.root].close_start, 2,
                b"<" + prefix + b'Default Extension="rels" ContentType="' + RELS_TYPE.encode() + b'"/>'))

    # Splice.
    out_parts: dict[str, bytes] = {}
    for pname, ins in inserts.items():
        data = r.raw[pname]
        ins.sort(key=lambda x: (x[0], x[1]))
        out_parts[pname] = _splice(data, ins)
        # Check 1: inserts only.
        back, at = [], 0
        new = out_parts[pname]
        shift = 0
        for byte, _, b in ins:
            back.append(new[at:byte + shift])
            if new[byte + shift:byte + shift + len(b)] != b:
                raise Refused(f"check 1 failed: an insert into {pname} is not where it was put")
            at = byte + shift + len(b)
            shift += len(b)
        back.append(new[at:])
        if b"".join(back) != data:
            raise Refused(f"check 1 failed: {pname} changed other than by inserts")

    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    try:
        with zipfile.ZipFile(tmp, "w") as z:
            for info in r.infos:
                zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                zi.compress_type = info.compress_type
                zi.external_attr = info.external_attr
                z.writestr(zi, out_parts.get(info.filename, r.raw[info.filename]))
            for name, data in new_parts.items():
                zi = zipfile.ZipInfo(name, date_time=r.infos[0].date_time if r.infos else (1980, 1, 1, 0, 0, 0))
                zi.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(zi, data)
        _check(r, tmp, placed, first_id, out_parts, new_parts, colour, run_at)
        digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()
    return Result(dest, digest, len(placed), not_anchored, uncoloured_labels)


def _part_of(r: _Read, name: str) -> _Part:
    if name not in r.parts:
        _parse(r.raw[name], name, r.parts)
    return r.parts[name]


def _free_id(root: ET.Element) -> str:
    taken = {el.get("Id") for el in root}
    n = 1
    while f"rIdVA{n}" in taken:
        n += 1
    return f"rIdVA{n}"


def _comment_runs(line, q: str) -> str:
    """A comment line's runs. A line is text, or a list of (text, highlight) pieces, as the
    summary's legend is: each color word is written in its own highlight."""
    pieces = [(line, None)] if isinstance(line, str) else line
    out = []
    for text, mark in pieces:
        rpr = f'<{q}rPr><{q}highlight {q}val="{mark}"/></{q}rPr>' if mark else ""
        out.append(f'<{q}r>{rpr}<{q}t xml:space="preserve">{_esc(_xml_text(text))}</{q}t></{q}r>')
    return "".join(out)


def _comment(cid: int, item: Item, date: str, wq: bytes) -> bytes:
    """One w:comment, written with the prefix the comments part binds."""
    q = wq.decode()
    paras = "".join(f"<{q}p>{_comment_runs(line, q)}</{q}p>" for line in item.lines) or f"<{q}p/>"
    return (f'<{q}comment {q}id="{cid}" {q}author="{_esc(_xml_text(item.author))}" {q}date="{date}" '
            f'{q}initials="VA">{paras}</{q}comment>').encode()


# ---------------------------------------------------------------- the checks on the written copy


def _check(r: _Read, path: Path, placed, first_id, out_parts, new_parts, colour, run_at) -> None:
    # Check 2: every other part is the original's, and no part is added or dropped but comments.
    with zipfile.ZipFile(path) as z:
        names = [i.filename for i in z.infolist()]
        if set(names) != set(r.raw) | set(new_parts):
            raise Refused("check 2 failed: the copy's parts are not the original's")
        for name in r.raw:
            want = out_parts.get(name, r.raw[name])
            if z.read(name) != want:
                raise Refused(f"check 2 failed: part {name} is not as written")
        # Check 5: every part written parses, with intake's refusals.
        for name in list(out_parts) + list(new_parts):
            try:
                D._xml(z.read(name), name)
            except D.Refused as e:
                raise Refused(f"check 5 failed: {e.reason}") from None

    # Check 3: the same text and map.
    try:
        again = D.read_docx(path)
    except (D.Refused, D.NotWord) as e:
        raise Refused(f"check 3 failed: the copy does not read ({e.reason})") from None
    if again.text != r.doc.text or again.map != r.doc.map:
        raise Refused("check 3 failed: the copy does not read to the original's text and map")

    # Check 4: every anchor is just after its item; check 7: every character's color.
    r2 = _read(path)
    wrong: tuple | None = None
    anchors: dict[int, int] = {}
    for j, p in enumerate(r2.doc.sources):
        at = r2.doc.map[j]["start"]
        for kind, el, piece, run in r2.walk.trace.get(p, []):
            if kind == "mark":
                if el.tag == f"{{{W}}}commentReference":
                    anchors[int(el.get(f"{{{W}}}id"))] = at
                continue
            for c in range(at, at + len(piece)):
                rpr = _rpr_of(run)
                hl = rpr.find(f"{{{W}}}highlight") if rpr is not None else None
                got = hl.get(f"{{{W}}}val") if hl is not None else None
                orun = run_at[c][1]
                orpr = _rpr_of(orun)
                if _keeps_own_colour(r.parts[run_at[c][0]], orun):
                    ohl = orpr.find(f"{{{W}}}highlight") if orpr is not None else None
                    want = ohl.get(f"{{{W}}}val") if ohl is not None else None
                else:
                    want = colour(c)
                if got != want and wrong is None:
                    wrong = (c, got, want)
            at += len(piece)
    for n, (_, item, _, _) in enumerate(placed):
        cid = first_id + n
        if anchors.get(cid) != item.end:
            raise Refused(f"check 4 failed: comment {cid} is not anchored just after its item")
    if wrong is not None:
        c, got, want = wrong
        raise Refused(f"check 7 failed: character {c} is colored {got}, not {want}")
