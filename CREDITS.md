# Credits

Commit ids in this file name commits in the development repository; this release may not carry that history.

## Four landed commits lost their worker credit

When these commits were landed on main, their messages were rebuilt, and the rebuild dropped the line that credited the worker who wrote the code:

| commit | what it is |
|---|---|
| `7719c11` | MCP fix, second round, the fix |
| `4685349` | MCP fix, second round, the notes |
| `fab0e5d` | MCP fix, third round, the fix |
| `f12bdb5` | MCP fix, third round, the notes |

The ids name commits in the development repository; this release may not carry that history.

The worker for all four was **DeepSeek-V4.1-Flash-1017-TF4-Ablit**. Its credit lines use a placeholder address that is not a real mailbox. The `7719c11` and `4685349` commits, before landing, gave an Anthropic address for this worker. That address was wrong, and it never reached main.

The commits stay as pushed. History is not rewritten. This file is the record. Commits landed since this was fixed keep the worker's credit line.

## Landings written by a worker model

The table lists every commit on main whose message says the work came from a lane. A lane is a worker model running a written brief on its own machine. A message may name the worker model. "not named" means the message does not.

| commit | date | worker model |
|---|---|---|
| `c4e7ba9` | 2026-11-30 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `26e080d` | 2026-11-24 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `6363e9d` | 2026-11-23 | GLM-5.3-Flash-TF |
| `849b4b7` | 2026-11-23 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `9d62f7c` | 2026-11-23 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `af35a07` | 2026-11-23 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `2a81390` | 2026-11-23 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `b98fb7a` | 2026-11-23 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `158b8b4` | 2026-11-23 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `7d86d74` | 2026-11-20 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `3db5d9b` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `27731a3` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `c5d27ff` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `04dc5a3` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `a75a077` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `d734317` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `579fa44` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit, GLM-5.3-Flash-TF |
| `1fd05c1` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `488e287` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `2d6f907` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `4ddde2e` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `4f8e67e` | 2026-11-19 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `7620a60` | 2026-11-18 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `df0c097` | 2026-11-18 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `5fb393e` | 2026-11-18 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `eafa0e9` | 2026-11-18 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `c990eb9` | 2026-11-18 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `5918c97` | 2026-11-18 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `c0bfbcc` | 2026-11-18 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `9884102` | 2026-11-18 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `403826c` | 2026-11-18 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `7f26296` | 2026-11-18 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `b01b2ae` | 2026-11-17 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `55834b8` | 2026-11-17 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `c87ae21` | 2026-11-17 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `921bbac` | 2026-11-17 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `dfd050b` | 2026-11-17 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `b9c682f` | 2026-11-17 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `bd88bde` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `33b3d3f` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `24a3564` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `5f5947c` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `40583f7` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `fa672cd` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `af90695` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `d2ad78a` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `b888668` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `b4b320f` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `22c48db` | 2026-11-16 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `11a7da8` | 2026-11-15 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `c5fbca2` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `b52dbd4` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `fc7458b` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `8061820` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `6a40d84` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `bd79baa` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `d4d5d24` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `fd0a404` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `06c6069` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `e939dbf` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `fe82be9` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `de3aa79` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `c66ff27` | 2026-11-14 | DeepSeek-V4.1-Flash-1017-TF4-Ablit |
| `a02d3a0` | 2026-11-13 | not named |
| `b99f290` | 2026-11-13 | DeepSeek-V4.1-Flash |
| `f12bdb5` | 2026-11-13 | not named |
| `fab0e5d` | 2026-11-13 | not named |
| `85383f4` | 2026-11-13 | DeepSeek-V4.1-Flash |
| `4685349` | 2026-11-13 | not named |
| `7719c11` | 2026-11-13 | not named |
| `8537f2d` | 2026-11-13 | DeepSeek-V4.1-Flash |
| `38c64b7` | 2026-11-13 | not named |
| `eef899a` | 2026-11-13 | DeepSeek-V4.1-Flash |
| `6c74444` | 2026-11-13 | not named |
| `f99ef8a` | 2026-11-13 | DeepSeek-V4.1-Flash |
| `2789431` | 2026-11-12 | not named |
| `3f6bffd` | 2026-11-12 | DeepSeek-V4.1-Flash |
| `8199cc9` | 2026-11-12 | not named |
| `7fb12c8` | 2026-11-12 | DeepSeek-V4.1-Flash |
| `ba658af` | 2026-11-12 | not named |
| `83be1e9` | 2026-11-12 | DeepSeek-V4.1-Flash |
| `9b500f0` | 2026-11-12 | DeepSeek-V4.1-Flash |
| `846e8de` | 2026-11-12 | not named |
| `606fa18` | 2026-11-12 | DeepSeek-V4.1-Flash |
| `22dfabd` | 2026-11-12 | not named |
| `dc26e70` | 2026-11-12 | DeepSeek-V4.1-Flash |
| `fa4141b` | 2026-11-12 | DeepSeek-V4.1-Flash |
| `fdcf004` | 2026-11-11 | not named |
| `0898393` | 2026-11-11 | DeepSeek-V4.1-Flash |
| `6784ed0` | 2026-11-11 | not named |
| `79365ca` | 2026-11-11 | DeepSeek-V4.1-Flash |
| `3463f24` | 2026-11-11 | not named |
| `2470599` | 2026-11-11 | not named |
| `7dd5bba` | 2026-11-11 | not named |
| `a2b0da6` | 2026-11-11 | not named |
| `c356374` | 2026-11-11 | not named |
| `6a4ec48` | 2026-11-11 | DeepSeek-V4.1-Flash |
| `d9d9cfd` | 2026-11-11 | not named |
| `ece1f90` | 2026-11-11 | DeepSeek-V4.1-Flash |
| `c8a955c` | 2026-11-11 | not named |
| `abd4523` | 2026-11-11 | not named |
| `4310708` | 2026-11-11 | not named |
| `81d46e5` | 2026-11-11 | not named |
| `a2bbc71` | 2026-11-11 | DeepSeek-V4.1-Flash |
| `b0ff8e5` | 2026-11-11 | DeepSeek-V4.1-Flash |
| `84fadc6` | 2026-11-10 | DeepSeek-V4.1-Flash |
| `65a98ef` | 2026-11-10 | DeepSeek-V4.1-Flash |
| `f132544` | 2026-11-10 | not named |
| `c92160e` | 2026-11-10 | DeepSeek-V4.1-Flash |
| `7109fe7` | 2026-11-10 | not named |
| `8bffebf` | 2026-11-10 | not named |
| `a9f5ec6` | 2026-11-10 | DeepSeek-V4.1-Flash |
| `f4aa20b` | 2026-11-10 | not named |
| `8252cf1` | 2026-11-10 | DeepSeek-V4.1-Flash |
| `24c9129` | 2026-11-10 | DeepSeek-V4.1-Flash |
| `877419c` | 2026-11-10 | not named |
| `4bbef6f` | 2026-11-10 | DeepSeek-V4.1-Flash |
| `dd9f834` | 2026-11-10 | not named |
| `53c4573` | 2026-11-10 | not named |
| `c1f520c` | 2026-11-10 | not named |
| `8ad66af` | 2026-11-10 | not named |
| `5232867` | 2026-11-10 | DeepSeek-V4.1-Flash |
| `fe3c0d0` | 2026-11-10 | DeepSeek-V4.1-Flash |
| `2cf1d0e` | 2026-11-10 | not named |
| `a0c100d` | 2026-11-10 | not named |
| `9f4870a` | 2026-11-10 | not named |
| `9579e6e` | 2026-11-10 | not named |
| `0fae274` | 2026-11-10 | not named |
| `f538a96` | 2026-11-10 | DeepSeek-V4.1-Flash |
| `4cd4e37` | 2026-11-10 | not named |
| `cd532fc` | 2026-11-09 | not named |
| `16c6d64` | 2026-11-09 | not named |
| `0893328` | 2026-11-09 | not named |
| `7fcb866` | 2026-11-09 | not named |
| `900ceed` | 2026-11-09 | DeepSeek-V4.1-Flash |

