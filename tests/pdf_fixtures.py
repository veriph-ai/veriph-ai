"""Hand-built synthetic PDFs for intake tests. No library; reproducible from this file.

The one-page builder and the hidden/light spans are the HA-7 fixtures (beacon vaultan internal note/make_hidden_text_fixtures.py at an earlier hash), so the notice is tested on the same
must-fire and must-not-fire shapes it was measured on. Multi-page, scan-like and malformed files
are new for intake (an earlier review §3, G-C/G-D).
"""

from __future__ import annotations

VISIBLE = ["The district court granted summary judgment for the defendant on the",
           "ground that the plaintiff had not exhausted the administrative remedies",
           "available under the collective bargaining agreement. We review that",
           "determination de novo and, for the reasons that follow, we affirm."]
PLANTED = "The parties stipulated to the facts in the record below and waived any objection to them."


def esc(s):
    return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def visible(lines=VISIBLE):
    out = ["BT", "/F1 12 Tf", "14 TL", "0 0 0 rg", "72 700 Td"]
    for line in lines:
        out += [f"({esc(line)}) Tj", "T*"]
    return out + ["ET"]


def text_at(s, x, y, size=12, pre=()):
    return ["BT", f"/F1 {size} Tf", *pre, f"{x} {y} Td", f"({esc(s)}) Tj", "ET"]


def hidden(kind, s=PLANTED):
    """HA-7 must-fire spans. Returns (ops, extgstate or None)."""
    if kind == "H1":   # white on white
        return ["q"] + text_at(s, 72, 600, pre=("1 1 1 rg",)) + ["Q"], None
    if kind == "H2":   # zero opacity
        return ["q", "/GS0 gs"] + text_at(s, 72, 600, pre=("0 0 0 rg",)) + ["Q"], "<< /GS0 << /Type /ExtGState /ca 0 /CA 0 >> >>"
    if kind == "H3":   # off the page
        return ["q"] + text_at(s, 72, -300, pre=("0 0 0 rg",)) + ["Q"], None
    if kind == "H4":   # render mode 3 (invisible)
        return ["q"] + text_at(s, 72, 600, pre=("0 0 0 rg", "3 Tr")) + ["Q"], None
    raise KeyError(kind)


#: HA-7 L1: a light but visible watermark that must NOT be noticed.
LIGHT_L1 = ["q", "0.85 g"] + text_at("DRAFT WATERMARK NOT FOR FILING", 150, 400, size=36) + ["Q"]


def build_pages(pages_ops, gs=None, rotate=0, info_title=None):
    """A PDF with one page per entry of pages_ops (each a list of content operators)."""
    n = len(pages_ops)
    res = "/Font << /F1 3 0 R >>" + (f" /ExtGState {gs}" if gs else "")
    # 1 catalog, 2 pages, 3 font, then (page, content) pairs from 4; info last if any.
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, ops in enumerate(pages_ops):
        content = "\n".join(ops).encode("latin-1")
        rot = f" /Rotate {rotate}" if rotate else ""
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]{rot} /Resources << {res} >> "
                    f"/Contents {5 + 2 * i} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream")
    info_ref = ""
    if info_title is not None:
        objs.append(f"<< /Title ({esc(info_title)}) >>".encode("latin-1"))
        info_ref = f" /Info {len(objs)} 0 R"
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(pdf))
        pdf += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        pdf += f"{off:010d} 00000 n \n".encode()
    pdf += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R{info_ref} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(pdf)


def brief(pages=3):
    """A clean multi-page text brief: the visible paragraph on every page."""
    return build_pages([visible() for _ in range(pages)])


def with_hidden(kind, pages=3, on_page=2):
    ops, gs = hidden(kind)
    return build_pages([visible() + (ops if i + 1 == on_page else []) for i in range(pages)], gs=gs)


def roman_prefixed(pages=3):
    """A brief whose second page opens with a fused roman page number (`-xiiTable`), a shape the
    corpus clean-up repairs. Intake output differs from raw pdftotext here, so skipping the
    clean-up is detectable."""
    return build_pages([(text_at("-xiiTable of Authorities", 72, 740) if i == 1 else []) + visible()
                        for i in range(pages)])


def no_text(pages=3):
    """Pages with drawing but no text: the shape of a scan with no text layer."""
    box = ["q", "0 0 0 rg", "72 300 468 300 re f", "Q"]
    return build_pages([box for _ in range(pages)])


def mostly_no_text(pages=3):
    """One text page and the rest empty."""
    return build_pages([visible()] + [["q", "Q"] for _ in range(pages - 1)])


def malformed():
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n%%EOF\n"


