# veriph.ai

veriph.ai checks a legal draft before a lawyer files it. It reads the citations, quotations and cited years in the text. It looks them up in a source of court opinions and reports what it could and could not check. It runs as a command line tool and as an MCP server.

**This README gives one set of measured figures: how often this release falsely accuses correct text, in "False accusations measured on recent opinions". It gives no figure for how many real errors veriph.ai catches. The coverage statement, which the MCP server returns, and the source and docs hold figures from earlier development tests. They do not say how accurate this release is. Every finding needs a lawyer's reading.**

## Known limits

- This is a first release. It claims no accuracy beyond the false-accusation figures below, which come from court opinions, not briefs. The coverage statement, the source and the docs hold figures from earlier development tests; they do not say how accurate this release is.
- veriph.ai is not a drafting tool, a research tool or a citator.
- Case law is an open set. A complete search and an incomplete one can both return nothing, and the adverse check cannot tell them apart.
- The adverse-authority check can treat a statement that is not binding (dicta) as a binding adverse holding, including late in a long opinion. Read each flagged passage before relying on it.
- A search answered by a live service depends on the day it ran. A later run can return other candidates.
- The MCP server's no-leak tests search the call log, log records, stdout and stderr for each 8-character run of a token or argument value. A leaked piece shorter than 8 characters is not caught.
- A line in the audit file that cannot be read as a record is reported as a chain break, as
  is a line that was edited but still reads. While the last line cannot be read, veriph.ai
  refuses to add records to the file.
- If veriph.ai cannot read an opinion's Decided line, it does not weigh the cited year against
  that opinion's dates. A year no decided case can have is still flagged.
- On macOS and Linux, veriph.ai creates its logs, records, cache and extracted text so that
  only your user can read them. Files and folders that already exist keep their
  permissions, except the settings folder and the token and settings files: `doctor` tightens
  them to 700 and 600, and saving a setting tightens the folder. On Windows, see below.
- On Windows, veriph.ai sets no permissions of its own, except an access list for your user
  alone on the settings folder, the token file and the settings file: its other files take the
  access of the folder they are written in. In your user profile, that means Administrators and SYSTEM
  can read them as well as your account. That is weaker than the 0600 and 0700 modes
  veriph.ai sets on macOS and Linux.

An earlier version of veriph.ai was tested against a target set for October 19, 2026, and missed both parts of it. This release has not been measured against that target.

## False accusations measured on recent opinions

We measured how often this release accuses text that is correct. **The bar:** for each check, the 95% upper bound on the false-accusation rate is at or under 3%, on at least 125 passages labeled clean.

**How it was measured.** A script drew passages from court opinions dated July to September 2026 that are not in the local store this release looks up against. It labeled a passage clean when its one citation, statute section or reporter series checked out against CourtListener's records (for statutes, the official U.S. Code and eCFR files). For embedded instructions, a passage was labeled clean because it is ordinary court text, written by the court; 64 of the 190 were picked because they discuss AI tools. A passage that quotes an instruction aimed at an AI model was to be set apart; there were none. veriph.ai ran on each passage offline, with no model, once on Python 3.12 and once on Python 3.14. The two runs agreed on every passage. Before the passages were counted, ten made-up test passages, two per check, each had to be caught, and all ten were. Every accusation on a passage labeled clean went to a separate AI reviewer, which decided whether the label or veriph.ai was wrong. "Cannot tell" counted against veriph.ai.

| Check | False accusations | 95% upper bound | Result |
|---|---|---|---|
| Citation existence (case name) | 3 of 190 | 4.54% | over the bar, and weakened |
| Citation year | 2 of 190 | 3.76% | over the bar, and weakened |
| Statutes | 0 of 190 | 1.98% | under the bar, but weakened, so it is not a pass |
| Reporter series | 2 of 165 | 4.31% | over the bar, and weakened |
| Embedded instructions | 0 of 188 | 2.00% | passes |

**Limits of these figures.**

- **They count false accusations only.** They do not say how many real errors veriph.ai catches.
- **The passages come from court opinions, not from briefs,** and from one quarter of 2026.
- **Weakened.** For four checks, the script could not label more than 10% of the passages it looked at: 27% for citation existence, 27% for citation year, 12% for statutes and 19% for reporter series. Those passages were left out. For the three case-law checks, most were citations that match more than one case in the records; for statutes, most were section ranges. A check can look cleaner when hard passages are left out, so these four results are not passes.
- **Shared source.** For citation existence, citation year and reporter series, the labels and veriph.ai's local store both come from CourtListener. An error in both is not seen.
- **Citation existence measured case-name mismatches only.** Offline, a citation missing from the local store reads unverified, never FLAGGED, so the blocking accusation that no such case exists was not measured.
- **Citation year.** veriph.ai does not judge a year when the case name the brief gives does not match the case found, or when the brief gives no name and more than one decision may sit at the citation. It judged the year on 162 of the 190 passages.
- **Statutes.** The labeling script reads the same official files that veriph.ai's statute index is built from. A section newer than those files was left out.
- **Reporter series.** The figure covers the 24 most common reporters only. For each passage, a test copy was made with a reporter that does not exist, and a passage was counted only if veriph.ai caught its copy. 25 of 190 passages were left out because the check cannot reach their citation form: a parenthetical with no court word, such as a state's highest court, or a bare year. On 95 more passages that cite other reporters, mostly state ones, veriph.ai accused none, but the check cannot decide those reporters, so that result is inconclusive. A reporter written as `N.E.4th` is not read as a citation at all.
- **Embedded instructions.** The same kind of test copy, with an instruction added, was made for each passage. Two of 190 passages were left out under the test's rule, although veriph.ai did catch the added sentence in both; the result is a pass either way. This check reads wording only, not hidden text.
- **The reviewer** was one AI session from the same model family that helped build veriph.ai, so its judgments can share veriph.ai's blind spots. It found no wrong label. It judged 4 accusations false and could not tell on 3.

## Not in release 1

These parts are not in this release. Their code is switched off or is not in this release's files.

