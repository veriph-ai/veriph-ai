"""Does a PDF's text layer read correctly? A LABEL for the client, never a refusal.

Label and run, not refuse: "make some judgements but notify the client of the
issue". Stencil images count, the font clause is dropped, nothing prints when nothing fires,
and the S1 label means an OCR TEXT LAYER, so a page counts only when a full-page image
AND a hidden text layer are both on it, tested deterministically. `check` still runs and no
determination changes; a fixed line goes into the CLI, intake.json and every record. A label does NOT stop a false
accusation from a garbled layer reaching the client. It sits beside it.

Two signals; either one labels the document.

  S1  OCR text layer. Up to SAMPLE pages, spread evenly (as the r4 corpus rule,
      scan_detect.py, re-implemented on poppler: the corpus code uses PyMuPDF, which is AGPL-3.0 and is
      never shipped). A page is an OCR-layer page when (image clause) an image or a stencil mask covers
      more than IMAGE_AREA of it (pdfimages -list: pixels / ppi) AND it carries a hidden text
      layer, H1 or H2 below (qpdf). The document fires when more than half the sampled pages are
      OCR-layer pages. The earlier page test (the image clause alone) is kept as `image_clause`. r4's FONT clause (no more embedded than non-embedded fonts) is
      still counted but no longer decides: OCR software embeds a font for its invisible layer, and
      the first version missed real scans that way. The r4 form (image AND font) is kept as `r4_form` for
      comparison against the corpus lists only.
  S2  font-map substitution: `extraction_artefacts.extraction_is_corrupted` on the intake text,
      imported, not copied.

Not adversarially robust: a filer can make a scan look born-digital (embed a font). S1 is for
honest garbled layers. An instrument failure is NOT_CHECKED and carries its own line.
"""

from __future__ import annotations

import re

from beacon import pdf_sandbox as S
from beacon.extraction_artefacts import extraction_is_corrupted, internal_capital_words

SAMPLE = 12        # pages sampled, as scan_detect.py
IMAGE_AREA = 0.5   # an image covering more than this fraction of the page is a full-page image

#: The label lines. Draft wording; the code reads only these.
LABEL_SCAN = ("This PDF's text appears to come from OCR software: a text layer lies over a page image. "
              "Some findings may come from misread characters. Check any flagged citation "
              "against the printed page.")
LABEL_FONT_MAP = ("This PDF's text layer appears to map some characters to the wrong letters. "
                  "Some findings may come from misread characters. Check any flagged citation "
                  "against the printed page.")
LABEL_NOT_CHECKED = ("Whether this PDF's text layer reads correctly could not be checked ({why}). "
                     "Nothing is implied either way.")


def sample_pages(n: int, sample: int = SAMPLE) -> list[int]:
    """0-based page indexes, exactly as scan_detect.py chooses them."""
    if n <= sample:
        return list(range(n))
    return [int(i * (n - 1) / (sample - 1)) for i in range(sample)]


_FONT_ROW = re.compile(rb"^(.*\S)\s+(yes|no)\s+(yes|no)\s+(yes|no)\s+(\d+)\s+(\d+)\s*$")


def parse_pdffonts(out: bytes) -> tuple[int, int]:
    """(embedded, not embedded) from pdffonts output. Columns are read from the RIGHT, so a font
    name holding spaces cannot shift them. A row that does not parse is an instrument error."""
    lines = out.splitlines()
    if len(lines) < 2 or not lines[0].startswith(b"name") or not lines[1].startswith(b"----"):
        raise S.InstrumentError("pdffonts: unexpected header")
    emb = non = 0
    for line in lines[2:]:
        if not line.strip():
            continue
        m = _FONT_ROW.match(line)
        if m is None:
            raise S.InstrumentError("pdffonts: a row does not parse")
        if m.group(2) == b"yes":
            emb += 1
        else:
            non += 1
    return emb, non


