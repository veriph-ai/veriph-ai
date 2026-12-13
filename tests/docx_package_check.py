"""Package checks a Word file must pass to open without "unreadable content": a test helper.

Static checks only; Word itself is the final judge. What is checked:
  - every part has a content type, from an Override or a Default by extension;
  - every relationship from the package and from the main document names a part that exists,
    and a part of a known kind carries that kind's content type;
  - every XML part parses;
  - every table has a grid with at least one column;
  - every note reference names a note the notes part holds, and every comment range or
    reference names a comment the comments part holds.
"""
from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ET
import zipfile

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
OD = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
WML = "application/vnd.openxmlformats-officedocument.wordprocessingml."

#: Relationship type -> the content types its target may carry.
KINDS = {
    OD + "officeDocument": {WML + "document.main+xml", WML + "template.main+xml"},
    OD + "footnotes": {WML + "footnotes+xml"},
    OD + "endnotes": {WML + "endnotes+xml"},
    OD + "comments": {WML + "comments+xml"},
    OD + "styles": {WML + "styles+xml"},
    OD + "settings": {WML + "settings+xml"},
    OD + "fontTable": {WML + "fontTable+xml"},
    OD + "webSettings": {WML + "webSettings+xml"},
    OD + "numbering": {WML + "numbering+xml"},
    OD + "theme": {"application/vnd.openxmlformats-officedocument.theme+xml"},
}


def problems(path) -> list[str]:
    """Every check that fails, in words. Empty means the package passed."""
    out: list[str] = []
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        types = ET.fromstring(z.read("[Content_Types].xml"))
        default = {d.get("Extension").lower(): d.get("ContentType") for d in types.iter(f"{{{CT}}}Default")}
        override = {o.get("PartName").lstrip("/"): o.get("ContentType") for o in types.iter(f"{{{CT}}}Override")}

        def ctype(name: str) -> str | None:
            return override.get(name) or default.get(name.rsplit(".", 1)[-1].lower())

        for name in sorted(names):
            if not name.endswith("/") and ctype(name) is None:
                out.append(f"{name} has no content type")
            if name.endswith((".xml", ".rels")):
                try:
                    ET.fromstring(z.read(name))
                except ET.ParseError as e:
                    out.append(f"{name} does not parse ({e})")

        main = None
        for rels_name, base in (("_rels/.rels", ""), ("word/_rels/document.xml.rels", "word")):
            if rels_name not in names:
                if rels_name == "_rels/.rels":
                    out.append("the package has no _rels/.rels")
                continue
            for r in ET.fromstring(z.read(rels_name)).iter(f"{{{RELS}}}Relationship"):
                if r.get("TargetMode") == "External":
                    continue
                target = posixpath.normpath(posixpath.join(base, r.get("Target"))).lstrip("/")
                if target not in names:
                    out.append(f"{rels_name} names {target}, which the package does not hold")
                    continue
                want = KINDS.get(r.get("Type"))
                if want is not None and ctype(target) not in want:
                    out.append(f"{target} is a {r.get('Type').rsplit('/', 1)[-1]} part typed {ctype(target)}")
                if r.get("Type") == OD + "officeDocument":
                    main = target

        if main is None:
            return out
        doc = ET.fromstring(z.read(main))
        for tbl in doc.iter(f"{{{W}}}tbl"):
            grid = tbl.find(f"{{{W}}}tblGrid")
            if grid is None or grid.find(f"{{{W}}}gridCol") is None:
                out.append("a table has no grid column")
                break
        for kind in ("footnote", "endnote"):
            refs = {e.get(f"{{{W}}}id") for e in doc.iter(f"{{{W}}}{kind}Reference")}
            part = f"word/{kind}s.xml"
            held = ({e.get(f"{{{W}}}id") for e in ET.fromstring(z.read(part)).iter(f"{{{W}}}{kind}")}
                    if part in names else set())
            if refs - held:
                out.append(f"{kind} reference(s) {sorted(refs - held)} name no {kind}")
        comment_ids: set[str] = set()
        if "word/comments.xml" in names:
            comment_ids = {e.get(f"{{{W}}}id") for e in ET.fromstring(z.read("word/comments.xml")).iter(f"{{{W}}}comment")}
        for part in [main] + [p for p in ("word/footnotes.xml", "word/endnotes.xml") if p in names]:
            root = ET.fromstring(z.read(part))
            for tag in ("commentRangeStart", "commentRangeEnd", "commentReference"):
                ids = {e.get(f"{{{W}}}id") for e in root.iter(f"{{{W}}}{tag}")}
                if ids - comment_ids:
                    out.append(f"{part}: {tag} id(s) {sorted(ids - comment_ids)} name no comment")
    return out