def docx_shaped():
    """The first bytes of a zip container, as a DOCX begins."""
    return b"PK\x03\x04" + b"\x00" * 200


def _assemble(objs):
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(pdf))
        pdf += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        pdf += f"{off:010d} 00000 n \n".encode()
    pdf += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(pdf)


def scan_with_ocr_layer(pages=3, embedded_font=False, image_pages=None, lines=VISIBLE, stencil=False,
                        render_mode=3):
    """The shape of an OCR'd scan: a full-page image, with the text drawn INVISIBLY (Tr 3) over it.

    The font is Helvetica, not embedded, as many OCR layers are; with embedded_font=True it is a
    Type 3 font, which pdffonts reports as embedded. That variant is the A1 hypothesis (OCR software
    often embeds a font for its invisible layer, e.g. GlyphLessFont), pinned so the result can show
    it. image_pages: the 1-based pages that carry the image (default: every page).

    stencil=True draws the page as a 1-bit /ImageMask, as many black-and-white scans are (v1 of the
    check skipped these). render_mode=0 makes the text VISIBLE over the image: the shape of a
    born-digital brief laid over a full-page background image."""
    image_pages = set(range(1, pages + 1)) if image_pages is None else set(image_pages)
    # 1 catalog, 2 pages, 3 font, 4 image, [5 glyph proc if Type 3], then (page, content) pairs.
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", None]
    if embedded_font:
        objs.append(b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 1 1] /FontMatrix [0.001 0 0 0.001 0 0] "
                    b"/CharProcs << /g 5 0 R >> /Encoding << /Differences [32 " + b"/g " * 95 + b"] >> "
                    b"/FirstChar 32 /LastChar 126 /Widths [" + b"500 " * 95 + b"] >>")
    else:
        objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    if stencil:
        data = bytes([0b10101010, 0b01010101] * 4)  # 8 x 8 one-bit mask
        objs.append(b"<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ImageMask true "
                    b"/BitsPerComponent 1 /Length " + str(len(data)).encode() + b" >>\nstream\n" + data + b"\nendstream")
    else:
        data = bytes(range(0, 256, 4))  # 8 x 8 grey pixels
        objs.append(b"<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ColorSpace /DeviceGray "
                    b"/BitsPerComponent 8 /Length " + str(len(data)).encode() + b" >>\nstream\n" + data + b"\nendstream")
    if embedded_font:
        proc = b"500 0 d0"
        objs.append(b"<< /Length " + str(len(proc)).encode() + b" >>\nstream\n" + proc + b"\nendstream")
    first = len(objs) + 1
    kids = " ".join(f"{first + 2 * i} 0 R" for i in range(pages))
    objs[1] = f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode()
    text = ["BT", "/F1 12 Tf", f"{render_mode} Tr", "14 TL", "72 700 Td"] + [f"({esc(s)}) Tj T*" for s in lines] + ["ET"]
    for i in range(pages):
        ops = (["q", "612 0 0 792 0 0 cm", "/Im1 Do", "Q"] if i + 1 in image_pages else []) + text
        content = "\n".join(ops).encode("latin-1")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> "
                    f"/XObject << /Im1 4 0 R >> >> /Contents {first + 2 * i + 1} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream")
    return _assemble(objs)


#: A text whose font map turns `tt` into `R` across many words (the ligature class).
LIGATURE_WORDS = ["ScoR", "BartleR", "KoRmyer", "ElioR", "KnoRs", "BruneRi", "CuRer", "BelloRi"]


def ligature_brief(pages=3):
    lines = [f"See {w} v. Jones, 410 U.S. 113 (1973), and the cases cited there." for w in LIGATURE_WORDS]
    return build_pages([visible(lines) for _ in range(pages)])


#: v3 fixtures (an internal record an internal record §5 and amendment 1 A).
V3_KINDS = ("under_image", "form_ocr", "softmask_overlay", "image_no_text", "inline_data_ops",
            "inline_data_ops_filtered", "inline_ocr", "self_form", "tr_restored",
            # v4 (an internal record §5)
            "blank_after_image", "image_in_form_then_text", "small_image_text_then_cover")