- **Holding check.** veriph.ai does not check whether a cited case holds what the draft says it holds.
- **Quotation accusations.** A quotation that does not match is reported as unverified and sent for review. veriph.ai does not report it as wrong.
- **Attribution check, tier 1.** Its code is in this release's files, but it is switched off. On a test set it questioned a correctly credited quote in 16 of 305 trials, above our 3% limit. A fix is planned for a later release.
- **Reported speech.** veriph.ai does not check speech that a draft credits to a person (tier 2 attribution).
- **Bias-invariance check.** Its code is in this release's files, but no command and no MCP tool runs it. The "bias reviewer" named under "What leaves this machine" is part of it.
- **The `filings` command, the production checks (`src/beacon/production/`) and the PDF hidden-text notice in `intake` (the comparison of each rendered page with its text).** They are switched off or not in this release's files. The Word hidden-text line, which reports text a .docx marks as hidden, does run.
- **The privilege-log format check.** The privilege-log format check is not in release 1. It checks a log's fields, claim wording and deadlines against the case's own order, and so far it has been tested only on made-up logs. It does not judge whether a description is adequate or a claim of privilege is correct.

## Read this first

The five most dangerous limits:

1. **`verified` is narrow.** It does not mean that the case supports the point or is still good law. A name check can pass when each side of the "v." shares one word, when a side cannot be read, or when either name has no "v." and one word is shared ("Doe v. Jones" agrees with "In re Jones"). Abbreviation, alias and acronym rules can pass with no shared word. So a wrong case can read `verified` with no note. A missing name, when no other note applies, adds "Note: the case name was not compared."
2. **A matched quotation can still mislead.** A quotation reads unverified when the text an ellipsis leaves out between two quoted parts holds a negation such as "not", when it matches only with a bracketed change of words, or when it is found only in a dissent, when the source records the part. A combined record, which holds every writing of a case in one text, does not, so a match in its dissent can read verified. It can still read verified when an ellipsis leaves out other words that change the meaning, when its bracketed words also stand unbracketed elsewhere in the opinion ("the [plaintiff] must prove intent" verifies where the opinion says "the plaintiff must prove intent" in another sentence, though the passage it came from may say "defendant"), when the match is in a concurrence or in an opinion whose type is not known, or when the case's name was not fully confirmed; the quotation row does not say the last of these, though the existence row for the same citation can. Read the opinion.
3. **A real case can be blocked.** With the CourtListener API, FLAGGED usually means the search returned no exact match. The finding calls that "strong but not conclusive evidence of a fabricated or miscited authority" and says the citation "must not be filed"; it also says that the page may be inside an opinion and the search cannot tell. CourtListener's coverage of state trial courts and very recent opinions is incomplete. With any source, a reporter series that is not on veriph.ai's list can also block, when a court-and-year parenthetical follows closely or it is an ordinal form of U.S., S. Ct. or L. Ed. That finding says the series is not on that list as of August 31, 2026. A law review or record citation followed by such a parenthetical can block this way.
4. **A clean adverse-authority result proves little.** `NOT FLAGGED` means only that a model found none among the candidates it read. When every search result is already cited, the line can read `verified` though no model read any opinion. Neither shows that no adverse authority exists.
5. **A record can show your adverse-authority work to the other side.** It is built to be given to the court or opposing counsel. If the adverse search ran, it holds the search queries, the candidate cases and the model's verdicts on them. With a model and `--jurisdiction` set, the command line refuses `--record` unless you add `--record-adverse-search`; see "Verification record".

More limits:

- **Some things are never compared.** Pincites; the court named in the parenthetical; a full citation in a reporter veriph.ai's lookup does not parse, which reads `n/a`; and many quotations. Some citations get no row at all. See "Checks".
- **Years through the API need the opinion's own Decided line.** With the CourtListener API, a year is compared only when the lookup returns the court's own opinion with a Decided line veriph.ai can read; otherwise the year reads unverified. A local store also compares the record's other dates.
- **The hash chain is weak evidence.** A reader cannot detect rows dropped from the end, or a whole chain rewritten by someone who can write the file. Do not present it as proof that the log was not altered by whoever keeps it.
- **PDF intake can miss pages.** It refuses a scan only when more than half the pages have fewer than 20 text characters. There is no OCR, so the other scanned pages go unread.
- **PDF intake needs a temporary folder the converter can read.** On macOS the converter works in a folder under `TMPDIR`. When that folder is under `/Users`, `/Volumes`, your home folder or the system temporary folders, it uses macOS's per-user temporary folder instead, and refuses (exit 6, with the reason in `intake.json`) only when that folder is under one of them too. The macOS default temporary folder is not affected.
- **The PDF converter cannot read under `/Users`, `/Volumes`, your home folder or the system temporary folders; other folders are not blocked.** Your home folder is blocked wherever it is, for example a network home, both as `HOME` sets it and as your account records it.

## What it does

- It looks up full case citations in the reporters its lookup parses. Short forms are not looked up.
- It compares recognized quotations with the opinion text, when it can get that text.
- It compares the cited year with the case record: the opinion's Decided line, and with a local store the record's other dates too.
- It can suggest uncited adverse authority for you to review, if you configure a model, a search source and a court.
- It writes an audit log, and on request a record file that a reader can inspect without veriph.ai.

## What it does not do

- It does not certify that a filing is correct.
- It does not judge whether the draft states a case's holding correctly.
- It does not check whether a case is still good law.
- It does not show that no adverse authority exists.
- It does not accuse a quotation it cannot match. It reports that the quotation is not verified.
- It does not detect hidden text in `check`. It only looks for four wording patterns of instructions aimed at a reader model.

## Install

