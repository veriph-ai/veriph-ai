"""Document intake: a filed PDF or a Word .docx becomes the text `check` reads, with hashes of both.

PDF intake uses poppler 26.09.0 installed separately and never bundled. Word intake reads the
.docx with the standard library (`beacon.docx_text`): no other program, on every platform. Both
are the `beacon-verify intake` subcommand.

Intake creates no new checking ability. It turns a filed PDF into the same kind of text the
corpus measurements were taken on, records what it did, and hands the text to `check`. That text
is the corpus path without its per-document repairs: `pdftotext -q` (no `-layout`), then the
corpus clean-up ported verbatim in `corpus_text` (the earlier `-layout` premise was withdrawn).

Fails closed. Each of these refuses, writes no text, and never reaches `check`:
  - the file is neither a PDF nor a Word .docx (exit EXIT_NO_INTAKE: no intake is built for that
    type yet; the message is for the operator only, and the file is held, not returned);
  - a .docx that `docx_text` refuses: malformed, encrypted, over a size bound, holding a DOCTYPE
    or ENTITY declaration, macro-enabled, a template, Strict Open XML, or with no text read;
  - the file is encrypted, malformed, too large, or poppler times out or hits a sandbox limit;
  - most pages carry fewer than SCAN_MIN_CHARS text characters (a scan with no text layer);
  - the converter is not the pinned version, or is not configured.
A refusal is never "clean" and never an empty check.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from beacon import corpus_text, docx_text, hidden_text, pdf_sandbox as S, text_layer

#: The converter, pinned. Changing it is a re-measurement event.
PINNED_POPPLER_VERSION = "26.09.0"
#: The corpus invocation (`pdftotext -q <pdf> -`).
#: NOT `-layout`: that was a different corpus, which no figure was measured on.
CONVERTER_ARGS = ("-q",)
#: A page with fewer non-whitespace characters than this counts as having no text layer.
#: PROVISIONAL: N is fixed from synthetic fixtures before the dev draw is opened,
#: and recorded with its commit. Not to be tuned on the dev draw.
SCAN_MIN_CHARS = 20
MAX_INPUT_B = 536_870_912  # 512 MiB
#: The hidden-text notice on intake. Off in release 1 (the owner's ruling, 2026-11-27).
HIDDEN_TEXT_NOTICE = False
#: The notice row when the switch is off; the record and the summary print its text.
HIDDEN_TEXT_NOTICE_OFF = {"state": "off", "text": "Hidden-text notice: not run. It is not in release 1.",
                          "detail": None}

#: Distinct from check's codes (0, 1, 3, 4, 5) and the usage code (2).
EXIT_REFUSED = 6
EXIT_NO_INTAKE = 7

TEXT_NAME = "text.txt"
RECORD_NAME = "intake.json"


class Refused(Exception):
    def __init__(self, reason: str, code: int = EXIT_REFUSED):
        super().__init__(reason)
        self.reason = reason
        self.code = code


OLE = "OLE container (DOC or other)"
#: The stream a password-protected Office file keeps its encrypted package in, as the container's
#: directory writes its name (UTF-16LE). Word saves a password-protected .docx as an OLE container
#: holding this stream and EncryptionInfo, not as a zip.
ENCRYPTED_PACKAGE = "EncryptedPackage".encode("utf-16-le")


def _encrypted_office(src: Path, size: int) -> bool:
    """Whether an OLE container holds an encrypted Office package. Read only within the input
    bound; a larger file is not looked into and gets the general message."""
    if size > MAX_INPUT_B:
        return False
    with open(src, "rb") as fh:
        return ENCRYPTED_PACKAGE in fh.read()


def sniff(head: bytes) -> str:
    """What the first bytes say the file is. 'pdf' has an intake, and a zip container is read as a
    Word .docx when it is one (docx_text decides)."""
    if b"%PDF-" in head[:1024]:
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        return "zip container (DOCX, ODT or other)"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return OLE
    if head.startswith(b"{\\rtf"):
        return "RTF"
    return "unrecognised"


def page_char_counts(text: str, pages: int) -> list[int]:
    """Non-whitespace characters per page. pdftotext ends every page with a form feed."""
    parts = text.split("\f")
    if parts and parts[-1].strip() == "":
        parts = parts[:-1]
    if len(parts) != pages:
        raise Refused(f"instrument: pdftotext gave {len(parts)} pages, pdfinfo {pages}")
    return [sum(1 for c in p if not c.isspace()) for p in parts]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def converter_provenance() -> dict:
    version = S.poppler_version()
    if version.split()[-1] != PINNED_POPPLER_VERSION:
        raise Refused(f"converter is '{version}', not the pinned poppler {PINNED_POPPLER_VERSION}")
    return {
        "name": "pdftotext",
        "version": version,
        "args": list(CONVERTER_ARGS),
        "binaries_sha256": {n: S.file_sha256(S.tool(n)) for n in S.TOOLS},
        "sandbox_profile_sha256": S.profile_template_sha256(),
    }


def convert(pdf: Path) -> tuple[bytes, dict]:
    """Run the pinned converter on a PDF in the sandbox. Returns (text bytes, facts). Raises Refused."""
    try:
        provenance = converter_provenance()
        with S.workdir() as td:
            staged = S.stage(str(pdf), td)
            info = S.pdfinfo_text(staged, td)
            if S.encrypted_from_info(info):
                raise Refused("the PDF is encrypted")
            geo = S.geometry_from_info(info)
            S.check_pixel_budget([(w, h) for w, h, _ in geo], hidden_text.DPI)
            raw = S.tool_output("pdftotext", list(CONVERTER_ARGS), staged, "out.txt", td)
    except S.InstrumentError as e:
        raise Refused(f"instrument: {e}") from None
    return raw, {"converter": provenance, "pages": len(geo)}


def write_record(out: Path, record: dict) -> None:
    from beacon.private_files import open_private

    with open_private(out / RECORD_NAME, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(record, indent=1, sort_keys=True) + "\n")


def prepare_out(out: Path) -> None:
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise Refused(f"output directory {out} exists and is not empty; intake never overwrites", code=2)
    from beacon.private_files import make_dirs

    make_dirs(out)


def run_intake(src: Path, out: Path) -> tuple[Path | None, dict]:
    """Intake one file into out/. Returns (text path or None, record). Never raises Refused:
    a refusal is returned as a record with state 'refused' and its exit code."""
    record: dict = {
        "intake_format": 3,
        "spec": "document intake, 2026-10-12",
        "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "original": {"name": src.name},
    }
    try:
        size = src.stat().st_size
        record["original"]["bytes"] = size
        record["original"]["sha256"] = S.file_sha256(str(src))
        with open(src, "rb") as fh:
            kind = sniff(fh.read(1024))
        record["original"]["detected_type"] = kind
        if kind.startswith("zip container"):
            if size > MAX_INPUT_B:
                raise Refused(f"the file is {size} bytes, over the {MAX_INPUT_B} byte bound")
            try:
                doc = docx_text.read_docx(src)
            except docx_text.NotWord as e:
                raise Refused(f"no intake is built for this file type ({kind}: {e.reason}); nothing was checked",
                              code=EXIT_NO_INTAKE) from None
            except docx_text.Refused as e:
                raise Refused(e.reason) from None
            record["original"]["detected_type"] = "docx"
            return _docx_converted(doc, out, record)
        if kind == OLE and _encrypted_office(src, size):
            record["original"]["detected_type"] = "encrypted Office file"
            raise Refused("the file is password-protected (encrypted), so it cannot be read; open it in Word, "
                          "save an unprotected copy as a .docx, and run intake on that copy; nothing was checked")
        if kind != "pdf":
            raise Refused(f"no intake is built for this file type ({kind}); nothing was checked", code=EXIT_NO_INTAKE)
        if size > MAX_INPUT_B:
            raise Refused(f"the file is {size} bytes, over the {MAX_INPUT_B} byte bound")
        raw, facts = convert(src)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as e:
            raise Refused(f"instrument: converter output is not UTF-8 ({e.reason})") from None
        # The scan rule reads the converter's own output: it is a fact about the text layer.
        counts = page_char_counts(text, facts["pages"])
        low = sum(1 for c in counts if c < SCAN_MIN_CHARS)
        if low * 2 > len(counts):
            raise Refused(f"{low} of {len(counts)} pages carry fewer than {SCAN_MIN_CHARS} text characters "
                          "(a scan with no text layer?); there is no OCR step")
    except Refused as e:
        record.update(state="refused", reason=e.reason, exit_code=e.code)
        return None, record

    # The corpus path read pdftotext through subprocess(text=True), whose universal newlines turn
    # CR LF and CR into LF BEFORE clean_text runs. Do the same, so the clean-up sees the same string.
    # Intake runs the amended copy, which keeps a statute or reporter volume the port deletes; on
    # every other page its text is the port's.
    cleaned = corpus_text.clean_intake_text(text.replace("\r\n", "\n").replace("\r", "\n")).encode("utf-8")
    text_path = out / TEXT_NAME
    from beacon.private_files import open_private

    with open_private(text_path, "wb") as fh:
        fh.write(cleaned)
    # What `check` actually reads: Path.read_text translates newlines. This string's hash is the
    # audit chain's content_digest; the file's byte hash differs only if the text held a CR.
    checked = text_path.read_text(encoding="utf-8")
    record.update(
        state="converted",
        converter=facts["converter"],
        pages=facts["pages"],
        page_text_chars=counts,
        scan_min_chars=SCAN_MIN_CHARS,
        cleaning={"name": corpus_text.INTAKE_CLEANING_NAME, "port": "beacon.corpus_text",
                  "source_sha256": corpus_text.SOURCE_SHA256, "amendment": corpus_text.INTAKE_AMENDMENT},
        text={"file": TEXT_NAME, "converter_output_sha256": _sha(raw), "bytes_sha256": _sha(cleaned),
              "checked_sha256": _sha(checked.encode("utf-8")),
              "content_digest": "sha256:" + _sha(checked.encode("utf-8"))},
        hidden_text_notice=(hidden_text.notice_row(str(src)) if HIDDEN_TEXT_NOTICE
                            else dict(HIDDEN_TEXT_NOTICE_OFF)),
        # A LABEL, never a refusal: check still runs.
        text_layer=text_layer.assess(str(src), checked),
    )
    return text_path, record


def _docx_converted(doc: docx_text.DocxText, out: Path, record: dict) -> tuple[Path, dict]:
    """Write a .docx's text for `check`, and the record. No clean-up runs: the corpus clean-up strips
    pleading-paper line numbers from PDF pages, and a Word file's text carries none."""
    from beacon.private_files import open_private

    text_path = out / TEXT_NAME
    with open_private(text_path, "wb") as fh:
        fh.write(doc.text.encode("utf-8"))
    checked = text_path.read_text(encoding="utf-8")
    if checked != doc.text:
        # The map's offsets are into doc.text; `check` reads `checked`. If they differ, the map
        # would point at the wrong text, so the text is removed and the file is refused.
        text_path.unlink()
        raise Refused("instrument: the text read back differs from the text written, so the paragraph map would be wrong")
    lines = docx_text.label_lines(doc.counts)
    record.update(
        state="converted",
        spec="Word intake, 2026-12-05",
        converter={"name": "docx_text", "version": f"docx_text {docx_text.VERSION}", "args": [],
                   "library": "Python standard library (zipfile, xml.etree)"},
        paragraphs=doc.paragraphs,
        footnotes=doc.footnotes,
        endnotes=doc.endnotes,
        cleaning={"name": "none", "reason": "a Word file's text has no pleading-paper line numbers"},
        text={"file": TEXT_NAME, "bytes_sha256": _sha(doc.text.encode("utf-8")),
              "checked_sha256": _sha(checked.encode("utf-8")),
              "content_digest": "sha256:" + _sha(checked.encode("utf-8"))},
        # Offsets are into the checked text: text[start:end] is that passage.
        paragraph_map=doc.map,
        docx={"state": "labelled" if lines else "not_labelled", "lines": lines,
              "counts": dict(vars(doc.counts))},
    )
    return text_path, record


def summary_lines(record: dict) -> list[str]:
    """The lines intake prints before check's output."""
    o = record["original"]
    lines = [f"INTAKE: {o['name']}  sha256 {o.get('sha256', '?')}"]
    if record["state"] == "refused":
        lines.append(f"        REFUSED: {record['reason']}")
        return lines
    if o.get("detected_type") == "docx":
        c = record["converter"]
        lines.append(f"        text sha256 {record['text']['checked_sha256']}  ({c['version']}, {c['library']}, "
                     f"{record['paragraphs']} paragraphs, {record['footnotes']} footnotes, "
                     f"{record['endnotes']} endnotes)")
        lines.extend(f"        {line}" for line in record["docx"]["lines"])
        return lines
    c = record["converter"]
    lines.append(f"        text sha256 {record['text']['checked_sha256']}  "
                 f"({c['version']}, {' '.join(c['args'])}, then {record['cleaning']['name']}, {record['pages']} pages)")
    lines.append(f"        {record['hidden_text_notice']['text']}")
    lines.extend(f"        {line}" for line in record["text_layer"]["lines"])
    return lines

