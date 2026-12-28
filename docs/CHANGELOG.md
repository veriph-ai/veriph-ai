# Changelog

## 1.2.2

Release 1.2.2 changes words only. Checking works as in 1.2.1.

- **An example no longer names the court filing it comes from.** One row of the coverage statement, which the verification record and the internal summary print and the MCP check sends with each reply, and one field description in the JSON schema now say "a real filing". The short hash of the statement in the record's header changes with the words. Comments and tests in the source say the same.
- **`scripts/preflight.sh` is no longer in the source package.** It needs files that the package does not hold, so it could not run there.

## 1.2.1

Release 1.2.1 fixes the Word report and one Word comment. Checking, the terminal and JSON output work as in 1.2.

- **Case names and quotations in the Word report print as written.** In 1.2, the report could put the product name in place of a word inside a case name or a quoted passage. It also tidied each finding before printing it, and that changed brief and source text: words in capitals were lowered, a parenthesized word in capitals was dropped, and "eBay" became "EBay". The report now prints each finding's text exactly as the terminal and JSON output do.
- **Finding lines in the report now use the tool's own wording.** Because a finding's text is printed as written, status words in it stay in capitals, setting names appear as written, and with lookups off several findings repeat the full sentence about lookups being off. The report's own headings and lines are unchanged.
- **An adverse authority whose case name runs across a line break** now gets its comment line in the Word copy. In 1.2 such a finding read as an incomplete search.

## 1.2

Release 1.2 writes the results back into your Word document, makes every output speak with one name, and gives the verification record a neutral format any tool can adopt.

### What you will notice first

- **Word review copy.** `veriph-ai intake --annotate` writes a copy of your Word brief with a comment on each citation and quotation, colored by its result, and a numbered Word report beside it that holds each finding in full. The comment number, the report number and the item are the same, so you can go from a comment straight to its analysis. veriph.ai only inserts comments and highlighting; the words of your document stay byte for byte as they were. `--comment-on` chooses which results get a comment, and `--no-color` leaves the highlighting off.
- **One name everywhere**. Terminal lines, findings, JSON output, the coverage statement, Word comments and the MCP server's text now say veriph.ai. A confirmed quotation that needed only spacing or typography changes prints "(normalized)"; the stored value stays `normalised`, so existing records and parsers read the same.
- **Verification Record v2**. The portable record now uses a neutral name: the heading reads "VERIFICATION RECORD" and the format line "Verification Record v2". Its fixed text names no product, so a court, opposing counsel or another tool can treat it as a standard. The sections, the hash chain and the verification procedure are unchanged, and a v1 record verifies exactly as before. The internal summary becomes "Internal Summary v2" in the same way. The format document lists both versions.
- **New default folders, with your old ones still read**. Default data and cache folders are now named `veriph-ai`: the local store at `veriph-ai/courtlistener/beacon.sqlite` and statute index at `veriph-ai/statutes` in your user data folder, and the caches at `~/.cache/veriph-ai/opinions` and `~/.cache/veriph-ai/snapshots`. The logs written in your working folder are `veriph-ai-audit.jsonl`, `veriph-ai-call-log` and `veriph-ai-lookup-log`. Through 1.2, when the new name does not exist and the old `beacon` one does, veriph.ai keeps using the old one, and `doctor` prints one line naming both paths so you can rename it when convenient. Nothing is moved or copied for you. A path you set in an environment variable is used exactly as given. The old names stop being read in 1.3.
- **A count of your CourtListener requests**. veriph.ai records each CourtListener request in a ledger before sending it, and stops before your allowance is spent: by default 300 requests in 24 hours, 75 in an hour, and one every 6.6 seconds (`BEACON_CL_TIER=tier1`). With a free CourtListener account, set `BEACON_CL_TIER=free` for 125, 50 and one every 12.5 seconds. When a window is full, each check that needed a lookup reads NOT CHECKED with the time lookups resume. Command-line runs and MCP servers on one machine share one count, and when CourtListener asks for a wait, every run on that machine waits. The ledger lives beside your saved token (`courtlistener-ledger.json`), or at the path in `BEACON_CL_LEDGER`. `doctor` prints the ledger's path, your limits and the requests in the last hour and 24 hours; its own token check counts as one request.
- **What `doctor` shows.** It opens with "veriph.ai — credential check", prints the CourtListener wait and its source, the path of each audit log, and the local store it would use, and adds the ledger line and a line for each default still read from its old name.

### Checking

