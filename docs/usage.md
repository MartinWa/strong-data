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

### Importing from an iPhone

Strong's export ends in the iOS share sheet, so the phone can import without a
computer in between. Two ways, both on the phone:

**Through Safari.** Share the export, choose *Save to Files*, then open `/imports/`
in Safari, choose the saved file and confirm the preview as usual. No token needed
beyond the login you already have.

**With a Shortcut, one tap from the share sheet.** A Shortcut can post the file to
`POST /api/v1/imports` and appears in the same share sheet next to *Save to Files*:

1. On `/tokens/`, create a token named `iPhone import` and copy the secret.
2. In the Shortcuts app, create a shortcut, open its settings with the (i) button,
   turn on *Show in Share Sheet* and let it accept **Files** — add **Text** as well
   if the export reaches the sheet as text.
3. Add *Get Contents of URL* with the URL `https://your-host/api/v1/imports`, method
   **POST**, request body **Form**, one field of type **File** named `csv_file` whose
   value is *Shortcut Input*.
4. Add a header `Authorization` with the value `Bearer <secret>`.
5. *Shortcuts does not treat an HTTP error as a failure*, so add the steps that do:
   after *Get Contents of URL*, add **Get Dictionary Value** for `error` in
   *Contents of URL*, then **If** it *has any value* → **Show Alert** whose text is
   **Get Dictionary Value** for `message` in *Dictionary* (the `error` dictionary
   the previous step produced), and in the **Otherwise** branch add **Show Result**
   on *Contents of URL* so the added and skipped counts appear. Without the *If*, a
   wrong or expired token, or a rejected file, finishes silently with a checkmark.
6. Export from Strong, share the CSV, pick the shortcut. It shows the counts, or
   alerts with the server's message for a rejected file.