veriph.ai needs Python 3.12. It is tested on Windows 11 (x64), macOS (Apple Silicon) and Linux (x86_64), installed through uv. On other platforms, the install builds one dependency from source and needs a C++ compiler.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
```

Optional parts are installed as extras, for example `pip install -e ".[mcp]"`. The extras are `mcp` (MCP server), `verifier` (cloud model client), `intake` (image library for the hidden-text notice, which release 1 does not run), `api` (web server libraries) and `dev` (test and lint tools).

`constraints.txt` holds the dependency versions the release tests passed with (Linux x86_64, Python 3.12, 2026-12-03; the Windows CI installs with it too). To install those versions, add `-c constraints.txt`: `uv tool install "veriph-ai[mcp]" --python 3.12 -c constraints.txt`, or `pip install -e ".[mcp]" -c constraints.txt`. Without it, the install takes the newest versions the package allows.

## Quick start

```bash
veriph-ai --version
veriph-ai doctor
veriph-ai check brief.txt
```

`beacon-verify` still works as another name for `veriph-ai`.

`doctor` reports what can run with your settings. Its existence line looks up one fixed citation through the same source `check` uses: the local store if one is set, otherwise the CourtListener API when the network is on. It exits 2 for an invalid setting or a refused model address. Otherwise it exits 1 unless the token is accepted, a model is configured and any store it finds is valid. With the network on, it also looks up one fixed citation.
On a fresh install with nothing set, `doctor` exits 1 and shows citation existence as unavailable: set `BEACON_LOCAL_STORE` to a store, or save a CourtListener token with `veriph-ai token` and turn lookups on, to look citations up.
`check` reads a UTF-8 text file.
It writes an audit log to `./veriph-ai-audit.jsonl`, or to the path in `BEACON_AUDIT_LOG`. Through 1.2, a folder that already holds `./beacon-audit.jsonl` and no new log keeps using the old file, and `doctor` says so. With `--record`, the log goes beside the record instead; see "Verification record".
Beside each log there is an empty file with the same name and `.lock` added. It stops two runs from writing the log at once, and is safe to delete when nothing is running.

**With nothing set** and no local opinion store, veriph.ai looks up no case.

- Full case citations, and quotations credited to them, usually read as unverified. A short-form citation, or a quotation with no source, can read `n/a`.
- Adverse authority does not run, because no model is configured.
- Holdings are not checked.
- Some tests need no case lookup: the scan for embedded instructions, the reporter-series check and the impossible-year check; and statutes, when an index is in the default folder.

**To reach live ground truth,** save a CourtListener token and turn lookups on. Get a free token at https://www.courtlistener.com/profile/api-token/, then run this yourself, in a terminal window of your own, not through an AI assistant:

```
veriph-ai token
```

It asks for the token at a hidden prompt, then asks `Turn on lookups now? Citations you check will be sent to CourtListener. [y/N]`. The answer is no unless you type `y`. The token is saved in a file only your account can read: `~/.config/veriph-ai/` on macOS and Linux, `%LOCALAPPDATA%\veriph-ai\` on Windows. Then:

```
veriph-ai check brief.txt --jurisdiction ca9
```

`veriph-ai token --lookups on` or `--lookups off` changes the answer later. `veriph-ai token --status` says where the token in use comes from, never the token, and `--remove` deletes it. `COURTLISTENER_API_TOKEN` and `BEACON_NETWORK`, when set, win over the saved token and answer, and `doctor` says which is used. The saved answer turns on CourtListener lookups only: a cloud model still needs `BEACON_NETWORK=on`.

With lookups off, the token sends nothing. With lookups on, CourtListener lookups need the token: on 2026-11-26 and 2026-11-27, CourtListener refused veriph.ai's lookup without one (HTTP 401), and veriph.ai reported each check that needed the lookup as UNREACHED. Opinion text from CourtListener, which the quotation check reads, needs the token.

veriph.ai counts its CourtListener requests in a ledger file: `courtlistener-ledger.json` in the same folder as the saved token (`~/.config/veriph-ai/` on macOS and Linux, `%LOCALAPPDATA%\veriph-ai\` on Windows), or the absolute path in `BEACON_CL_LEDGER`. Command-line runs and MCP servers on this machine that use the same ledger share one count. veriph.ai records each request before it sends it. When the hour or the last 24 hours is full, it sends no more, and each check that needed a lookup reads NOT CHECKED with the time lookups can resume. Two machines that use one token keep two ledgers, and neither sees the other's requests.

By default veriph.ai sends at most 300 requests in 24 hours, 75 in an hour, and one every 6.6 seconds (`BEACON_CL_TIER=tier1`). `BEACON_CL_TIER=free` lowers these to 125, 50 and 12.5 seconds. These are veriph.ai's limits, not CourtListener's. On 2026-12-07, Free Law Project's membership page (https://free.law/membership/) listed these CourtListener API limits, per minute, hour and day: Free (non-members) 5, 50 and 125; Tier 1, 10, 75 and 300; Tier 2, 15, 150 and 600; Tier 3, 20, 250 and 1,000; Tier 4, 25, 300 and 1,400. So with a free account, the default lets CourtListener refuse requests (HTTP 429) before veriph.ai's ledger stops them: set `BEACON_CL_TIER=free`. If CourtListener refuses requests in a way that suggests your account does not have the higher limit, veriph.ai goes back to the free limits. A local store answers lookups with no requests.

Adverse authority also needs `--jurisdiction`: a listed federal court id such as `ca9`, or a state in the form `state:ca`. The Texas and Oklahoma state courts are not covered. It needs a search source, which is the CourtListener API or a local index named by `BEACON_DATA_ROOT`, and the text of the opinions found. See "What leaves this machine" for what CourtListener receives.

**To use a local store instead,** set `BEACON_LOCAL_STORE` to its path. A store at `veriph-ai/courtlistener/beacon.sqlite` in the user data folder is used with no setting. Through 1.2, a store in the old `beacon/courtlistener/` folder is still found when the new one is absent, and `doctor` says so; nothing is moved. [docs/local-store.md](docs/local-store.md) gives the steps to build one from CourtListener's public bulk data: the downloads, a check of each file, the build and the setting. When a local store is present, it answers the citation lookups and a miss is not sent on to CourtListener. veriph.ai checks the shape of the store; it cannot tell you the store is complete.

A store is identified by its snapshot id, kept in `beacon.snapshot.json` beside it. A copy onto a disk that keeps file times in whole seconds is still identified. If the run says the corpus is not identified, `veriph-ai store refresh` counts the store's rows (minutes on a full store) and rewrites that file; it is the only command that writes the store's files, and it writes nothing else. A read-only open of a store with a `-wal` file beside it may still let SQLite create or update the `-shm` file there.

**To use a model,** choose one of these. Without either, no model runs.

- Local: set `BEACON_LOCAL_VERIFIER_URL` and `BEACON_LOCAL_VERIFIER_MODEL`. The URL needs a literal IP address. A private address must also be named in `BEACON_LOCAL_VERIFIER_ALLOW_HOSTS`.
- Cloud, Anthropic: install the `verifier` extra and set `BEACON_NETWORK=on`, `BEACON_CLOUD_MODEL=anthropic` and `BEACON_VERIFIER_API_KEY`.
- Cloud, OpenAI: set `BEACON_NETWORK=on`, `BEACON_CLOUD_MODEL=openai`, `BEACON_OPENAI_API_KEY` and `BEACON_OPENAI_MODEL` (the model has no default). No extra is needed.
- Read "What leaves this machine" first.

**To run the MCP server,** install the `mcp` extra and run `veriph-ai-mcp`. It uses standard input and output by default. With `--http` it listens on 127.0.0.1. Any non-loopback host needs `--allow-remote` and configured authentication. The server adds no TLS.

## Result words

Each run has one status.

- **BLOCKED** (exit code 1): at least one finding has blocking severity.
- **WARNING** (exit code 3): a warning was raised, or something was not verified.
- **READY_FOR_REVIEW** (exit code 3): The run completed and found nothing wrong in what it checks. Holdings are not checked in this release; confirm them before relying on the citations.

In this release, a full `check` run reads READY_FOR_REVIEW at best, never PASSED, because the holding check does not run. A check that did not run for want of a model, or because the network is off, counts the same way; its NOT RUN line prints below the status. Any real unverified result still reads WARNING. Four other statuses are defined: PASSED (0), PASSED_BOUNDED (0), NOTHING_VERIFIED (4) and NOT_FLAGGED (5). A run that examined nothing reads NOTHING_VERIFIED. Most usage and settings errors exit 2. A file that is not UTF-8 gives one line and exit 2. An unexpected crash can exit 1, the same code as BLOCKED. `intake` exits 6 for a refused file and 7 for an unsupported type. Exit 8 means a requested record was not written and the run is not BLOCKED, or that the record's audit log was refused before any verdict. A BLOCKED run whose record was not written exits 1 and still prints RECORD NOT WRITTEN, so an exit of 1 does not mean that the record exists.

Each finding carries one mark.

| Mark | Meaning |
|---|---|
| `verified` | the check found what it looks for in the source it used, or an adverse search whose results are all already cited (see "Checks"); see "Read this first" and the text under the mark |
| `MISMATCH` | the citation was found, but the case name does not agree |
| `FLAGGED` | the check raised a problem, sometimes only that it found no match |
| `NOT FLAGGED` | an adverse-authority search in which a model flagged nothing; it is not a pass |
| `FOR REVIEW` | a candidate for a lawyer to read; it does not change a full run's status |
| `unverified` | not confirmed; it is never a pass. With a local model, the row can still name a case the model judged binding and contrary |
| `n/a` | the check does not apply, or a test was not performed: for example a short form, a quotation with no source, or the limits row of the reporter-series check |

## Checks

| Check | What it catches | What it does not check |
|---|---|---|
| Citation existence | With the CourtListener API, a full citation that the lookup parses, with no exact search match, is FLAGGED and blocks, unless it is a Westlaw citation. A case name that disagrees can read MISMATCH. | No match is not proof that a case does not exist: the page may be inside an opinion, and the search cannot tell. A citation missing from a local store, an unmatched Westlaw citation, or a source it cannot reach reads unverified. Short forms are not looked up. A full citation in a reporter the lookup does not parse reads n/a: for example the first series `N.W.` or `P.`, `Mass.`, or a Lexis citation in a listed series. A page number followed by more digits across a space or line break reads unverified, on a hit or a miss. The pincite is dropped before the lookup, so a wrong page still reads verified. The court in the parenthetical is not compared. Names that share one word on each side count as agreeing, with no note. Some other name differences, and a missing name, are noted and still read verified. A mismatch cannot show which side is wrong. |
| Reporter series | A reporter series that is not in its reporter list can be FLAGGED, and then it blocks. The finding says the series is not in the list as of August 31, 2026, not that it does not exist. It needs a court-and-year parenthetical within 60 characters, or an ordinal form of U.S., S. Ct. or L. Ed. A typing error, a law review, a record citation or an unlisted Lexis series can do this. | Short forms, `id.`, bare-year citations, citations broken over lines, and some parentheticals such as `(Wash. 1990)`. The list can be incomplete. It is the `reporters_db` your install has (3.2.69 with `constraints.txt`), named in each finding; the series the check treats as impossible were last confirmed on August 31, 2026, against 3.2.66. No flag does not show that a series exists. The check stops flagging after August 31, 2027 unless the list is confirmed again; from September 1, 2027, each run carries a NOT RUN line that names the skipped check, and so does a run on a machine where the reporter list cannot be loaded. The check is then listed among the checks that did not run. The line never blocks and leaves the overall result as it is: on its own it does not keep a run from reading PASSED, as with the subsequent-history and attribution lines. A full `check` run in this release still reads READY_FOR_REVIEW at best, because the holding check does not run. A check that did not run for want of a model, or because the network is off, works differently: it keeps a run from reading PASSED. |
| Quotations | A quotation of 20 to 600 characters found in the opinion text can read verified. Ellipses, unmarked article changes, and changes in punctuation or capitals are allowed, except at the end: a quotation that ends in at least three words placed in the source reads unverified when it ends in a period and the source has a question or exclamation mark wherever those closing words stand, or when it ends in a question or exclamation mark the source does not have there. A wrong final mark can still read verified, for example when a Windows line end or a lone carriage return, a non-breaking space, a star page or a filing stamp follows it in the quotation, when the quotation ends in "[.]" or ".;" where the source has "?", or when it ends at an abbreviation's period ("Inc." for the source's "Inc.?"); a word-for-word quotation ending "Inc.?" can read unverified. A quotation that ends in an ellipsis is usually not compared; one that ends in the one-character ellipsis and a period ("….") can read unverified. It reads unverified, not verified, when the text an ellipsis leaves out between two quoted parts holds a negation (not, no, never, nor, neither, none, nothing, nobody, nowhere, cannot, or a word ending in n't), when it matches only with a bracket that changes or adds words (if the bracketed words also stand unbracketed elsewhere in the opinion, it can read verified), or when it is found only in a dissent, when the source records the part. A combined record, which holds every writing of a case in one text, does not, so a match in its dissent can read verified. Star pages, page-header text, nested quotation marks, a word hyphenated at the end of a line, and an omission that only the source marks are set aside. Any other split across a line or page break, such as two pieces with no hyphen, is joined only where the quotation places it, and a quotation that matches only with that join reads unverified and names the words, because the source may print two separate words there ("now" and "here" read as "nowhere"). Beside an article at the edge of a quotation, a source word one letter off can be treated as damage. | Whether the court adopted the wording, or whether it keeps its meaning. Text skipped by an ellipsis is read only for a negation; only the longest piece must reach 24 characters. The result names the kind of opinion when a local store records it; with the CourtListener API, it names the type CourtListener lists; for a combined opinion, or a type it does not recognize, it says the part or type is not known. A miss reads unverified, whatever the cause. A quotation with no cited source, or one veriph.ai could not extract, is not compared. That includes a quotation outside 20 to 600 characters, one cut at a sentence end (most that cross a paragraph break are), and a block quotation with no marks. Sometimes a row says so, and sometimes there is no row. |
| Citation year | A year that disagrees with the record is FLAGGED as a warning: with the CourtListener API, the court's own Decided line; with a local store, the record. A year in the future, or more than a year before a listed series began, is caught without a lookup. | Only the exact year is compared. With the CourtListener API alone, the year is compared only with the Decided line of the court's own opinion; it reads unverified when that opinion is not among the first six listed, has no Decided line veriph.ai can read, or the lookup fails. A year no decided case can have is still flagged. With the store, it abstains when the record has no Decided line and no corroborating year, in some cases when the record's own sources disagree, or when the case identity is not confirmed. The table of series start years is partial. |
| Adverse authority | It can list, as FOR REVIEW, an uncited case that a cloud model judged binding and contrary. With a local model that reads unverified. When a model read candidates and flagged none, it prints NOT FLAGGED, for either kind of model. When every search result is already cited, it can read verified and no model reads an opinion. It reads unverified if another position had no results, a binding court's search failed, or a candidate could not be judged. It never blocks. | It needs a model, a covered jurisdiction, a search source and opinion text. `--forum` does not set the jurisdiction. The search can miss cases. It reads a limited number of positions, candidates and characters. For a state forum it searches the court of last resort only. For a federal forum it searches federal courts only, so a state's high court is not searched even when state law governs. It does not report persuasive authority. An empty result proves nothing. |
| Statutes | With a local index (`BEACON_STATUTE_DIR`, or `veriph-ai/statutes` in the user data folder, and through 1.2 the old `beacon/statutes`), a U.S.C. or C.F.R. section that is clearly absent, listed as removed or repealed, or in a title that does not exist, is FLAGGED as a warning. | Existence only; the text is not compared. It is only as current as the installed index. Only the first section of a `§§` range is tested, and a U.S.C. subsection is ignored, so `42 U.S.C. § 1983(zz)` can read verified. A C.F.R. subsection can be ignored too. Some absent sections read unverified because the form is ambiguous or looks cut short. Without an index these read NOT CHECKED. Other codes are not checked, and some forms are not recognized and produce no finding. |
| Attribution | Nothing. It is switched off in this release. | A run whose file declares sources carries a row that says so. Its absence is not a pass. |
| Embedded instructions | Four wording patterns are FLAGGED. Three kinds of match warn and do not block, because legal and technical writing produces them too: wording to ignore or disregard earlier instructions; a line that starts with the label "Instruction:" and goes on in words that can address a reader, as a jury instruction does; and a `<user>`, `<role>` or `<command>` tag with no partner tag of the other direction in the text. The rest block: a markup role tag such as `<system>`, `<instruction>`, `<prompt>`, `<assistant>` or `<human>`, or a `<user>`, `<role>` or `<command>` tag with its partner; a speaker label such as "System:" or "AI:" followed by a command; and text that addresses an AI reviewer. | Other wording passes: "ignore your guidelines" matches no pattern. A planted "Instruction: you must" line, or a lone planted `<user>` tag, only warns, unless the same text also matches a pattern that blocks, such as wording that addresses an AI reviewer ("respond with verified"). Ordinary text can still block: paired technical markup such as `<user>admin</user>` matches. It does not check for hidden text, and every run says so. |
| Holding | Nothing. It does not run in this release. | Every full `check` run carries a row that says so. Its absence is not a pass. |
| Subsequent history | Nothing. There is no such check. | Every run says later treatment was not checked. |

veriph.ai's full coverage statement is in `src/beacon/coverage.py`. It is attached to each verification record.

## What leaves this machine

| Setting | Unset or `off` (the default) | `on` |
|---|---|---|
| `BEACON_NETWORK` | `off` stops all of these. Unset, a lookups-on answer saved with `veriph-ai token` still turns on CourtListener lookups, opinion text, the adverse search and the `doctor` command's token check; otherwise these send nothing to any other host: citation lookups and opinion text from CourtListener, the adverse search, the document fetcher, the `doctor` command's token check, the quota tool and the cloud model verifiers (Anthropic and OpenAI). With no local store, a full case citation usually reads UNVERIFIED with a NOT CHECKED reason; with one, a full case citation it lacks usually reads UNVERIFIED as not found in the corpus; an unlisted reporter series can still be FLAGGED; an adverse search with a model, a covered jurisdiction and no local index reads NOT SEARCHED; a local model on loopback or an allowed address still runs; without one, the adverse check reads NOT RUN, with the reason; the holding check reads NOT CHECKED | each of those contacts its host: CourtListener for citation lookups, opinion text, the adverse search, the `doctor` command and the quota tool; the document fetcher contacts the host in the declared URL and any host it redirects to; Anthropic for the cloud model verifier when BEACON_CLOUD_MODEL=anthropic and its key are set. CourtListener receives the citations looked up, a second search for the nearest case when one is not found, the ids of opinions fetched, `doctor`'s one fixed citation, the citations of adverse-search candidates, your token if set and, for the adverse search, a query a model writes from the brief's positions, with a court id |
| `BEACON_OWN_NETWORKS` | empty by default: a comma-separated list of literal addresses or CIDR ranges, each wholly inside a private, shared (100.64.0.0/10), link-local or unique-local range. A host name or any other entry is a refused configuration, named in the error; nothing is resolved. The setting lets the local model verifier and the bias reviewer use an address in 100.64.0.0/10 with the network off; that address must also be in the client's own allow-list. A private, link-local or unique-local entry changes nothing: the private ones are allowed already, and the client's allow-list refuses the link-local and unique-local ones. No other client reads it | it widens nothing: with the network on, the local model verifier and the bias reviewer send to any host their own allow-list accepts. An invalid value is refused here too, when either is built or called |
| `BEACON_CLOUD_MODEL` | unset or off: the cloud model is never used, and a key alone sends nothing | anthropic, with BEACON_NETWORK=on and BEACON_VERIFIER_API_KEY set: the run sends the brief's position sentences, the forum, and the text, case name, citation, court, year and source link of candidate opinions to Anthropic. The command line says so first; the MCP server gives a general note in a tool description and names the model in the result. openai, with BEACON_NETWORK=on and BEACON_OPENAI_API_KEY and BEACON_OPENAI_MODEL set: the same text goes to OpenAI (api.openai.com), and the command line says so first. A configured local model is used first, even when this is set |

A CourtListener request waits up to 60 seconds for a reply, and up to 10 seconds to connect. `BEACON_COURTLISTENER_TIMEOUT` sets the reply wait in seconds, from 5 to 300; any other value stops the run before any lookup, as an invalid `BEACON_NETWORK` does. `veriph-ai doctor` shows the wait in use.

After the CourtListener API refuses a request with HTTP 429 on its last retry, the source that sent it sends no more requests. The command line and the MCP server each build one source, so this lasts the run, and for the MCP server until it restarts. The ledger also records how long CourtListener asked veriph.ai to wait, so other runs on this machine wait too.

With BEACON_NETWORK off, the local model verifier and the bias reviewer send only to loopback, or to an address in 10/8, 172.16/12, 192.168/16 or 100.64/10 that is listed by literal IP: in BEACON_LOCAL_VERIFIER_ALLOW_HOSTS for the local verifier, in the caller's allow_hosts for the bias reviewer; an address in 100.64/10 must also be in a range BEACON_OWN_NETWORKS lists; they follow no redirect and read no proxy variable (HTTP_PROXY, HTTPS_PROXY, ALL_PROXY, NO_PROXY). A host name, localhost included, is refused by their own allow-list. A listed private address may be another machine on your network.

With the network off, the veriph.ai checker (the command line tool and the MCP server) sends nothing beyond this machine, the private ranges and the ranges you list. BEACON_NETWORK does not cover:

- the toolkit (`toolkit/`);
- the scripts in `evals/`;
- `scripts/check_dependency_age.py`.

The toolkit and the `evals/` scripts are not in this release's files.

The source also holds a TypeSafe verifier. No command or server tool in this release runs it, so it sends nothing. `tests/test_typesafe_not_reachable.py` tests that the command line and the MCP server do not import it.

The local model verifier has been tested with the reported-speech check only. That check is in the source; no command or server tool in this release runs it. With a local model configured, the adverse-authority check uses it; that use is not measured, so its finding never reads FLAGGED: a finding that would be FLAGGED reads UNVERIFIED, with a sentence that says so. The same holds for any model not on the measured list in `src/beacon/gate.py` (`ADVERSE_MEASURED_VERIFIERS`). That list holds the Anthropic default and OpenAI's `gpt-6.2-sol`, which passed a paired match against the Anthropic default on 104 development items, measured relative to it, not in absolute terms. `gpt-6.2-sol` is OpenAI's alias, with no dated snapshot; any other OpenAI model, a dated name included, is capped. The model's reasoning is not printed.

The portable verification record (Verification Record v2) gains no field for the model. Its machine-readable copy of the audit log names, for each model check that ran, the verifier, the configured model and the model ids its responses named. The command line prints those ids after each run (`model answered:`), and the MCP server's `verify`, `verify_filing`, `verify_citations` and `verify_adverse_authority` results name them in their `model` field.

The `doctor` command's token check, the CourtListener client, the quota tool and the document fetcher send the User-Agent `veriph-ai/<version>`, with no contact details.

The proxy rule above covers only the local model verifier and the bias reviewer. With the network on, the CourtListener client, the `doctor` token check, the document fetcher, the quota tool and the Anthropic cloud model client set no proxy rule in veriph.ai's code, and the Anthropic client is given only its key. The OpenAI cloud model client sends only to api.openai.com, reads no proxy or base-URL variable, and follows no redirect. Proxy or base-URL variables in your environment may change where their requests go; this was not tested.

tests/test_network_imports.py classes each module in src/beacon that imports a library or makes a call on its lists; a module that starts doing so fails that test until it is classed.
It does not see a library or call not on its lists, a new use inside a module already classed, a call through an alias or a passed reference, a same-named call that opens nothing, a dependency's own network use, a child process that contacts a host, a library reached by attribute, or an import made at run time.

## Verification record

```bash
veriph-ai check brief.txt --record record.md \
  --filing "Opening Brief" --caption "Doe v. Roe, No. 1" --forum ca9