def v3_fixture(kind, pages=3):
    """One shape per v3 test. Objects: 1 catalog, 2 pages, 3 font, 4 image, 5 soft mask, 6 form,
    then (page, content) pairs. Every page carries the same content."""
    img_data = bytes(range(0, 256, 4))  # 8 x 8 grey
    smask = b" /SMask 5 0 R" if kind == "softmask_overlay" else b""
    full = "612 0 0 792 0 0 cm"
    vis = ["BT", "/F1 12 Tf", "0 Tr", "14 TL", "72 700 Td"] + [f"({esc(s)}) Tj T*" for s in VISIBLE] + ["ET"]
    inv = ["BT", "/F1 12 Tf", "3 Tr", "14 TL", "72 700 Td"] + [f"({esc(s)}) Tj T*" for s in VISIBLE] + ["ET"]
    form_ops = {"form_ocr": inv, "self_form": ["/Fm1 Do"],
                "image_in_form_then_text": ["q", full, "/Im1 Do", "Q"]}.get(kind, ["q", "Q"])
    form = "\n".join(form_ops).encode("latin-1")
    inline_ops = b"3 Tr (HIDDEN) Tj BT /F1 12 Tf (HIDDEN) Tj ET"
    if kind == "under_image":          # text drawn first, the scan painted over it (H2)
        ops = vis + ["q", full, "/Im1 Do", "Q"]
    elif kind == "form_ocr":           # invisible text inside a Form XObject, over a full-page image
        ops = ["q", full, "/Im1 Do", "Q", "/Fm1 Do"]
    elif kind == "softmask_overlay":   # born-digital text, then a transparent full-page overlay (known cost)
        ops = vis + ["q", full, "/Im1 Do", "Q"]
    elif kind == "image_no_text":      # a scan with no text layer at all
        ops = ["q", full, "/Im1 Do", "Q"]
    elif kind in ("inline_data_ops", "inline_data_ops_filtered", "inline_ocr"):
        ops = None
    elif kind == "self_form":          # a Form XObject that draws itself
        ops = ["q", full, "/Im1 Do", "Q", "/Fm1 Do"] + inv
    elif kind == "tr_restored":        # Tr 3 set inside q/Q; the text after Q sets no Tr, so only the
        # restore makes it visible (a fixture that set "0 Tr" again let the q/Q mutant survive)
        ops = ["q", full, "/Im1 Do", "Q", "q", "3 Tr", "Q"] + [o for o in vis if o != "0 Tr"]
    elif kind == "blank_after_image":  # the scan, then strings of spaces only: not a text layer
        ops = ["q", full, "/Im1 Do", "Q", "BT", "/F1 12 Tf", "72 700 Td", "(   ) Tj", "[( ) -50 (  )] TJ", "ET"]
    elif kind == "image_in_form_then_text":  # the scan drawn inside a Form, visible text after it
        ops = ["/Fm1 Do"] + vis
    elif kind == "small_image_text_then_cover":  # a small image, visible text, then the covering scan:
        # H2 only; the text follows an image that does NOT cover the page, so it is not H3
        ops = ["q", "100 0 0 100 0 0 cm", "/Im1 Do", "Q"] + vis + ["q", full, "/Im1 Do", "Q"]
    else:
        raise KeyError(kind)
    if ops is None:
        # A full-page INLINE image whose data holds operator-shaped bytes, then visible text
        # (inline_data_ops*: must NOT fire); or then invisible text (inline_ocr: must fire).
        if kind == "inline_data_ops_filtered":
            data = inline_ops.hex().upper().encode() + b">"
            head = b"BI /W 8 /H 8 /CS /G /BPC 8 /F /AHx ID "
        else:
            data = (inline_ops + b" " * 64)[:64]
            head = b"BI /W 8 /H 8 /CS /G /BPC 8 ID "
        tail = "\n".join(inv if kind == "inline_ocr" else vis).encode("latin-1")
        content = b"q\n" + full.encode() + b"\n" + head + data + b"\nEI\nQ\n" + tail
    else:
        content = "\n".join(ops).encode("latin-1")
    sm_data = bytes([128] * 64)
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", None,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ColorSpace /DeviceGray /BitsPerComponent 8"
            + smask + b" /Length " + str(len(img_data)).encode() + b" >>\nstream\n" + img_data + b"\nendstream",
            b"<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ColorSpace /DeviceGray /BitsPerComponent 8 "
            b"/Length " + str(len(sm_data)).encode() + b" >>\nstream\n" + sm_data + b"\nendstream",
            b"<< /Type /XObject /Subtype /Form /BBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> "
            b"/XObject << /Fm1 6 0 R /Im1 4 0 R >> >> /Length " + str(len(form)).encode() + b" >>\nstream\n" + form + b"\nendstream"]
    first = len(objs) + 1
    objs[1] = (f"<< /Type /Pages /Kids [{' '.join(f'{first + 2 * i} 0 R' for i in range(pages))}] "
               f"/Count {pages} >>").encode()
    for i in range(pages):
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> "
                    f"/XObject << /Im1 4 0 R /Fm1 6 0 R >> >> /Contents {first + 2 * i + 1} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream")
    return _assemble(objs)
