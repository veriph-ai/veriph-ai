"""The full veriph.ai report, as a Word file beside the annotated copy (decisions 2026-12-06,
"Word write-back: a full Word report beside the annotated copy").

Each item has the number its comment and the JSON carry. Under it, each finding opens with
its statement, the same line the comment writes, so a comment is the report entry cut short.
The finding's own text follows in full: its check, its result, what was found, its basis, and
what it was checked against. The report also holds the run status, the counts, every limit,
the findings about the whole document, and the items that could not be placed.

The package is built from fixed parts (content types, relationships, styles, settings) and
plain paragraphs, and the caller reads it back with intake's reader before keeping it.
"""
from __future__ import annotations

import io
import zipfile

from beacon import annotate as AN
from beacon import netpolicy
from beacon.schema import Finding, VerificationVerdict, check_label

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
_PKG_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
_WML = "application/vnd.openxmlformats-officedocument.wordprocessingml."
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'

T_TITLE = "veriph.ai report: {name}"
T_RUN = "Run status: {status}. Audit event: {event}. Completed: {at}."
T_COPY = "Annotated copy: {copy}. Each comment there starts with its item number in this report."
T_NO_LINKS = "Case links: none in this run. With lookups on, each case found carries its CourtListener link."
T_ITEM = "Item {n}. {status}: {kind}"
T_WORDS = "{words}"
T_PLACE = "Where: {place}."
T_NO_COMMENT = "No comment in the copy: {why}."
T_SETUP = "Lookups were off, so no case was looked up. To check citations against case law: veriph-ai token --lookups on"
T_PLACES = "Places are paragraphs that hold text, counted in the body, and notes numbered in the order Word shows them. A paragraph in a table is counted as a paragraph. Pages are not given: Word lays them out when it opens the file."
T_LINK = "Opinion: "

def plain(text: str) -> str:
    """A finding's own text as the report writes it: exactly as the finding gives it.
    A finding's summary and basis join the product's words with a case name, a citation or a
    quoted passage, and nothing here can tell them apart, so nothing is changed: the report
    never alters brief or source text (decisions 33be67c81). Until 1.2.1 this lowered words in
    capitals, dropped parenthesized setting names, reworded "ground truth" and wrote "This tool"
    for the product name at a sentence start, and each of those changed brief or source text.
    The report's limits give the setup command, and a finding written with lookups off
    repeats it in its own text, as written."""
    return text


def status_words(status: str) -> str:
    """A status in sentence case, the words the statements use: "Not verified", "Not checked"."""
    return AN.STATUS_WORD.get(status, status.capitalize())


def _lookups_off(findings) -> bool:
    return any(netpolicy.NETWORK_OFF in (f.summary or "") + (f.basis or "") for f in findings)
T_CHECK = "Check: {check}. Result: {mark}."
T_FOUND = "Found: {summary}"
T_BASIS = "Basis: {basis}"
T_AGAINST = "Checked against: {authority}"
T_NOT_SHOWN = "Not on the comment: this finding does not set the item's status."
T_NONE = "No check reached this {kind}."


def _esc(s: str) -> str:
    s = "".join(ch if ch in "\t\n" or 0x20 <= ord(ch) <= 0xD7FF or 0xE000 <= ord(ch) <= 0xFFFD
                or 0x10000 <= ord(ch) <= 0x10FFFF else " " for ch in s)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _p(text: str, *, bold: bool = False, size: int | None = None) -> str:
    rpr = ("<w:b/>" if bold else "") + (f'<w:sz w:val="{size}"/>' if size else "")
    rpr = f"<w:rPr>{rpr}</w:rPr>" if rpr else ""
    return f'<w:p><w:r>{rpr}<w:t xml:space="preserve">{_esc(text)}</w:t></w:r></w:p>'


class _Links:
    """External hyperlink relationships, one per distinct web address."""

    def __init__(self):
        self.ids: dict[str, str] = {}

    def para(self, url: str) -> str:
        rid = self.ids.setdefault(url, f"rIdL{len(self.ids) + 1}")
        return (f'<w:p><w:r><w:t xml:space="preserve">{_esc(T_LINK)}</w:t></w:r><w:hyperlink r:id="{rid}">'
                f'<w:r><w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr>'
                f'<w:t xml:space="preserve">{_esc(url)}</w:t></w:r></w:hyperlink></w:p>')

    def rels(self) -> str:
        return "".join(f'<Relationship Id="{rid}" Type="{_REL}hyperlink" Target="{_esc(url)}" TargetMode="External"/>'
                       for url, rid in self.ids.items())


def _web(uri: str | None) -> str | None:
    return uri if uri and uri.startswith(("https://", "http://")) else None


def _authority(a) -> str:
    bits = [a.case_name, a.citation, a.court, str(a.year) if a.year else None]
    return ", ".join(b for b in bits if b)


