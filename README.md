# Filing Downloader

Builds one research folder per ticker under `OneDrive\Tickers`, with a compact
Markdown corpus of SEC filings. Each ticker folder is added to a claude.ai
project as context ("Add context" > OneDrive > the ticker folder), so the
project sees it live; the project also has the Quartr MCP, which covers
everything the corpus deliberately leaves out (transcripts, slides, 8-Ks,
anything newer than the corpus).

## Running it

Double-click `Run_Filing_Downloader.bat` for the interactive menu, or:

```bash
python downloader.py add NVDA --full
```

```bash
python downloader.py add XYZ --light
```

```bash
python downloader.py add NVDA --full --sections 10-K,DEF14A --years 4
```

```bash
python downloader.py rebuild NVDA
```

```bash
python downloader.py refresh NVDA
```

```bash
python downloader.py refresh --all
```

```bash
python downloader.py list
```

Set `TICKERS_ROOT` to point the output somewhere else (used by the tests and
golden runs). No API keys are needed; everything comes from SEC EDGAR.

The SEC asks automated tools for a contact name and email. Put yours in a file
called `.env` next to `downloader.py`. Git ignores it, so it stays private:

```
SEC_USER_AGENT=Your Name your@email
```

`rebuild` redoes every filing, then clears anything left over in the corpus
folder. Old files are only deleted once their replacements are written, so a
rebuild that fails part way loses nothing. `refresh` is incremental:
it compares EDGAR with the accession manifest in `_ticker.json`, downloads
only new filings, keeps existing section files under the same names, removes
the files of any filing that fell outside the caps, and regenerates the
financials time series and the index. Light-tier folders refresh only the
financials and the index. One line per ticker is appended to
`Tickers\_refresh_log.txt` (date, ticker, added, removed, errors, file names)
and printed at the end; one ticker failing never stops the others.

When a fix changes what the files contain, `CORPUS_VERSION` in
`corpus/build.py` goes up by one. The next refresh then redoes each older
filing once, so fixes reach existing folders without rebuilding by hand. That
run takes much longer than a normal one.

Problems are listed under `## Warnings` near the top of each index: a folder
whose name does not match the SEC company, an out-of-date time series, an
earnings 8-K with no release found, a section cut at its size limit.

## Extraction check

Every filing is compared with its SEC original right after it is saved. The
result is one line per ticker in the refresh summary and `_refresh_log.txt`:

| Line | Meaning |
| --- | --- |
| `CHECKS OK (11 filings)` | everything we meant to keep is there |
| `CHECK: <filing>: <what is wrong>` | a new problem, spelled out once |
| `CHECKS: nothing new (11 filings, 2 known problems in the index)` | only problems you have already seen |

The index shows the same result near the top and lists every open problem
under `## Warnings`. "Only partly checked" means the filing has no SEC tags, or
an unusual heading hid part of it from the check.

What is compared:

- **All filings:** every table row and paragraph of the original reached the text.
- **10-K and 10-Q:** companies must tag nearly every figure and note for the
  SEC, so each filing carries its own answer key. Tagged figures and notes must
  be saved, in the right file, with no hole in MD&A, the statements or
  Business. A filing that fails is kept whole (`_Full`) so nothing is lost.
- **Proxy:** dropped text that reads like pay or ownership is saved in an
  extra `_DEF14A_Unsorted.md` file.
- **Time series:** the newest period is compared with the newest 10-K and
  10-Q, and share counts with net income / EPS. A figure that does not fit is
  marked `CHECK` in the file; it is not corrected.

It cannot see figures that are only in charts, prove the company's own numbers
right, or check a proxy or release as closely as a 10-K, since those have few tags.

Compressed originals are kept in `originals/` on this PC only. After a code
change, `python downloader.py check` reruns them all offline in a temporary
folder. Add a ticker to check just one.

## Weekly refresh (Task Scheduler)

`Run_Weekly_Refresh.bat` runs `refresh --all` unattended (no pause) and
appends console output to `refresh_console.log` next to it. Register it once
from a normal (non-admin) PowerShell or Command Prompt:

```bash
schtasks /Create /TN "Filing Downloader Weekly Refresh" /TR "\"C:\Users\ely\Code\Filing_downloader\Run_Weekly_Refresh.bat\"" /SC WEEKLY /D SAT /ST 06:00
```

Check it with `schtasks /Query /TN "Filing Downloader Weekly Refresh"`, run
it now with `schtasks /Run /TN "..."`, remove it with `schtasks /Delete /TN
"..." /F`. The PC has to be awake at the scheduled time; if it often is not,
open Task Scheduler, find the task, and on the Settings tab tick "Run task as
soon as possible after a scheduled start is missed".

GUI alternative: Task Scheduler > Create Basic Task > name it > Weekly, pick a
day and time > Start a program > browse to `Run_Weekly_Refresh.bat` > Finish.