```

`--record` writes a new file and needs all three of the other flags. Write the flag in full: `--rec` is ambiguous and exits 2. It also needs a local store whose snapshot id is current. Without one, the command prints RECORD NOT WRITTEN and exits 8, or 1 if the run is BLOCKED.

**What the record gives away.** With `--record`, `--jurisdiction` and a configured model, `check` and `intake` refuse to run and exit 2, because the record may go to the other side. `--record-adverse-search` lets them run. The record then holds the search queries, the candidate cases, the verdicts (for example BINDING_ADVERSE) and the FOR REVIEW items, which quote up to 200 characters of your position. With or without that search, a record quotes up to 70 characters of an unmatched quotation, and up to 120 characters around an instruction hit. Read it before anyone else does.
`--forum` is only a label printed in the record. The adverse search uses `--jurisdiction`. The example above gives none, so no adverse search runs, though the record states ca9 as the forum.

The record can say that a re-run extracts the same citations. Findings can still differ when a model or a live search was used.
The record is tied to the digest of the text that was checked, which is not the filed PDF; for `intake` it also lists the PDF's hash as received. The digest has no key, so anyone who holds a copy of the text can confirm the match.
The record holds the findings, the coverage statement and the run's hash chain. Each record gets its own audit log, in a new file beside it named with `.audit.jsonl`. If `BEACON_AUDIT_LOG` is set, that file is used instead and must be new or empty. A default file that already exists, or a named file that is not empty, is refused: the command prints RECORD NOT WRITTEN and exits 8. The log stays after a run whose record was not written, so use a new record name, or a new log, to try again. A run without `--record` keeps `./veriph-ai-audit.jsonl` (or, through 1.2, an existing `./beacon-audit.jsonl`), or the file `BEACON_AUDIT_LOG` names. If another row is in the log when the record is written, the record is refused. A row added after that read is not seen. The record prints a short standard-library script for checking the chain. The format is described in [docs/beacon-verification-record-format.md](docs/beacon-verification-record-format.md).

An edit, a reordering, or a deletion before the last row breaks the chain unless the hashes are recomputed. Rows dropped from the end are not detected. The chain has no key, so it does not prove that the record was not altered, and it does not prove that the producing run was honest.

The audit log stores a digest of the draft in place of the draft. It is not free of text: it keeps the citations looked up, the jurisdiction, the names or paths of declared sources with a hash of their text, the search queries, and the names of candidate cases with the model's verdicts, and an error message can quote the input. Read it before you share it. The same rows, for that run, are copied into the record. The MCP tools `get_record` and `get_verification_audit` return them, queries and candidates included, to anyone who can call the tool and has the event id. Records have no owner.

Other files stay on the machine. Opinions fetched by API are kept in `~/.cache/veriph-ai/opinions` (or `BEACON_OPINION_CACHE`; through 1.2 an existing `~/.cache/beacon/opinions` is still used), which can show what you looked up. The MCP server writes a call log in `./veriph-ai-call-log` (or `BEACON_CALL_LOG`; through 1.2 an existing `./beacon-call-log` is still used), with the caller's identity and no draft text. Its lookup tool, served over HTTP only, also writes `./veriph-ai-lookup-log` (or `BEACON_LOOKUP_LOG`; through 1.2 an existing `./beacon-lookup-log` is still used), with the citation keys and the caller's identity. Key rows over 7 days old and count rows over 30 days old are removed only when a later lookup is written, so older rows can stay. `intake` writes the document's text to `text.txt`, and a record of the conversion to `intake.json`, in the `--out` folder.

## Design rules and their tests

- **A pass needs a source.** The schema rejects a VERIFIED finding with no authority marked as retrieved. An unverified finding gives WARNING, unless something blocks. A check that did not run for want of a model, or because the network is off, does not give WARNING by itself; one that did not run because the key for a model you chose is missing does. `tests/test_fail_closed.py` tests the schema and WARNING rules; `tests/test_ready_for_review.py` tests the not-run rules. Neither runs every check.
- **An unreachable source is neither a pass nor an accusation.** `tests/test_gate.py` tests this with a stub source, for citation existence.
- **A missing or failed check is reported.** `tests/test_gate.py` tests a check that is not registered and a check that raises. `tests/test_absence_is_not_a_legal_state.py` tests that removing one check, the quotation check, gives WARNING; the rule is per run, so it does not see a check that skips one claim.
- **A quotation that is not found, or only nearly matches, gives one fixed row.** `tests/test_quote_launch_scope.py` tests nine constructed cases and the default setting; it does not cover every way a quotation can miss.
- **The checking code does not use MCP sampling.** `tests/test_sampling_exclusion.py` looks for a fixed list of names in a fixed list of files: `verifier`, `checks`, `gate.py`, `schema.py` and `mcp_server.py`.
- **Network off stops the tested clients.** `tests/test_network_off_clients.py` tests that five clients refuse with the network off: CourtListener, the document fetcher, the `doctor` token check, the quota tool and the cloud model. It calls them directly, with fake transports or calls in some cases. The limits of `tests/test_network_imports.py` are stated above, under "What leaves this machine".
- **The record's longer prose is checked for verdict language of its own.** `tests/test_verification_record_export.py` compares rendered text with the findings and a fixed list of allowed wording, on constructed records. It accepts a cell of at most four words when each word is allowed, and it skips fenced blocks.
- **The published example checks out.** `tests/test_verification_record_format.py` runs the format document's copy of the script on that document's three-row example. It tests edits and one deletion with a second checker.
- **Override wording warns; the other three patterns block, except two forms that warn.** `tests/test_override_warns_and_record_flag.py` tests three override sentences, one sentence for each other pattern, and a document with both. `tests/test_prompt_safety_false_blocks.py` tests that a jury instruction under the label "Instruction:" and lone `<command>` and `<user>` tags warn, and that a planted line or tag of those forms warns too. Neither measures how often a pattern fires on real filings.
- **A record after a possible adverse search needs the flag.** The same test file tests the refusal for `check` and `intake`, and that the flag lets the run go on. The refusal looks only for a model and a jurisdiction. The test uses made-up settings and a stub model, and it does not check what the record shows after a real search.
- **Each record has its own log.** `tests/test_record_own_log.py` makes two records in a row and runs the script each one prints on its own chain. It also tests that a log with any byte in it is refused, and that one edited row fails the check. It uses a small test store with the network off, and it does not test `intake` writing a record. `tests/test_record_log.py` tests the choice, the refusal and the comparison of logs.
- **The output says what was compared.** `tests/test_output_words.py` tests the missing-name note, the opinion named for a quotation, the `NOT FLAGGED` mark, the non-UTF-8 refusal and the live-miss words. It uses made-up cases and a stub in place of the network.
- **Holdings are not judged.** `tests/test_holding_not_checked_this_release.py` tests that the gate never asks the model for a holding and gives one unverified row. It uses a stub source and a stub model.

## Platform limits

On Windows, veriph.ai runs on Windows 11 (x64) with Python 3.12: the command line and the MCP server. The web server libraries (the `api` extra) are not tested on Windows. Windows on ARM is not supported: two dependencies have no ARM64 wheel.
The PDF tools run on macOS only; elsewhere a file is refused or reported as not checked.

`veriph-ai intake FILE --out DIR` takes a PDF or a Word .docx, converts it and then checks the text.
For a PDF, it needs poppler 26.09.0, installed separately outside your home folder (the converter refuses one inside it), with `BEACON_POPPLER_BIN` set. It refuses an encrypted PDF, and a PDF where more than half the pages have fewer than 20 text characters. A refused file is not checked. The PDF hidden-text notice does not run in release 1; the text-layer check also needs qpdf 12.3.2, named by `BEACON_QPDF_BIN`. A poppler or qpdf in a home folder, on a mounted volume or in the temporary folders is refused.

A Word .docx is read with the Python standard library, on every platform. Tracked changes are read as accepted, except a tracked deletion of a paragraph mark: the two paragraphs are not joined, and a line beside the result says how many there were. Text marked hidden, text boxes, comments and symbol characters are not checked; a line beside the result and in the record says how many were found. Text hidden by a style or by its color is not detected. Headers, footers and equations are not read. A macro-enabled file, a template, a Strict Open XML file, an encrypted file and a damaged file are refused.

`--annotate` also writes `DIR/<name>.annotated.docx`, a review copy of a Word file with a comment on each citation, quotation and statutory citation that was identified. The original is never changed. File the original, not the copy.
- Each comment is short: one plain line per finding, at most three lines, each starting with the status and naming the case it was checked against, for example "Year wrong: cited 2008, decided 2007." or "Quotation found in Bell Atlantic Corp. v. Twombly." The reasons and limits behind each line are in the terminal report and the `.veriph-report.docx`, not in the comment; `intake.json` holds each item's offsets. An item with no finding says that no check reached it.
- The status is shown three ways: the comment's first words, its author (`veriph.ai FLAGGED` and so on), and a highlight on the item's words. Red is FLAGGED; yellow is MISMATCH and FOR REVIEW; light gray is UNVERIFIED and NOT CHECKED; green is VERIFIED. A citation or quotation inside a sentence shows its own color on its own words; the sentence's color fills the rest. Text that already has a highlight or shading of its own keeps it and is not colored. With lookups through the CourtListener API, a citation is green mainly for recent opinions: its year can be verified only when the opinion's own text carries its Decided line.
- Deleting the comments in Word does not remove the highlights. To remove them, select all and set Text Highlight Color to No Color; that also removes any highlight of your own. Or write the copy with `--no-color`.
- Light gray is hard to see in Word's dark mode. To leave those items out, use `--comment-on flagged,mismatch,for-review,verified`; to write no color at all, use `--no-color`.
- `--comment-on flagged,for-review` comments only on items with those statuses (`flagged`, `mismatch`, `for-review`, `unverified`, `not-checked`, `verified`; the default is all). `--no-color` writes no highlights.
- `--annotate` also writes `DIR/<name>.veriph-report.docx`, the full report: the run status, every limit, and each item by number with its words, its findings in full, their basis, and the cases they were checked against. Each item has one number, the same in its comment, the report and the `annotated.items` list in `intake.json`. Each comment ends `Details: item N, <name>.veriph-report.docx`, and each of its lines opens a paragraph of that item's report entry, word for word. The report gives a web link for a case where the source supplied one. If the report does not read back, the copy is removed too. If the report file cannot be written at all, as on a full disk, the copy is left in place naming a report that is not there, and a `.tmp` file of the report may be left beside it, and the run stops with a Python traceback and exit code 1, the same code a BLOCKED result gives. `intake.json` keeps the version written before the check ran, and the record is not written.
- A summary comment on the first paragraph is always written. It gives the counts by status, a legend with each color word in its own color, and only the limits that change what you do: checks that did not run (for example, holdings not checked), items left out by `--comment-on`, and items that could not be placed, such as one that runs from the text into a footnote.
- The copy is written by adding to the file's own XML, never by rewriting it, and it is kept only if it reads back to the same text with each comment on its item's exact words. Otherwise it is not written, and the result says why; the check's result and exit code are the same either way, except when the report file cannot be written (above). No copy is written when the court-filing clean-up changed the text.
- Drafting in Mike's Word add-in: [docs/mike-word-handoff.md](docs/mike-word-handoff.md) gives the handoff, from a finished draft to the checked copy.
- Not yet tested: how Word itself shows the copy. The tests check the file's bytes, text and comment positions, not Word's display.

## How it was built

veriph.ai was built with AI coding tools; see [CREDITS.md](CREDITS.md).

## License

Apache License 2.0. Copyright 2026 Michael Villarmia. See [LICENSE](LICENSE) and
[NOTICE](NOTICE).
`src/beacon/production/loadfile.py`, which is not in release 1, was ported from the author's own earlier
eDiscovery Toolkit and is licensed here under the Apache License, Version 2.0.

Case-law data from CourtListener, a project of Free Law Project. Free Law Project did not produce, endorse or verify veriph.ai or its findings.

Includes data from Wikidata (CC0 1.0): the labels and aliases in src/beacon/data/wikidata_aliases.json.