- **Years in API mode.** With CourtListener lookups, a citation's year is now compared with the opinion's decision date, so a correct year can confirm instead of reading unverified. It does when a CourtListener token is set, the court's own opinion is among the first six listed and has a Decided line veriph.ai can read, and the case identity is confirmed.
- **A longer CourtListener wait, and your choice of it.** A reply now has 60 seconds by default instead of 20, and `BEACON_COURTLISTENER_TIMEOUT` sets it from 5 to 300 seconds. `doctor` prints the wait in use and where it came from.
- **Quotations across line breaks.** A word split by a soft hyphen at a line end ("conclu-sory") is joined before comparison, so a correctly copied quotation confirms.
- **A quotation that matches only by joining words across a line break reads unverified.** Apart from a word hyphenated at a line end, two pieces on either side of a line or page break are read as one word only where the quotation places them, and a quotation that matches only that way now reads unverified and names the words, where it used to confirm. The source may print two separate words there: "now" and "here" read as "nowhere" reversed its meaning. A word that is genuinely split with no hyphen also reads unverified now.
- **Two kinds of embedded instruction warn instead of blocking.** A line that starts "Instruction:" and goes on in words that can address a reader, as a jury instruction does, and a `<user>`, `<role>` or `<command>` tag with no partner tag in the text, are still reported, as warnings. A planted line or lone tag of those forms now warns too, unless the same text also matches a pattern that blocks. The other role tags, paired tags, a speaker label such as "System:" followed by a command, and text that addresses an AI reviewer still block.
- **Each quotation against its own citation.** A quotation tied to one citation is checked only against that case, so a quotation cited to one case no longer reads as confirmed in another case cited nearby. The tie follows the form of the sentence, and in a few forms it can pick the neighboring citation; the finding names the case the quotation was checked in. A quotation veriph.ai cannot tie to one citation, or one in a claim given without that tie, is still tried against every case the claim cites. A quotation cited by short form, such as `Anderson, 477 U.S. at 248`, is checked against an earlier full citation with the same volume and reporter and a first page at or before the pin; the case name is not compared. `Id.` and `supra` are not resolved. A quotation cited by one is checked against a case when a full citation stands in the sentence just before, as any quotation there is, with or without `Id.`; otherwise it may not be checked at all. A Westlaw short form that repeats the number (`Smith, 2023 WL 2760322, at *4`) is read as a full Westlaw citation.
- **Case names that begin with a number**. A case name such as "512 Larkspur Holdings, Inc. v. Tern County" keeps its leading number, so the name comparison reads the party the brief names. A four-digit year before a case name, or a number that is the volume of a citation, is never taken as part of the name.
- **The date check in the audit log**. Each lookup the date check makes is written to the audit log, found or not, with its reason, so a record shows where every year result came from.
- **Why a year reads unverified.** The citation-date check now states in each unverified year's summary line why the year reads unverified, such as a case identity that is not confirmed or a case record whose dates disagree, where before every such summary line gave one general reason.
- **Reporter-series findings say what is known.** A flagged series is reported as not in the reference list of American reporters as of August 31, 2026, not as a series that does not exist. The finding names the `reporters_db` installed on your machine, which is the list the check reads, and the release the impossible series were confirmed against. After August 31, 2027, when the list is past its one-year limit, each run carries a NOT RUN line that names the skipped check, in the terminal, the record and the Word summary, and so does a run where the list cannot be loaded. The line never blocks and does not change the overall result; a full `check` run reads READY_FOR_REVIEW at best in this release for another reason, the holding check. The Word comment on a flagged series reads "Reporter series not in the reporter list", and a run that crosses midnight on the last day gives one answer.
- **A planted filing stamp no longer stalls the quotation check.** The step that sets a filing stamp aside in a quotation now takes time in step with the quotation's length: a few milliseconds for 600 characters on our test machine, where a planted stamp could take many seconds before.
- **Decided years with Windows line ends.** An opinion head whose lines end in CR LF now gives its decided year, as with LF.
- **Attribution to surnames ending in -ing.** A quotation credited to a person whose surname ends in -ing is now checked against the source instead of being dropped, when the attribution check runs. It is switched off in this release.

### Word comments and the report

- Word comments lead with their item number, are short, and say veriph.ai.
- **A Word file with no relationships part**. A file that lacks the part linking its main document to other parts now gets a review copy: the copy gains that part, holding only the link to its comments. A part that is present but broken is still refused. Word itself always writes the part, so this reaches hand-built or unusual files.
- A verified citation inside a sentence is shown green, and a sentence's color no longer swallows a heading without a full stop.
- A quotation confirmed under its own citation reads confirmed, even when a neighboring citation in the same sentence does not hold it.
- A citation with no quotation reads "No quotation to check." rather than a quotation miss, and an authority the check does not examine, such as a statute, reads "Not verified" with its reason.
- The report uses plain words: no internal claim ids or setting names, statuses in sentence case, and a plain statement that it holds no case links.

### For integrators

- **MCP server text**. The server instructions, the `lookup_citations` title, the tool descriptions and three field descriptions in the published JSON schema (`VerificationRequest.claims`, `Finding.severity`, `VerifierIdentity.separately_provisioned`) now say veriph.ai. This change leaves tool names, input schemas, field names and types, and returned fields as they were.
- **Three optional `Claim` fields**. `Claim`, which `VerificationRequest.claims` lists, gains `quote_citations`, `quote_short_forms` and `short_form_authorities`: the citation each quotation is checked against, the short form that credits it, and the cases those short forms refer to. All three are optional, and a request that omits them is read as before.
- **Verifier identity line**. The line that records which model ran a check says `veriph-ai-provisioned` where it said `beacon-provisioned`.
- **Names that stay.** The `BEACON_*` environment variables, the `beacon` Python package and the store's file names keep their names.

### Documentation

- **Building a local store**. A step-by-step guide for checking citations without CourtListener lookups, with the measured memory peak and time of a full build.
- **Checking a draft from a Word add-in**. A short handoff guide for lawyers who draft in a Word add-in and check the draft with veriph.ai before filing.
- The README states when API mode compares a year, and limits the dissent rule to sources that record which opinion a passage comes from.

### Coming in 1.3

- **The `beacon-verify` command retires.** It still works through 1.2 as another name for `veriph-ai`; use `veriph-ai` in scripts now.
- **The old `beacon` folder and log names stop being read.** If `doctor` shows a line about an old name, rename that folder or file before upgrading.
