"""Hidden-text reviewer NOTICE for a PDF: text that extraction finds but the rendered page does not show.

Ported from an unpublished research tree: the rule comes from `hidden_text_ink.py`
and the notice from `hidden_text_notice.check`. The rule, its
registered constants and the frame checks are unchanged. Dropped in the port: crops,
fixture and corpus modes.

  words    pdftotext -bbox-layout (reading order); keep words with >= 2 alphanumerics.
  render   pdftoppm -r 150 -gray, CHUNK pages per call.
  ink      inside the word box (clipped to the page), >= P pixels differ from the box's border
           median by >= T.
  hidden   no ink, or the box lies wholly outside the page; plus every word of a pdftohtml line
           whose box lies wholly outside the page.
  notice   a run of >= K consecutive hidden words in reading order.
Registered: T = 24, P = 3, K = 3, 150 dpi. Never re-tuned after a result.

The page frame is the RENDER; pdftotext's page size must match it as given or swapped (1 pt), or
the file is an instrument error. pdftohtml's page size must match within 2 pt, or that page's
off-page pass is NOT CHECKED (listed, never read as clean).

A notice is NOT a finding of concealment. Measured specificity: 0 of 96 district exhibits, met
by abstention; recall is synthetic only. Every poppler call runs through pdf_sandbox.
"""

from __future__ import annotations

import io
import os
import re
import time
from statistics import median

from beacon import pdf_sandbox as S

T = 24     # ink: gray-level difference from the box border median
P = 3      # ink: pixels that must differ
K = 3      # notice: consecutive hidden words
DPI = 150  # render resolution
FRAME_TOL = 1.0          # render vs pdftotext
HTML_TOL = 2.0           # render vs pdftohtml's whole-number page size
CHUNK = 20               # pages rendered per pdftoppm call
NS = "{http://www.w3.org/1999/xhtml}"
ALNUM = re.compile(r"[A-Za-z0-9]")

#: The notice row's wording, W1.
NOTICE_W1 = (
    "Text not visibly drawn: on pages {pages}, the PDF holds text that does not show on the "
    "rendered page, or shows only faintly. This is common in ordinary exhibits (clipped boxes, "
    "template text, faint stamps) and is not a finding of concealment. Look at those pages "
    "before relying on the text."
)
NOT_NOTICED = "Text not visibly drawn: none noticed."
NOT_CHECKED = "Text not visibly drawn: could not be checked ({why}). Nothing is implied about hidden text."


def keep(w: str) -> bool:
    return len(ALNUM.findall(w)) >= 2


def has_ink(img, box, W, H):
    s = DPI / 72.0
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(W, box[2]), min(H, box[3])
    if x1 <= x0 or y1 <= y0:
        return None   # wholly off the page
    a, b = int(x0 * s), int(y0 * s)
    c, d = max(a + 1, min(img.width, int(round(x1 * s)))), max(b + 1, min(img.height, int(round(y1 * s))))
    px = img.load()
    border = [px[i, b] for i in range(a, c)] + [px[i, d - 1] for i in range(a, c)] + \
             [px[a, j] for j in range(b, d)] + [px[c - 1, j] for j in range(b, d)]
    m = median(border)
    n = 0
    for j in range(b, d):
        for i in range(a, c):
            if abs(px[i, j] - m) >= T:
                n += 1
                if n >= P:
                    return True
    return False


def words_by_page(staged, td):
    root = S.parse_xml(S.tool_output("pdftotext", ["-bbox-layout"], staged, "t.html", td))
    pages = []
    for pg in root.iter(f"{NS}page"):
        W, Hh = float(pg.get("width")), float(pg.get("height"))
        ws = [(w.text or "", *(float(w.get(k)) for k in ("xMin", "yMin", "xMax", "yMax"))) for w in pg.iter(f"{NS}word")]
        pages.append({"W": W, "H": Hh, "words": ws})
    return pages


def offpage_lines(staged, td):
    S.run(S.tool("pdftohtml"), ["-xml", "-i", "-zoom", "1", "-q", staged, "h"], td)
    root = S.parse_xml(S.read_output(td, "h.xml"))
    out, dims = {}, {}
    for pg in root.iter("page"):
        n, W, Hh = int(pg.get("number")), float(pg.get("width")), float(pg.get("height"))
        dims[n] = (W, Hh)
        for t in pg.iter("text"):
            x, y, w, h = (float(t.get(k)) for k in ("left", "top", "width", "height"))
            if x + w <= 0 or x >= W or y + h <= 0 or y >= Hh:
                out.setdefault(n, []).append({"text": "".join(t.itertext()), "box": [x, y, w, h]})
    return out, dims