## RESEARCH_GUIDE.md

Every ticker folder carries a `RESEARCH_GUIDE.md`, and it is the project's
full set of instructions: what the project is for, the order of work (own
read of the evidence before my memos), how to handle disagreement, how to
find what others have not, initiations, the thesis and the print as two
clocks, rules for numbers, a sources table (local, Quartr, web, Open Brain),
the per-ticker coverage log, and style and where to write outputs. It is
copied from the master
`Tickers\_RESEARCH_GUIDE.md` on every add, rebuild and refresh with the
ticker, company, tier and date filled in. Edit the master to change every
folder on the next refresh; the master is created from the template in
`filing_downloader/guide.py` if it is missing.

When the template gains a new `## ` section, the next add, rebuild or
refresh inserts it into the existing master (in template order) and prints
`Master guide: added ...`. Sections already in the master are never
touched, so hand edits survive. To switch a section off, keep its heading
and empty its body; deleting the heading brings it back.

A full rewrite works differently. The template carries a version stamp
(`<!-- guide-version: 2 -->`). A master with an older stamp, or none, is
saved beside it as `_RESEARCH_GUIDE_v<n>_backup_<date>.md` and replaced, and
the run prints `Master guide: replaced ...`. Keep the stamp line when you
edit the master. To push the master into every folder straight away, without
waiting for the weekly refresh, run `python downloader.py guide`.

The index also lists the files
already in `Memos & Theses`, `Earnings\Prep`, `Earnings\Reaction` and
`Models` so a new conversation knows its prior work.
They are for after its own read of the evidence, not before.

## Tiers

| Tier | What you get | For |
| --- | --- | --- |
| `light` | folder, `_Links.md`, XBRL financials time series, index routing everything else to Quartr | watchlist names you are not deep in |
| `full` | the above plus 10-K / 10-Q sections, proxy sections, earnings releases | names you research |

A ticker can start light and be upgraded later with `add TICKER --full`.

## Folder convention

```
Tickers\
  _RESEARCH_GUIDE.md           master guide, copied into every ticker folder
  _refresh_log.txt             one line per ticker per refresh
  NVDA - NVIDIA Corp\
    RESEARCH_GUIDE.md            routing: local vs Quartr vs web, where to write outputs
    _ticker.json                 profile: tier, sections, years, last run, accession manifest
    _Links.md
    Claude Project Knowledge\    the corpus (add this folder's parent to the project)
      NVDA_00_INDEX.md           read first: files, as-of date, what is in Quartr instead
      NVDA_00_Financials_Timeseries.md
      NVDA_FYE2026-01-25_10-K_07_MDA.md ...
    Models\  Memos & Theses\  Earnings\Prep\  Earnings\Reaction\
```

Older ticker folders may still carry a `Filings\` folder of raw text from the
retired raw-archive mode. It is never touched or recreated.

## What the corpus contains (full tier)

Caps are by count (`config.CORPUS_LIMITS`): 2 annual reports, 4 quarterlies,
1 proxy, 4 earnings releases. Each filing is split by section into its own
Markdown file with YAML front matter (ticker, form, period end, filed,
accession, source URL). Risk factors are condensed to headings plus first
sentence; MD&A is verbatim; notes are kept in full for the newest reports.
From the proxy, the pay and ownership sections are kept uncut, with their tables,
footnotes and appended plans; board, meeting and auditor sections are left out.
Charts are pictures, so a note marks where each one was.

In file names, `FYE` and `QE` are the period end of a 10-K or 10-Q, `REL` is
the date a release was filed, and `FILED` is the date a proxy was filed. The time
series is in millions throughout, in the currency the company reports in.

## Source routing (what the project should do)

1. Corpus first: index, financials, MD&A, notes, proxy.
2. Quartr for transcripts, slides, other 8-Ks, peers, anything after the
   as-of date.
3. Exa or web for the outside view.

Alongside these, my own notes and Current view in Open Brain (stock folder
`$ticker`), treated as views, not facts, and opened only after an own read of
the evidence (see Order of work in the guide).

`claude_project_instructions.md` has the one-time account preference that
points every project at its `RESEARCH_GUIDE.md`, so no project needs pasted
instructions, plus an optional ticker-free backup prompt. Add the ticker
folder itself as context, not just `Claude Project Knowledge`, or the guide
is left out.

## Development

```bash
python -m pytest -q
```

Package layout: `filing_downloader/` with `edgar.py` (SEC client),
`profile.py`, `scaffold.py`, `cli.py`, and `corpus/` (HTML conversion,
splitters, financials, index, extraction check in `verify.py`, build driver). `downloader.py` is a thin shim.

Roadmap: Phase 3 foreign filers (20-F, 40-F, 6-K); Phase 4 amendments,
broader 8-K coverage, keep-original-HTML option.