def parse_pdfimages(out: bytes, page: int) -> list[tuple[float, float]]:
    """[(width_pt, height_pt)] of the images placed on `page` (1-based), from pdfimages -list.
    `image` and `stencil` rows are page content: a stencil is a 1-bit image mask, which is how a
    black-and-white scan is often drawn (the first version skipped them and missed real scans). `smask` and `mask`
    rows are transparency for another image, not content. Size = pixels / ppi * 72."""
    lines = out.splitlines()
    if len(lines) < 2 or not lines[0].lstrip().startswith(b"page") or not lines[1].startswith(b"----"):
        raise S.InstrumentError("pdfimages: unexpected header")
    found = []
    for line in lines[2:]:
        if not line.strip():
            continue
        t = line.split()
        if len(t) > 10 and t[10] == b"[inline]":
            # An inline image: poppler prints one "[inline]" where the object and ID columns go, so
            # the row is one field short (the earlier version sent such PDFs to not_checked). It is page content.
            t = t[:10] + [b"[inline]", b"-"] + t[11:]
        if len(t) < 14 or not t[0].isdigit():
            raise S.InstrumentError("pdfimages: a row does not parse")
        if int(t[0]) != page:
            raise S.InstrumentError("pdfimages: a row names a page that was not asked for")
        if t[2] not in (b"image", b"stencil"):
            continue
        try:
            w, h, xppi, yppi = int(t[3]), int(t[4]), float(t[12]), float(t[13])
        except ValueError:
            raise S.InstrumentError("pdfimages: a size field does not parse") from None
        if xppi <= 0 or yppi <= 0:
            continue  # poppler prints 0 ppi for an image it cannot place; it covers nothing known
        found.append((w / xppi * 72.0, h / yppi * 72.0))
    return found


def scan_signal(pdf: str) -> dict:
    """S1 on one PDF. Raises S.InstrumentError on any instrument failure."""
    with S.workdir() as td:
        staged = S.stage(pdf, td)
        geo = S.page_geometry(staged, td)
        idx = sample_pages(len(geo))
        hidden = hidden_layer_pages(staged, td, idx, geo)
        image_pages = font_pages = r4_pages = h1_pages = h2_pages = h3_pages = ocr_pages = 0
        for i, (h1, h2, h3) in zip(idx, hidden):
            w, h, _ = geo[i]
            p = str(i + 1)
            fonts = S.tool_stdout("pdffonts", ["-f", p, "-l", p], staged, td)
            images = S.tool_stdout("pdfimages", ["-list", "-f", p, "-l", p], staged, td)
            emb, non = parse_pdffonts(fonts)
            big = any(iw * ih > IMAGE_AREA * w * h for iw, ih in parse_pdfimages(images, i + 1))
            font_clause = not (emb > non)
            image_pages += big
            font_pages += font_clause
            r4_pages += big and font_clause
            h1_pages += big and h1
            h2_pages += big and h2
            h3_pages += big and h3
            ocr_pages += big and (h1 or h2 or h3)
    n = len(idx)
    fired = ocr_pages * 2 > n
    return {"sampled": n, "pages": len(geo), "image_clause_pages": image_pages,
            "font_clause_pages": font_pages, "r4_form_pages": r4_pages,
            "h1_pages": h1_pages, "h2_pages": h2_pages, "h3_pages": h3_pages, "ocr_layer_pages": ocr_pages,
            "image_clause": image_pages * 2 > n, "font_clause": font_pages * 2 > n,
            "r4_form": r4_pages * 2 > n,
            # Which text-layer clauses have pages when S1 fires: "+"-joined, e.g. "h1", "h2+h3".
            # "h3" alone is the h3_only subset. None when S1 does not fire.
            "fired_by": (None if not fired else "+".join(
                k for k, n in (("h1", h1_pages), ("h2", h2_pages), ("h3", h3_pages)) if n)),
            "fired": fired,
            "qpdf": {"version": S.PINNED_QPDF_VERSION, "sha256": S.file_sha256(S.qpdf_tool())}}


def font_map_signal(text: str) -> dict:
    """S2 on the intake text: counts per letter only, never the words."""
    per = internal_capital_words(text)
    return {"fired": extraction_is_corrupted(text),
            "max_words_one_letter": max((len(v) for v in per.values()), default=0)}


