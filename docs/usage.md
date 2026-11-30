# Usage

Getting a Strong CSV export into strong-data, and reading it back.

## Appearance

The app is available in a light and a dark theme. It starts from your operating
system setting and keeps following it until you use the sun or moon button in the
header, which pins a theme for that browser. The choice is stored only in that
browser, so it survives restarts but is not tied to your account.

The interface is in English and Swedish as well, and the two are chosen in the
account menu. Picking a language in the selector applies it immediately; the
Change button appears only when JavaScript is unavailable. A first visit is
English whatever the browser's `Accept-Language` asks for, and only the selector
changes it: it keeps the page you are on, query string and all, so filters, the
page number and a custom date range survive the switch. The choice is stored in
the `django_language` cookie for that browser, not on the account, and a cookie
that names a language the site does not offer is read as English. The login page
follows the language that browser last chose.

Display numbers follow the language — `1 234,5` and `72,4` in Swedish, `1,234.5`
and `72.4` in English — and so do the month and weekday names in reports and chart
copy, which read `3 jun 2026` and `mån` in Swedish. Table dates stay ISO in both
languages, and the admin and the API stay English.

## The account menu

The user button in the header opens the account menu: **Tokens**, the **API
reference**, **Admin** for staff accounts, the language selector and **Log out**.
Logging out is a form, so a link cannot sign you out by accident. The menu closes
when you press Escape or click outside it, and it works with JavaScript
disabled.

## Accounts