def _finding(f: Finding, links: _Links) -> list[str]:
    """The finding's paragraphs: its statement first, then its own text in full."""
    out = [_p(AN.statement(f), bold=True),
           _p(T_CHECK.format(check=check_label(f.check), mark=status_words(AN._mark(f)).lower())),
           _p(T_FOUND.format(summary=plain(f.summary)))]
    if f.basis and f.basis != f.summary:
        out.append(_p(T_BASIS.format(basis=plain(f.basis))))
    for a in f.checked_against:
        out.append(_p(T_AGAINST.format(authority=_authority(a))))
        if (url := _web(a.source_uri)):
            out.append(links.para(url))
    if not AN.ranks_for_status(f):
        out.append(_p(T_NOT_SHOWN))
    return out


def _no_comment(e: AN.Entry, not_placed: set[str]) -> str | None:
    """Why the item has no comment in the copy, or None when it has one."""
    if e.label in not_placed:
        return "it could not be placed"
    return None if e.commented else "its status was left out by --comment-on"


def build(verdict: VerificationVerdict, plan: AN.Plan, *, src_name: str, copy_name: str,
          not_anchored: list[tuple[str, str]]) -> bytes:
    """The report's bytes. Every item of the plan is listed, by number."""
    not_placed = {label for label, _ in not_anchored}
    by_status = ", ".join(f"{plan.statuses.count(s)} {s.lower()}" for s in AN.STATUS_ORDER
                          if s in plan.statuses) or "none checked"
    body = [
        _p(T_TITLE.format(name=src_name), bold=True, size=32),
        _p(AN.T_SUM_HEAD),
        _p(T_RUN.format(status=str(verdict.status), event=verdict.audit_event_id,
                        at=verdict.completed_at.isoformat(timespec="seconds"))),
        _p(T_COPY.format(copy=copy_name)),
        _p(AN.T_SUM_ITEMS.format(n=len(plan.statuses), by_status=by_status)),
        _p("Limits", bold=True, size=28),
        *[_p(x) for x in plan.limits],
        *[_p(f"Not placed: {label} ({reason}).") for label, reason in not_anchored],
        *[_p(f"Not placed: {x}.") for x in plan.unanchored],
        "{NO_LINKS}",
        *([_p(T_SETUP)] if _lookups_off(verdict.findings) else []),
        _p(T_PLACES),
        _p("Items", bold=True, size=28),
    ]
    links = _Links()
    for e in plan.entries:
        # The entry leads with the item's words as the brief has them, then where they are.
        body.append(_p(T_ITEM.format(n=e.number, status=status_words(e.status), kind=e.kind), bold=True, size=24))
        body.append(_p(T_WORDS.format(words=" ".join(e.words.split()))))
        if e.place:
            body.append(_p(T_PLACE.format(place=e.place)))
        if (why := _no_comment(e, not_placed)):
            body.append(_p(T_NO_COMMENT.format(why=why)))
        for f in e.findings:
            body += _finding(f, links)
        # The comment's own fixed lines, so every comment line opens a paragraph here.
        for line in e.lines:
            if line in (AN.T_QUOTE_ON_SENTENCE, AN.T_NOTHING_REACHED.format(kind=e.kind)):
                body.append(_p(line))
        if not e.findings and not e.lines:
            body.append(_p(T_NONE.format(kind=e.kind)))
    if plan.doc_level:
        body.append(_p("Findings about the whole document", bold=True, size=28))
        for f in plan.doc_level:
            body += _finding(f, links)
    body[body.index("{NO_LINKS}")] = "" if links.ids else _p(T_NO_LINKS)

    doc = (f'{_HEAD}<w:document xmlns:w="{W}" xmlns:r="{_REL[:-1]}"><w:body>{"".join(body)}'
           '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
           '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" '
           'w:footer="720" w:gutter="0"/></w:sectPr></w:body></w:document>')
    styles = (f'{_HEAD}<w:styles xmlns:w="{W}"><w:docDefaults><w:rPrDefault><w:rPr><w:sz w:val="22"/>'
              '</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="120"/></w:pPr></w:pPrDefault>'
              '</w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
              '<w:name w:val="Normal"/></w:style></w:styles>')
    settings = f'{_HEAD}<w:settings xmlns:w="{W}"/>'
    parts = {
        "[Content_Types].xml": (
            f'{_HEAD}<Types xmlns="{_CT}">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/word/document.xml" ContentType="{_WML}document.main+xml"/>'
            f'<Override PartName="/word/styles.xml" ContentType="{_WML}styles+xml"/>'
            f'<Override PartName="/word/settings.xml" ContentType="{_WML}settings+xml"/></Types>'),
        "_rels/.rels": (f'{_HEAD}<Relationships xmlns="{_PKG_RELS}"><Relationship Id="rId1" '
                        f'Type="{_REL}officeDocument" Target="word/document.xml"/></Relationships>'),
        "word/_rels/document.xml.rels": (
            f'{_HEAD}<Relationships xmlns="{_PKG_RELS}">'
            f'<Relationship Id="rId1" Type="{_REL}styles" Target="styles.xml"/>'
            f'<Relationship Id="rId2" Type="{_REL}settings" Target="settings.xml"/>{links.rels()}</Relationships>'),
        "word/document.xml": doc,
        "word/styles.xml": styles,
        "word/settings.xml": settings,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data.encode("utf-8"))
    return buf.getvalue()