def assess(pdf: str, text: str) -> dict:
    """The text-layer row for intake.json. state: labelled | not_labelled | not_checked.
    S2 is computed even when S1 cannot be, and a failed S1 is never read as clean."""
    row: dict = {"font_map": font_map_signal(text)}
    try:
        row["scan"] = scan_signal(pdf)
    except S.InstrumentError as e:
        row["scan"] = None
        row["state"] = "not_checked"
        row["lines"] = [LABEL_NOT_CHECKED.format(why=str(e)[:200])]
        if row["font_map"]["fired"]:
            row["lines"].append(LABEL_FONT_MAP)
        return row
    lines = []
    if row["scan"]["fired"]:
        lines.append(LABEL_SCAN)
    if row["font_map"]["fired"]:
        lines.append(LABEL_FONT_MAP)
    row["state"] = "labelled" if lines else "not_labelled"
    # Nothing prints when nothing fires. The row and its counts
    # still say the check RAN, so a check that never ran stays distinguishable from a clean one.
    row["lines"] = lines
    return row


# ---- the hidden-text test --------------------------------------------------------------------------
# A sampled page passes S1 only when the image clause holds AND the page carries a hidden text layer:
#   H1  text with a non-space byte shown while the render mode is 3 (invisible) or 7 (clip only);
#   H2  text with a non-space byte shown in ANY mode, and LATER on the page an image is drawn whose
#       placement covers more than IMAGE_AREA of the page (text drawn first, the scan painted over it).
# qpdf decodes the content streams; the tokenizer below is ours. Image data is never decoded. Any
# parse failure, limit or qpdf failure raises S.InstrumentError, which assess() reads as NOT CHECKED.

HIDDEN_MODES = (3, 7)
FORM_DEPTH = 8           # Form XObjects nested deeper than this: not checked
MAX_STREAMS = 4000       # content and form streams fetched for the sampled pages
_WS = b"\x00\t\n\x0c\r "
_DELIM = b"()<>[]{}/%"
_BLANK = frozenset(b" \t\r\n\x00\x0c")
_NUM = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)$")
_REF = re.compile(r"^(\d+) (\d+) R$")


class _Op(bytes):
    """An operator token, distinct from a name or a string."""


class _Name(str):
    """A /Name token, without the slash."""