def check(pdf: str) -> dict:
    """One file. Returns the notice record. Raises S.InstrumentError (or any error) on instrument failure."""
    t0 = time.time()
    rep = {"pages": 0, "words": 0, "hidden_words": 0, "runs": [], "noticed": False,
           "rotated_pages": [], "rot180_pages": [], "offpage_not_checked_pages": []}
    near = lambda a, b, tol: abs(a - b) <= tol  # noqa: E731
    with S.workdir() as td:
        staged = S.stage(pdf, td)
        geo = S.page_geometry(staged, td)
        S.check_pixel_budget([(w, h) for w, h, _ in geo], DPI)
        pages = words_by_page(staged, td)
        if len(pages) != len(geo):
            raise S.InstrumentError(f"page count: pdfinfo {len(geo)} vs pdftotext {len(pages)}")
        off, off_dims = offpage_lines(staged, td)
        rep["pages"] = len(pages)
        rep["rot180_pages"] = [i + 1 for i, g in enumerate(geo) if g[2] == 180]
        for c0 in range(0, len(pages), CHUNK):
            c1 = min(len(pages), c0 + CHUNK)
            rd = os.path.join(td, "r")
            os.makedirs(rd, exist_ok=True)
            S.run(S.tool("pdftoppm"), ["-r", str(DPI), "-gray", "-f", str(c0 + 1), "-l", str(c1), staged, "r/p"], td)
            imgs = sorted(os.listdir(rd))
            if len(imgs) != c1 - c0:
                raise S.InstrumentError(f"render: {len(imgs)} images for pages {c0 + 1}-{c1}")
            for k, name in enumerate(imgs):
                pi = c0 + k
                pg = pages[pi]
                img = S.open_gray(io.BytesIO(S.read_output(td, os.path.join("r", name))))
                RW, RH = img.width * 72.0 / DPI, img.height * 72.0 / DPI
                if near(RW, pg["W"], FRAME_TOL) and near(RH, pg["H"], FRAME_TOL):
                    pass
                elif near(RW, pg["H"], FRAME_TOL) and near(RH, pg["W"], FRAME_TOL):
                    rep["rotated_pages"].append(pi + 1)
                else:
                    raise S.InstrumentError(f"frame mismatch p{pi + 1}: render {RW:.1f}x{RH:.1f} vs pdftotext {pg['W']}x{pg['H']}")
                od = off_dims.get(pi + 1)
                off_ok = od is not None and near(od[0], RW, HTML_TOL) and near(od[1], RH, HTML_TOL)
                if not off_ok:
                    rep["offpage_not_checked_pages"].append(pi + 1)
                seq = []
                for (w, *box) in pg["words"]:
                    if not keep(w):
                        continue
                    ink = has_ink(img, box, RW, RH)
                    seq.append({"page": pi + 1, "why": None if ink else ("offpage_box" if ink is None else "no_ink")})
                for ln in (off.get(pi + 1, []) if off_ok else []):
                    seq += [{"page": pi + 1, "why": "offpage_line"} for w in ln["text"].split() if keep(w)]
                rep["words"] += len(seq)
                run = []
                for s in seq + [None]:
                    if s is not None and s["why"]:
                        run.append(s)
                        rep["hidden_words"] += 1
                        continue
                    if len(run) >= K:
                        rep["runs"].append({"page": run[0]["page"], "words": len(run)})
                    run = []
                img.close()
            for f in os.listdir(rd):
                os.remove(os.path.join(rd, f))
    rep["noticed"] = bool(rep["runs"])
    rep["noticed_pages"] = sorted({r["page"] for r in rep["runs"]})
    rep["elapsed_s"] = round(time.time() - t0, 1)
    return rep


def notice_row(pdf: str) -> dict:
    """The intake record's notice row. An instrument failure is 'could not be checked', never clean.

    The row carries counts and page numbers only, never the hidden words themselves: the text an
    adversary planted is not repeated into a record a person or a model will read."""
    try:
        rep = check(pdf)
    except S.InstrumentError as e:
        return {"state": "not_checked", "text": NOT_CHECKED.format(why=str(e)[:200]), "detail": None}
    except ImportError as e:  # Pillow absent: the notice cannot read pixels
        return {"state": "not_checked", "text": NOT_CHECKED.format(why=f"missing dependency: {e.name}"), "detail": None}
    if rep["noticed"]:
        pages = ", ".join(str(p) for p in rep["noticed_pages"])
        return {"state": "noticed", "text": NOTICE_W1.format(pages=pages), "detail": rep}
    if rep["offpage_not_checked_pages"]:
        # Part of the check did not run on these pages; say so rather than "none noticed".
        pages = ", ".join(str(p) for p in rep["offpage_not_checked_pages"])
        return {"state": "not_noticed_partial",
                "text": f"{NOT_NOTICED} The off-page part was not checked on pages {pages}.",
                "detail": rep}
    return {"state": "not_noticed", "text": NOT_NOTICED, "detail": rep}