The shortcut skips the preview, which is why it needs its own token: revoking that
token on `/tokens/` stops the shortcut and leaves everything else working. The
secret lives in the shortcut on the phone, so treat the phone as you treat the
token. See [API](api.md#import) for the response and the error codes.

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

### Sections

The report is split into five sections, one URL each. Every page names its own
section in the heading and in the browser tab, and the pill nav under the heading
switches between them. The current section is highlighted, and on the exercise
drill-down the section you came from is marked as your location rather than as the
current page. The links carry the range, program and record type across sections,
and so does the *Reports* link in the top bar.

| Section | URL | What it holds |
| --- | --- | --- |
| Overview | `/reports/` | Headline totals, this year vs previous and section highlights |
| Time | `/reports/time/` | Workouts per week and consistency |
| Progress | `/reports/progress/` | Set progress and training load |
| Balance | `/reports/balance/` | Muscle balance |
| Records | `/reports/records/` | Best lifts & PRs |

The overview repeats the headline totals and then one card for each of the other
four sections: its name links to the section, a headline fact gives the number
that section is about (workouts in the selected range, the number of exercises with
sets and the biggest gain, the muscle group with the largest share of sets, the
new PRs or the best lift), and one muted line adds the detail. Those numbers come
from the same queries as the section pages, so the overview and the detail never
disagree, and each section page only runs the queries its own cards need.

### Range and filters

The range chips select `Last 7 days`, `30 days`, `90 days`, `1 year`, `All time`
or `Custom` (the default is 90 days). The program dropdown narrows every block to
one stored program. Choose *All programs* to clear it. The URL records the
filters, so a view can be bookmarked. The dropdown applies changes immediately
when JavaScript is available. Otherwise, use the *Apply* button.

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

Totals cover the exact selected dates, including any parts of a week at either
end of the range. *All time* supports histories longer than the
[five-year limit](api.md#validation-guardrails) by fetching long daily series in
calendar-year chunks.

### Blocks

#### Overview

- **Headline totals** — sessions, volume in tonnes, training time, sets and
  sessions per week for the selected window, each compared with the immediately
  preceding window of the same length. A percentage against a zero previous value
  is shown as `—`; *All time* has no comparison.
- **This year vs previous** — cumulative weight or workout count for up to three
  calendar years with data, through the current year. The chart uses the selected
  program and includes a month-by-month table and yearly totals. The footer shows
  the current year to date and the same point last year. Once four weeks of the
  year have elapsed, it also shows the projected year-end figure and the amount
  per week needed to match last year. The toggle in the card head switches the
  chart, the month table and the footer from total weight to the number of
  workouts; the yearly totals table always lists both. The URL records the choice
  as `metric=sessions`.

#### Time

- **Workouts per week** — sessions in the selected range, grouped into weeks
  starting on Monday. Weeks with no workouts leave gaps. The footer shows the
  total, the weekly rate based on the exact number of selected days, and the
  highest count in any week.
- **Consistency** — a calendar heatmap of sessions per day (capped at 53 weeks,
  with the current streak, the longest streak and the number of distinct training
  days in the range), plus sessions per weekday. Streaks read your whole history,
  so a week-long range still shows a streak that started weeks ago. Hover a cell
  for its date and count. Both views have a text table.

#### Progress

- **Set progress** — one row per exercise with sets in the period: sessions and
  sets, the total tonnage in the period, the heaviest set of the period with its
  date, the change from the first session to that best set, when the set last
  changed and in which direction, and the best estimated 1RM with its date. A
  "set" here is the set's total weight, `weight_kg * reps`, so a set of 80 kg × 5
  counts as 400 kg and progress shows as that number rising. Bodyweight exercises
  count reps instead and have no tonnage. Click a column heading to sort by it:
  numbers go high to low, the exercise name goes A to Z, and the arrow marks the
  column in use. The change column ranks weighted exercises above bodyweight ones,
  since a percentage and a rep gain are not the same scale. Each name opens the
  exercise report.
- **Training load** — total tonnage on each training day, with a moving average
  over four training days. *Show the numbers* lists the daily tonnage in a table.

#### Balance

- **Muscle balance** — share of sets per muscle group, using your corrections.
  The stacked bar includes every group. The legend shows each group's share,
  set count and tonnage. `Other` contains sets from exercises without a mapping.

#### Records

- **Best lifts & PRs** — the best estimated 1RM per exercise for strength and the
  best reps for bodyweight, top six of each; the heading says which number the
  list shows. Use the *Strength* and *Bodyweight* pills to switch the list.
  `NEW PR` means the range's best strictly beats everything before `start`. A
  first record says *First recorded*, but only when you have training before the
  range to compare against: with *All time* there is nothing earlier, so no badge
  is shown. Each row opens the exercise report.

### Definitions

Volume is the stored set volume (`weight_kg * reps`), so a bodyweight set adds no
volume. Estimated 1RM uses Epley's formula, [as the API does](api.md#derived-fields). A *PR* is strictly
better than the best set before the selected period; *best in period* alone is not
labelled a PR. Streaks count consecutive calendar days with at least one session;
*current* is shown only when the latest training day is today or yesterday.
Training days are distinct dates, not sessions.

### Exercise reports

The drill-down at `/reports/exercise/<name>/` follows the same range and program
filters. Its section navigation marks the section you opened it from as your
location, and switching exercises keeps the filters: a pill row up to eight
exercises in the range, a *Switch exercise* list above that. The page plots
the best estimated 1RM per session (or max reps when the exercise
has no weighted sets) and, below it, the set total weight of the heaviest set in
each session, which is the series that shows whether the work per set is going up.
Bodyweight exercises get the first chart only. The page also lists the best set at
each rep count in the period, and repeats the per-session numbers as a table.
An exercise with no sets in the range shows an empty message. An unknown or
foreign exercise name returns a 404.

### Printing

Printing from the browser hides the toolbar and navigation, opens the data
tables and keeps cards together, so the page prints as a readable report. It
prints the section you are on, and the heading names it. A PDF is the browser's
print-to-PDF output; there is no separate PNG or CSV export.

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

The API is authenticated with a bearer token, created on `/tokens/`, which
is in the account menu:
give it a name, copy the secret when it is shown (it is displayed once) and
optionally set an expiry. Revoke a token at any time; revocation takes effect on
the next request. One token reads your data over the API and also imports a CSV
export, which is what an iPhone Shortcut uses; see *Importing from an iPhone*.

![The tokens page: named tokens with prefix, creation date, expiry and status](images/tokens.png)

```sh
curl -fsS -H "Authorization: Bearer <secret>" \
  https://workouts.example.com/api/v1/summary
```

The interactive reference is at `/api/v1/docs` once you are logged in, linked from the
account menu. [API](api.md)
covers what the schema cannot express: authentication, the response envelope,
guardrails and every derived number.