class _Lexer:
    def __init__(self, data: bytes):
        self.d, self.i = data, 0

    def _skip_ws(self):
        d, n = self.d, len(self.d)
        while self.i < n:
            c = d[self.i]
            if c in _WS:
                self.i += 1
            elif c == 0x25:  # % comment to end of line
                while self.i < n and d[self.i] not in b"\r\n":
                    self.i += 1
            else:
                return

    def _literal(self) -> bytes:
        d, n, out, depth = self.d, len(self.d), bytearray(), 1
        self.i += 1
        while self.i < n:
            c = d[self.i]
            self.i += 1
            if c == 0x5C:  # backslash
                if self.i >= n:
                    break
                e = d[self.i]
                self.i += 1
                if e in b"nrtbf":
                    out.append(b"\n\r\t\b\f"[b"nrtbf".index(e)])
                elif 0x30 <= e <= 0x37:
                    v, k = e - 0x30, 0
                    while k < 2 and self.i < n and 0x30 <= d[self.i] <= 0x37:
                        v, k, self.i = v * 8 + d[self.i] - 0x30, k + 1, self.i + 1
                    out.append(v & 0xFF)
                elif e in b"\r\n":
                    if e == 0x0D and self.i < n and d[self.i] == 0x0A:
                        self.i += 1
                else:
                    out.append(e)
            elif c == 0x28:
                depth += 1
                out.append(c)
            elif c == 0x29:
                depth -= 1
                if depth == 0:
                    return bytes(out)
                out.append(c)
            else:
                out.append(c)
        raise S.InstrumentError("content stream: unterminated string")

    def _hex(self) -> bytes:
        j = self.d.find(b">", self.i + 1)
        if j < 0:
            raise S.InstrumentError("content stream: unterminated hex string")
        h = bytes(c for c in self.d[self.i + 1:j] if c not in _WS)
        self.i = j + 1
        if len(h) % 2:
            h += b"0"
        try:
            return bytes.fromhex(h.decode("ascii"))
        except ValueError:
            raise S.InstrumentError("content stream: bad hex string") from None

    def token(self):
        """The next token, or None at the end. Arrays come back as lists, dicts as dicts."""
        self._skip_ws()
        d, n = self.d, len(self.d)
        if self.i >= n:
            return None
        c = d[self.i]
        if c == 0x28:
            return self._literal()
        if c == 0x3C:
            if self.i + 1 < n and d[self.i + 1] == 0x3C:
                self.i += 2
                return self._dict(b">>")
            return self._hex()
        if c == 0x5B:
            self.i += 1
            return self._array()
        if c == 0x5D or c == 0x3E:
            raise S.InstrumentError("content stream: unbalanced delimiter")
        if c == 0x2F:
            j = self.i + 1
            while j < n and d[j] not in _WS and d[j] not in _DELIM:
                j += 1
            tok, self.i = d[self.i + 1:j], j
            tok = re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), tok)
            return _Name(tok.decode("latin-1"))
        if c in b"{}":
            self.i += 1
            return _Op(bytes([c]))
        j = self.i
        while j < n and d[j] not in _WS and d[j] not in _DELIM:
            j += 1
        tok, self.i = d[self.i:j], j
        if _NUM.match(tok):
            return float(tok)
        return _Op(tok)

    def _array(self):
        out = []
        while True:
            self._skip_ws()
            if self.i >= len(self.d):
                raise S.InstrumentError("content stream: unterminated array")
            if self.d[self.i] == 0x5D:
                self.i += 1
                return out
            out.append(self.token())

    def _dict(self, end):
        items = []
        while True:
            self._skip_ws()
            if self.i >= len(self.d):
                raise S.InstrumentError("content stream: unterminated dictionary")
            if self.d.startswith(end, self.i):
                self.i += len(end)
                return dict(zip(items[0::2], items[1::2]))
            items.append(self.token())

    def inline_image(self) -> dict:
        """After BI: the image dict up to ID, then its data skipped. Returns the dict."""
        items = []
        while True:
            t = self.token()
            if t is None:
                raise S.InstrumentError("content stream: BI without ID")
            if isinstance(t, _Op) and t == b"ID":
                break
            items.append(t)
        img = dict(zip(items[0::2], items[1::2]))
        start = self.i + 1  # exactly one white-space byte follows ID
        length = _inline_length(img)
        if length is not None:
            j = start + length
            k = j
            while k < len(self.d) and self.d[k] in _WS:
                k += 1
            if self.d.startswith(b"EI", k) and (k + 2 == len(self.d) or self.d[k + 2] in _WS or self.d[k + 2] in _DELIM):
                self.i = k + 2
                return img
        # Filtered data (or a length that did not land on EI): the first EI between white space.
        m = re.compile(rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r ()<>\[\]{}/%]|$)").search(self.d, start)
        if m is None:
            raise S.InstrumentError("content stream: inline image without EI")
        self.i = m.end()
        return img


_INLINE_CS = {"G": 1, "DeviceGray": 1, "RGB": 3, "DeviceRGB": 3, "CMYK": 4, "DeviceCMYK": 4}


def _inline_length(img: dict):
    """Exact byte length of UNFILTERED inline data, when the dict says it; else None."""
    get = lambda *ks: next((img[k] for k in ks if k in img), None)
    if get("F", "Filter") is not None:
        return None
    w, h = get("W", "Width"), get("H", "Height")
    if not isinstance(w, float) or not isinstance(h, float):
        return None
    if get("IM", "ImageMask") == _Op(b"true"):
        comps, bpc = 1, 1
    else:
        cs, bpc = get("CS", "ColorSpace"), get("BPC", "BitsPerComponent")
        comps = _INLINE_CS.get(cs) if isinstance(cs, _Name) else (1 if isinstance(cs, list) else None)
        if comps is None or not isinstance(bpc, float):
            return None
    return int(h) * ((int(w) * comps * int(bpc) + 7) // 8)


def _mul(m, n):
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)


_IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _nonblank(s) -> bool:
    return isinstance(s, bytes) and not isinstance(s, _Op) and any(c not in _BLANK for c in s)


