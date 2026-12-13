# Draft in Mike, check with veriph.ai before you file

Mike's Word add-in helps you write. veriph.ai checks what you wrote: each case citation exists and matches its case, the quotations say what the opinion says, and the cited years match the record when it can read them. The two meet in the .docx file, so the handoff takes one command.

## 1. Finish the draft in Mike

Mike applies its suggested revisions as tracked changes. Accept or reject each one, in Mike's pane or with Word's Review tools, until the document has no tracked changes left. Then save it as a normal Word document (.docx).

This step matters. veriph.ai reads every tracked change as accepted. A suggestion you meant to reject would be checked as if it were in the brief.

## 2. Check the file

In a terminal:

```sh
veriph-ai intake brief.docx --out checked --annotate
```

veriph.ai leaves your file unchanged and writes two new ones in `checked/`:

- **`brief.annotated.docx`:** a copy of your brief with a comment on each citation, quotation and statute it found. Each comment gives the item's number and status, and its words are highlighted in the status color: red for FLAGGED, yellow for MISMATCH and FOR REVIEW, green for VERIFIED, light gray for items it could not check.
- **`brief.veriph-report.docx`:** the full report. It lists each item by the same number, with its words, where it is in the brief, what was checked, and the case it was checked against.

To see only the items that need you, add `--comment-on flagged,mismatch,for-review`.

## 3. Fix the original, then file the original

Read the flagged items in the copy and fix them in your own document, in Word or back in Mike. File the original, never the annotated copy. Run the check again after a substantial edit.

## What to know

- **Lookups.** With lookups on, veriph.ai sends CourtListener the citations it looks up and, if you ask for the adverse-authority search, its search queries. Your brief goes to no model unless you turn on a cloud model yourself. With a local store, citation lookups stay on your machine (see [local-store.md](local-store.md)).
- **What is not read.** Text boxes, comments (Mike's or anyone's) and text marked hidden are not checked, and the result says how many it found. Headers, footers and equations are not read.
- **Holdings are not judged.** veriph.ai checks that a citation and a quotation are right, not that the case says what your argument needs it to say.
