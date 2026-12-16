"""The Word report prints a finding's text as the finding gives it: the internal name is never
rewritten inside text the product did not write.

Published 1.2.0 rewrote every "Beacon" in a finding's summary and basis for the Word report,
so a case named Beacon and the source's own words were changed: "matched veriph.ai Theatres,
Inc. v. Westover", "...This tool Theatres requires a jury trial". A finding's text carries
case names, citations and quoted source text, so no pattern can tell which "Beacon" is the
product's. The product's own messages do not say Beacon at all; the controls at the end run
the whole command and hold that the name reaches no terminal line, report or comment.
All names and texts here are made up, except the case name Beacon Theatres, Inc. v. Westover.
"""

from __future__ import annotations

import bz2
import json
import re
import zipfile

from beacon import cli
from beacon import docx_report as R
from beacon.groundtruth.local_store import LocalOpinionStore, snapshot_manifest
from test_docx_intake import P, R as RUN, docx
from test_store_build import isolated  # noqa: F401  (fixture)

NAME = re.compile(r"\bBeacon\b")


def test_case_names_are_kept():
    for name in ("Beacon Theatres, Inc. v. Westover", "Smith v. City of Beacon", "Ex parte Beacon",
                 "Beacon et al. v. Harbor Corp.", "In Re Beacon",
                 "Beacon vs. Harbor Corp.", "Beacon, 359 U.S. at 510", "(Beacon)", "Beacon at 508"):
        s = f"Citation 118 F.3d 44 matched {name} (1st Cir. 1997)."
        assert name in R.plain(s), (name, R.plain(s))


def test_quotations_are_kept():
    for q in ("\u2018Beacon was the only witness\u2019", "'Beacon was the only witness'",
              "\"The court held that \"Beacon was lit\" on remand\"",
              "\u201cShe called it \u201cthe lamp,\u201d and Beacon was extinguished.\u201d",
              "\u2026Beacon was lit.\u201d"):
        s = f"Quotation {q} not found in 359 U.S. 500."
        assert "Beacon was" in R.plain(s), (q, R.plain(s))


def test_a_case_name_at_a_sentence_start_is_kept():
    for s in ("Beacon is cited as 1960; the decision is from 1959.",
              "Beacon, 359 U.S. 500, is cited as 1960; the decision is from 1959.",
              "Beacon Theatres, Inc. v. Westover is cited as 1960; the decision is from 1959."):
        assert R.plain(s).startswith("Beacon"), R.plain(s)


def test_an_all_caps_name_is_not_renamed():
    """The rename never matched capitals; this pins it."""
    out = R.plain("Matched BEACON THEATRES, INC. v. WESTOVER (1959).")
    assert "veriph.ai" not in out and "This tool" not in out, out


def test_the_product_name_at_a_sentence_start_is_printed_as_written():
    """Since 1.2.1 the report prints a finding's text as written (decisions 33be67c81)."""
    s = "veriph.ai detects text. veriph.ai's checks run."
    assert R.plain(s) == s


# ── controls: the product's own messages never carry the internal name ──────

BRIEF = docx(
    P(RUN("The rule is settled. See Alder v. Birch, 512 F.3d 101 (9th Cir. 2008), holding that "),
      RUN('"a promise in writing binds the party who signs it."'))
    + P(RUN("The same rule appears in Orton v. Pell, 77 F.4th 102 (2d Cir. 2023)."))
    + P(RUN("The statute reaches it. 42 U.S.C. \u00a7 1983."))
)


def _store(path):
    """A made-up store in which 512 F.3d 101 resolves and holds the quotation, so the run takes
    the found and verified paths as well as the not-checked ones."""
    d = path.parent
    d.mkdir(parents=True, exist_ok=True)

    def bz(name, text):
        f = d / name
        with bz2.open(f, "wt", encoding="utf-8", newline="") as h:
            h.write(text)
        return f

    st = LocalOpinionStore(path)
    st.load_clusters(bz("c.csv.bz2", "id,date_created,date_modified,date_filed,case_name_short,case_name,"
                                     "citation_count,precedential_status\n"
                                     "10,x,x,2008-03-01,Alder,Alder v. Birch,40,Published\n"))
    st.load_opinions(bz("o.csv.bz2", "id,type,plain_text,html,cluster_id\n"
                                     "100,020lead,\"Made-up text. A promise in writing binds the party who signs it. "
                                     "More made-up text.\",,10\n"))
    st._db.execute("INSERT INTO citation_map (norm_cite, cluster_id) VALUES ('512 f3d 101', 10)")
    st._db.commit()
    st._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    st._db.execute("PRAGMA journal_mode=DELETE")
    st.close()
    for f in ("c.csv.bz2", "o.csv.bz2"):
        (d / f).unlink()
    snapshot_manifest(path, recompute=True)


def _words(path, part):
    with zipfile.ZipFile(path) as z:
        return re.sub(r"<[^>]+>", " ", z.read(part).decode("utf-8"))


def _run(tmp_path, capsys):
    src = tmp_path / "brief.docx"
    src.write_bytes(BRIEF)
    out = tmp_path / "out"
    cli.main(["intake", str(src), "--out", str(out), "--annotate"])
    term = capsys.readouterr()
    report = _words(out / "brief.veriph-report.docx", "word/document.xml")
    comments = _words(out / "brief.annotated.docx", "word/comments.xml")
    return {"terminal": term.out + term.err, "report": report, "comments": comments}


def _hits(outputs):
    return {k: NAME.findall(v) for k, v in outputs.items() if NAME.search(v)}


def test_control_the_check_below_can_fail(isolated, tmp_path, capsys, monkeypatch):  # noqa: F811
    """Planted in one of the report's own templates, the name is found; so a zero below is not
    a check that could not match."""
    monkeypatch.setattr(R, "T_BASIS", "Basis (Beacon): {basis}")
    assert "report" in _hits(_run(tmp_path, capsys))


def test_no_product_message_carries_the_internal_name_with_lookups_off(isolated, tmp_path, capsys):  # noqa: F811
    outputs = _run(tmp_path, capsys)
    assert "512 F.3d 101" in outputs["report"] and outputs["comments"].strip()
    assert _hits(outputs) == {}


def test_no_product_message_carries_the_internal_name_when_a_case_resolves(isolated, tmp_path, capsys, monkeypatch):  # noqa: F811
    store = tmp_path / "store" / "beacon.sqlite"
    _store(store)
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(store))
    outputs = _run(tmp_path, capsys)
    assert "matched Alder v. Birch" in outputs["report"] and "Quotation confirmed" in outputs["report"],         "the store was not used"
    assert _hits(outputs) == {}