class _Doc:
    """The objects of one PDF, from qpdf --json=2 (dictionaries) plus the decoded streams fetched."""

    def __init__(self, objects: dict):
        self.o = objects
        self.data: dict[str, bytes] = {}

    def get(self, x):
        if isinstance(x, str):
            m = _REF.match(x)
            if m:
                ent = self.o.get(f"obj:{x}")
                if ent is None:
                    return None
                return ent["stream"]["dict"] if "stream" in ent else ent.get("value")
        return x

    def is_stream(self, ref) -> bool:
        return isinstance(ref, str) and "stream" in (self.o.get(f"obj:{ref}") or {})

    def pages(self) -> list[tuple[str, dict]]:
        """[(page ref, inherited resources)] in document order."""
        root = self.get(self.o.get("trailer", {}).get("value", {}).get("/Root"))
        if not isinstance(root, dict):
            raise S.InstrumentError("qpdf: no document catalog")
        out, seen = [], set()

        def walk(ref, res, depth):
            if depth > 64 or ref in seen:
                raise S.InstrumentError("qpdf: page tree loops or is too deep")
            seen.add(ref)
            node = self.get(ref)
            if not isinstance(node, dict):
                raise S.InstrumentError("qpdf: a page-tree node is not a dictionary")
            res = node.get("/Resources", res)
            if node.get("/Type") == "/Pages" or "/Kids" in node:
                kids = self.get(node.get("/Kids"))
                if not isinstance(kids, list):
                    raise S.InstrumentError("qpdf: /Kids is not an array")
                for k in kids:
                    walk(k, res, depth + 1)
            else:
                out.append((ref, res))

        walk(root.get("/Pages"), None, 0)
        return out

    def contents(self, page_ref) -> list[str]:
        c = self.get(page_ref).get("/Contents")
        c = self.get(c) if isinstance(c, str) and not self.is_stream(c) else c
        refs = c if isinstance(c, list) else ([] if c is None else [c])
        if not all(self.is_stream(r) for r in refs):
            raise S.InstrumentError("qpdf: a page's /Contents is not a stream reference")
        return refs

    def xobjects(self, res) -> dict:
        res = self.get(res)
        if not isinstance(res, dict):
            return {}
        xo = self.get(res.get("/XObject"))
        return xo if isinstance(xo, dict) else {}

    def forms_reachable(self, res, out: set, depth=0):
        """Every Form XObject reachable from these resources, from dictionaries alone."""
        if depth > FORM_DEPTH:
            return
        for ref in self.xobjects(res).values():
            d = self.get(ref)
            if isinstance(d, dict) and d.get("/Subtype") == "/Form" and ref not in out and self.is_stream(ref):
                out.add(ref)
                self.forms_reachable(d.get("/Resources"), out, depth + 1)


def _parse_qpdf_json(raw: bytes) -> dict:
    import json

    try:
        top = json.loads(raw)
        objects = top["qpdf"][1]
    except (ValueError, KeyError, IndexError, TypeError):
        raise S.InstrumentError("qpdf: output is not the expected JSON") from None
    if not isinstance(objects, dict):
        raise S.InstrumentError("qpdf: output is not the expected JSON")
    return objects


def _fetch_streams(doc: _Doc, refs: list[str], staged: str, td: str):
    import base64

    for i in range(0, len(refs), 200):  # bounded argument lists
        part = refs[i:i + 200]
        args = ["--json=2", "--json-key=qpdf", "--json-stream-data=inline", "--decode-level=generalized"]
        args += [f"--json-object={r.split()[0]},{r.split()[1]}" for r in part]
        got = _parse_qpdf_json(S.qpdf_stdout(args, staged, td))
        for r in part:
            st = (got.get(f"obj:{r}") or {}).get("stream")
            if not isinstance(st, dict) or "data" not in st:
                raise S.InstrumentError("qpdf: a content stream came back without data")
            if st.get("dict", {}).get("/Filter") is not None:
                raise S.InstrumentError("qpdf: a content stream's filter could not be decoded")
            try:
                doc.data[r] = base64.b64decode(st["data"], validate=True)
            except ValueError:
                raise S.InstrumentError("qpdf: stream data is not base64") from None