Accounts are created by an administrator; see [accounts](deployment.md#accounts)
for how the first one is made. Log in at `/accounts/login/` with the credentials
you were given. Every page needs a session, and you only ever see your own
imports, corrections and tokens.

## Import an export

Strong has no API for training history, so its CSV export is the only way in. The
imports page repeats these steps where you need them.

1. **In the Strong app**, open your profile or its settings, choose **Export
   workouts** (some versions call it **Export data**) and save the CSV.
2. **Imports** (`/imports/`) — choose the file, or drag it onto the page. It must be
   the CSV Strong exports, at most 10 MB and at most 100,000 rows; columns the app
   does not read are ignored. Choosing it opens the preview.
3. **Preview** (`/preview/`) — check the sessions, a sample of sets, and any
   warnings, then choose *Confirm import*. The sessions table lists the newest 200
   sessions of the file while the counts at the top are always the true totals.
   Confirming imports the whole file, not only the sampled sets. *Cancel* throws
   the preview away and nothing is imported; uploading again replaces the pending
   preview. An unconfirmed preview expires after one hour.
4. **Sessions** (`/sessions/`) — the imported sessions, newest first, 25 per page.
   Open a row to see its sets.

![The preview page: the sessions in the file and a sample of their sets, before anything is written](images/import-preview.png)

### Confirming merges into your stored data

An import **never deletes and never overwrites a set**: sessions and sets that are
not stored yet are inserted, and stored weights, reps and times are kept as they
are. The one session-level value an import may change is the duration of a session
that is already stored — it is filled in when it was missing, and raised when the
file records a longer one, so training time stops being short. Re-importing the
same export changes nothing, and a partial or older export is safe — it adds what
is missing and never removes anything that is not in the file.

The preview's skipped set count includes sets already stored and repeated rows
in the file.

What a re-import does with changes you made in Strong:

| Change in Strong | After re-import |
| --- | --- |
| Added a workout or sets | They are added |
| Edited a set (weight, reps, …) | The stored values win; the preview reports how many stored sets differ from the file |
| A session in the file carries a longer duration, or one where none was stored | Training time for that session is filled in or raised; the preview shows the total and up to 20 examples before you confirm |
| Deleted a workout | It stays stored — imports never delete. Use *Delete this session* inside the session on `/sessions/` (with undo), or *Delete all sessions* to remove everything |
| Deleted or inserted a set mid-workout | The shifted sets import as extra rows |
| Renamed an exercise or a workout | Its sets, or the whole session, import again as new rows; the old rows stay |
| Same workout name twice on one day | Treated as one session; the longest duration wins and the preview warns about the conflict |
| One workout that crosses midnight | Split into two sessions, one per day, each carrying the workout's full duration |

Muscle-group corrections are stored per exercise name and survive imports,
including corrections for exercises the new export does not contain.

## Warnings

Some files are rejected at upload; individual bad rows are reported on the preview
and skipped or blanked instead of failing the import.

| Problem | Result |
| --- | --- |
| Missing required columns, empty or unreadable file, no importable rows | Rejected at upload |
| More than 100,000 data rows | Rejected at upload |
| Invalid date, both the workout and exercise name missing, invalid set order or reps | Row skipped, warning |
| Negative weight | Row skipped, warning |
| Invalid weight, distance or seconds | Stored empty, warning |
| Negative distance or seconds | Stored empty, warning |
| RPE outside 6.0–10.0 or not in 0.5 steps | Stored empty, warning |
| Duration that cannot be parsed | Stored empty |

A row is skipped only when both names are missing. If just one is missing it is
imported as `Workout` or `Unknown`, without a warning, so check the preview for
those names.

Warnings are grouped by cause with a count, and each group lists the first 20 CSV
line numbers affected. A `Weight` of `0` is bodyweight, exactly like an empty
`Weight`: no weight is stored, it adds no volume, and it appears in bodyweight
records.

![The preview with four warnings grouped by cause above the sessions in the file](images/import-warnings.png)

## Sessions

`/sessions/` lists your sessions newest first with date, workout, program and
totals. Open a row for its sets with weight, reps, RPE, volume and estimated 1RM,
grouped per exercise with set numbering restarting at 1 for each exercise. It
shows what is stored now: everything you have ever imported, merged.

Three filters narrow the list: text matching the workout *or* an exercise name, a
program dropdown, and an optional date range. They combine, apply to whole
sessions (a matched session still shows all of its sets) and survive paging;
*Clear* removes them. Search is a case-insensitive substring match on the stored
names, so a search does not fold scripts and a hiragana query does not find a
katakana exercise name.

Each session has a *Delete this session* button. The *Recently deleted sessions*
list shows an *Undo delete* button for each available backup, newest first. Undo
is available in the sign-in session that deleted the workout. Signing out clears
the list. Backups expire after 24 hours by default or when the container
restarts. If a session has been re-imported, undo merges the backup using that
session's import time zone and fills a missing duration from the backup.
If the database is busy, try the delete or undo again. *Delete all sessions* at
the bottom of the page deletes every session and set for your account after a
second confirmation.
Corrections and tokens are kept, so a later import reuses your corrections instead
of re-guessing them.

The pager numbers the pages around the one you are on, and printing from the
browser expands every session, drops the navigation and prints on a white sheet
even when you use the dark theme.

There is nothing to export from the app: the Strong CSV is the export format,
and importing the same file again changes nothing.

## Reports

`/reports/` turns the stored history into training totals and trends. Reports and
the API show the same numbers.

![The reports page: headline totals, training load, muscle balance, consistency, records and the yearly comparison](images/reports.png)

### Sections

The report is split into five sections, one URL each, switched with the pill nav
under the page heading. The current section is highlighted and marked as the
current page for screen readers, and every pill carries the range, metric,
program and focus year, so switching a section never loses the filters.

| Section | URL | What it holds |
| --- | --- | --- |
| Overview | `/reports/` | Headline totals and one card per section below |
| Time | `/reports/time/` | Workouts per week and this year vs previous |
| Progress | `/reports/progress/` | Set progress and training load |
| Balance | `/reports/balance/` | Muscle balance and consistency |
| Records | `/reports/records/` | Best lifts & PRs |

The overview repeats the headline totals and then one card for each of the other
four sections: its name links to the section, a headline fact gives the number
that section is about (the focus year's workouts, the number of exercises with
sets and the biggest gain, the muscle group with the largest share of sets, the
new PRs or the best lift), and one muted line adds the detail. Those numbers come
from the same queries as the section pages, so the overview and the detail never
disagree, and each section page only runs the queries its own cards need.

### Range and filters

The range chips select `Last 7 days`, `30 days`, `90 days`, `1 year`, `All time`
or `Custom` (the default is 90 days). The program dropdown narrows every block to
one stored program; *All programs* clears it. Both survive the training-load
switch, the focus year and a section change, and the whole state is in the URL,
so a view can be bookmarked. No JavaScript is needed: the program form has an
*Apply* button, which the browser script hides when it is available so changing
the dropdown applies at once.

*Custom* opens a small date picker from the chip. Both dates are inclusive, and
the end is clamped to today, so a window that runs into the future stops at
today. When the dates cannot be used, the page shows the 90-day default with a
notice naming the reason, marks the 90-day chip as the current one, and keeps the
dates you typed in the picker so you can correct them: a missing or unreadable
date, *From* after *To*, or a start in the future says *From has to be on or
before To and not in the future*, and a window longer than the
[five-year limit](api.md#validation-guardrails) says *That window is longer than
the five-year limit*. When the window does apply, the chip also names the period
it resolved to. Choosing any other chip drops the dates.

Ranges are exact, not rounded to whole weeks or months. A week or month that only
partly overlaps the range is drawn dimmer and marked *partial* (or *in progress*
for the current one), but no set is left out of the totals. The *All time* range
is fetched one calendar year at a time, so it works for histories longer than the
[five-year limit](api.md#validation-guardrails).

### Blocks

Each block below sits on its own section.

#### Overview

- **Headline totals** — sessions, volume in tonnes, training time, sets and
  sessions per week for the selected window, each compared with the immediately
  preceding window of the same length. A percentage against a zero previous value
  is shown as `—`; *All time* has no comparison.

#### Time

- **Workouts per week** — one bar per ISO week of the focus year, picked with the
  year chips in the card head. Switching year, range, metric or program keeps the
  page where it was instead of jumping to the top; without JavaScript the browser
  reloads to the top as usual. Only the focus year is drawn, and its current week is
  dimmer while it runs, so the chips do the comparing rather than overlapping lines.
  Nothing is weighted: a week counts sessions, so a week you skipped is a gap
  rather than a dip in tonnage that says nothing about the training. Weeks are ISO
  weeks, so January 1 always falls in week 1 of its own year. For the current year
  the footer shows year to date, the same point last year, a projection and the
  workouts needed per week to match last year; the projection is withheld until at
  least four weeks of the year have elapsed. An earlier focus year is a full year
  with its own total and change, and no projection. *Workouts by year* compares the
  focus year with up to two earlier years: total, average per week and best week.
- **This year vs previous** — cumulative volume for the focus year and up to two
  earlier years with data, one line per year, with a month-by-month table and the
  yearly totals. It uses the same focus year as the card above, so the two always
  describe the same year. For the current year the footer shows year to date, the
  same point last year, a projection and the volume needed per week to match last
  year; the projection is withheld until at least four weeks of the year have
  elapsed. An earlier focus year is a full year with its own total and change, and
  no projection.

#### Progress

- **Set progress** — one row per exercise with sets in the period: sessions and
  sets, the heaviest set of the period with its date, the change from the first
  session to the last, when the set last changed and in which direction, and the
  best estimated 1RM with its date. A "set" here is the set's total weight,
  `weight_kg * reps`, so a set of 80 kg × 5 counts as 400 kg and progress shows as
  that number rising. Bodyweight exercises count reps instead. Rows are ordered by
  number of sets. Each name opens the exercise report.
- **Training load** — volume, sessions or hours per week or month. Weekly ranges
  with at least eight buckets add a four-bucket moving average. *Show the numbers*
  repeats the same data as a table.

#### Balance

- **Muscle balance** — share of sets per muscle group, using your corrections.
  The top eight groups are shown and the tail is folded into `Other`, together
  with any exercise that has no mapping. The bar is the share of sets and the
  secondary text is volume, so a high-set bodyweight group still ranks correctly.
- **Consistency** — a calendar heatmap of sessions per day (capped at 53 weeks,
  with the current streak and the number of distinct training days), plus sessions
  per weekday. Hover a cell for its date and count; both have a text table.

#### Records

- **Best lifts & PRs** — the best estimated 1RM per exercise for strength and the
  best reps for bodyweight, top six of each. `NEW PR` means the range's best
  strictly beats everything before `start`; a first record says *First recorded*;
  a tie is neither. Each row opens the exercise report. Going back from an
  exercise report returns to the overview with the same range, metric, program
  and focus year.

### Definitions

Volume is the stored set volume (`weight_kg * reps`), so a bodyweight set adds no
volume. Estimated 1RM uses Epley's formula, [as the API does](api.md#derived-fields). A *PR* is strictly
better than the best set before the selected period; *best in period* alone is not
labelled a PR. Streaks count consecutive calendar days with at least one session;
*current* is shown only when the latest training day is today or yesterday.
Training days are distinct dates, not sessions.

### Exercise reports

The drill-down at `/reports/exercise/<name>/` follows the same range and program
chips. It plots the best estimated 1RM per session (or max reps when the exercise
has no weighted sets) and, below it, the set total weight of the heaviest set in
each session, which is the series that shows whether the work per set is going up.
Bodyweight exercises get the first chart only. The page also lists the best set at
each rep count in the period, and repeats the per-session numbers as a table. An exercise with no sets in the range
shows an empty message instead of a 404; an unknown or foreign exercise name is a
404.

### Printing

Printing from the browser hides the toolbar and chart switches, opens the data
tables and keeps cards together, so the page prints as a readable report. A PDF
is the browser's print-to-PDF output; there is no separate PNG or CSV export.

## Muscles

Each new exercise name gets a guessed muscle group at import. Correct guesses on
`/muscles/`: a correction applies to that exercise name for your account and is
preserved by later imports.

![The muscles page: one row per exercise with the guessed or corrected muscle group, and a search box](images/muscles.png)

The page lists 100 names at a time; edit the rows you want and choose *Save all*,
which appears once anything differs from what is stored and saves the rows on that
page. Rows holding unsaved changes are marked until you save or *Cancel* them.
*Cancel* reverts the page. A search box narrows the list by exercise name and
survives paging and saving.

Each row offers the guessed groups plus every group you already use, so a group
you invented earlier is one click away. *Custom…* accepts any name (for example
`Forearms`), and names match case-insensitively, so `chest` is stored as `Chest`
rather than as a second group. A *Custom groups* card lists the groups you named
and how many exercises use each; deleting one reverts those exercises to the
guessed group. Guessed groups are not listed, because the next import would bring
them back. Exercises the guess cannot place are grouped under `Other`; the guess
matches English exercise names, so names in other languages usually need
correcting by hand.

## API tokens

The API is read-only and authenticated with a bearer token, created on `/tokens/`, which
is in the account menu:
give it a name, copy the secret when it is shown (it is displayed once) and
optionally set an expiry. Revoke a token at any time; revocation takes effect on
the next request.

![The tokens page: named tokens with prefix, creation date, expiry and status](images/tokens.png)

```sh
curl -fsS -H "Authorization: Bearer <secret>" \
  https://workouts.example.com/api/v1/summary
```

The interactive reference is at `/api/v1/docs` once you are logged in, linked from the
account menu. [API](api.md)
covers what the schema cannot express: authentication, the response envelope,
guardrails and every derived number.