The ids name commits in the development repository; this release may not carry that history.

### How this table was built

From commit messages on main only, at `a02d3a0`:

```
git log a02d3a0 --first-parent -i --grep=lane --format='%H%x1f%ad%x1f%s%x1f%B%x1e' --date=short
```

That gives 88 candidates. A commit is listed when its message, with whitespace runs collapsed to single spaces, matches a lane phrase. The phrases are:
- the word "lane" next to the lane's own name;
- the build system's name followed by "lane";
- "lane tip" or "lane commit";
- "the lane's commit, diff, files, bytes, tip, export or notes";
- "as the lane(s) wrote";
- "the <name> lane's files, commit, diff or notes";
- "this is <name> lane <name>'s";
- "lane(s) wrote" or "lane holds";
- "lane's test file" or "lane's fix pass";
- "the worker's notes".

72 commits are listed. The other 16 use "lane" in another sense, such as a part of the product (the prompt-injection lane, the impossible-series lane) or a session's own edit.

- **Worker model column:** set when the message names DeepSeek-V4.1-Flash. It is the only worker model any of the first 72 messages names. A GLM-5.3 named in `7109fe7` reviewed that work and did not write it, so it is not listed; no run log was read for it, so which GLM model it was is not established.

Checks on the result:
- The five commits known to come from a lane are in the table: the four above and `b99f290`.
- Two commits that use "lane" for a part of the product are out: `469430e` and `cef303b`.

**What the table cannot show:** a commit that came from a lane but whose message does not say so is not listed.

### Rows added on 2026-11-23

The 60 rows from `849b4b7` to `c66ff27` were added by another rule: a commit is listed when its message has a Co-Authored-By line with a worker address, on main at `849b4b7`. The cell names the models in those lines, in their order. The search, the counts and the checks above are for the 72 rows added first.

Two commits since `a02d3a0` mention a worker but have no such line, and are not listed: `117db34` and `4b7a95c`. Of the commits landed after `849b4b7` up to `c4e7ba9`, three have such a line and are in the table: `c4e7ba9`, `26e080d` and `6363e9d`. Later commits are not in the table.

### The name GLM-5.3

Landed messages that say "GLM-5.3" mean the worker model GLM-5.3-Flash-TF, where a run log says so. GLM-5.3 is the name of another model. The messages stay as pushed.

- 9 commits in the table credit "GLM-5.3": `af35a07`, `2a81390`, `b98fb7a`, `158b8b4`, `7d86d74`, `3db5d9b`, `04dc5a3`, `d734317` and `579fa44`. The run log of the job each credits says GLM-5.3-Flash-TF, so the table says it.
- 7 more name it as a reviewer only: `27731a3`, `c5d27ff`, `a75a077`, `1fd05c1`, `488e287`, `2d6f907` and `4ddde2e`. The run log of the named review says GLM-5.3-Flash-TF.
- Not established, no run log read: `c0bfbcc` and `7109fe7`.