class _PageReader:
    """Reads one page's content in painting order; sets h1 / h2."""

    def __init__(self, doc: _Doc, page_area: float, cover: float = IMAGE_AREA):
        self.doc, self.area, self.cover = doc, page_area, cover
        self.h1 = self.h2 = self.h3 = False
        self.text_seen = False
        self.covered = False      # a full-page image has been drawn on this page (H3)
        self.active: list[str] = []

    def _show(self, tr, s):
        if _nonblank(s):
            self.text_seen = True
            if tr in HIDDEN_MODES:
                self.h1 = True
            elif self.covered:
                self.h3 = True    # visible text over the page image

    def _image(self, ctm):
        a, b, c, d, _, _ = ctm
        if self.area > 0 and abs(a * d - b * c) > self.cover * self.area:
            self.covered = True
            if self.text_seen:
                self.h2 = True

    def run(self, data: bytes, res, ctm=_IDENTITY, tr=0, depth=0):
        lex, stack, gs = _Lexer(data), [], []
        while True:
            t = lex.token()
            if t is None:
                return
            if not isinstance(t, _Op):
                stack.append(t)
                continue
            op, args, stack = bytes(t), stack, []
            if op == b"q":
                gs.append((ctm, tr))
            elif op == b"Q":
                if gs:
                    ctm, tr = gs.pop()
            elif op == b"cm" and len(args) >= 6 and all(isinstance(x, float) for x in args[-6:]):
                ctm = _mul(tuple(args[-6:]), ctm)
            elif op == b"Tr" and args and isinstance(args[-1], float):
                tr = int(args[-1])
            elif op in (b"Tj", b"'") and args:
                self._show(tr, args[-1])
            elif op == b'"' and args:
                self._show(tr, args[-1])
            elif op == b"TJ" and args and isinstance(args[-1], list):
                for s in args[-1]:
                    self._show(tr, s)
            elif op == b"BI":
                lex.inline_image()
                self._image(ctm)
            elif op == b"Do" and args and isinstance(args[-1], _Name):
                ref = self.doc.xobjects(res).get("/" + args[-1])
                xo = self.doc.get(ref)
                if not isinstance(xo, dict):
                    continue
                if xo.get("/Subtype") == "/Image":
                    self._image(ctm)
                elif xo.get("/Subtype") == "/Form":
                    if depth + 1 > FORM_DEPTH:
                        raise S.InstrumentError("content stream: Form XObjects nested too deep")
                    if ref in self.active:
                        raise S.InstrumentError("content stream: a Form XObject draws itself")
                    if ref not in self.doc.data:
                        raise S.InstrumentError("content stream: a Form XObject was not fetched")
                    m = self.doc.get(xo.get("/Matrix"))
                    m = tuple(float(x) for x in m) if isinstance(m, list) and len(m) == 6 else _IDENTITY
                    self.active.append(ref)
                    self.run(self.doc.data[ref], xo.get("/Resources", res), _mul(m, ctm), tr, depth + 1)
                    self.active.pop()


def hidden_layer_pages(staged: str, td: str, idx: list[int], geo) -> list[tuple[bool, bool, bool]]:
    """[(h1, h2, h3)] for the sampled 0-based pages idx. Two qpdf calls: dictionaries, then streams."""
    doc = _Doc(_parse_qpdf_json(S.qpdf_stdout(["--json=2", "--json-key=qpdf", "--json-stream-data=none"], staged, td)))
    pages = doc.pages()
    if len(pages) != len(geo):
        raise S.InstrumentError(f"qpdf finds {len(pages)} pages, pdfinfo {len(geo)}")
    want: list[str] = []
    forms: set = set()
    for i in idx:
        ref, res = pages[i]
        want += doc.contents(ref)
        doc.forms_reachable(res, forms)
    want = list(dict.fromkeys(want + sorted(forms)))
    if len(want) > MAX_STREAMS:
        raise S.InstrumentError(f"more than {MAX_STREAMS} content streams on the sampled pages")
    _fetch_streams(doc, want, staged, td)
    out = []
    for i in idx:
        ref, res = pages[i]
        w, h, _ = geo[i]
        r = _PageReader(doc, w * h)
        data = b"\n".join(doc.data[c] for c in doc.contents(ref))  # one content stream, as the spec reads it
        r.run(data, res)
        out.append((r.h1, r.h2, r.h3))
    return out
