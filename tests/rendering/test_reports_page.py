import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from workouts.reports import build_report, format_tonnes, short_date, week_slots
from workouts.services import import_workouts_csv

HEADER = "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
SECTIONS = (
    ("reports", "Overview", "/reports/"),
    ("report_time", "Time", "/reports/time/"),
    ("report_progress", "Progress", "/reports/progress/"),
    ("report_balance", "Balance", "/reports/balance/"),
    ("report_records", "Records", "/reports/records/"),
)
SECTION_NAMES = [name for name, _, _ in SECTIONS]
SECTION_PATHS = [path for _, _, path in SECTIONS]
CARRY_QUERY = "?range=1y&program=Push%20Day&kind=bodyweight"
CARRY_HREF = "?range=1y&amp;program=Push+Day&amp;kind=bodyweight"


def row(day, workout, duration, exercise, order, weight, reps):
    weight_text = "" if weight is None else str(weight)
    return f"{day} 09:00:00,{workout},{duration},{exercise},{order},{weight_text},{reps},0,0,8\n"


def report_csv(today):
    rows = [
        row(today, "Push Day #1", "54m", "Bench Press (Barbell)", 1, 80, 5),
        row(today, "Push Day #1", "54m", "Pull Up", 2, None, 8),
        row(today - timedelta(days=1), "Pull Day #2", "1h 2m", "Seated Row (Cable)", 1, 60, 10),
        row(today - timedelta(days=1), "Pull Day #2", "1h 2m", "Pull Up", 2, None, 10),
        row(today - timedelta(days=3), "Push Day #2", "45m", "Bench Press (Barbell)", 1, 85, 5),
        row(today - timedelta(days=3), "Push Day #2", "45m", "Squat (Barbell)", 2, 100, 5),
        row(today - timedelta(days=30), "Push Day #3", "50m", "Bench Press (Barbell)", 1, 75, 5),
        row(today - timedelta(days=60), "Pull Day #1", "40m", "Seated Row (Cable)", 1, 60, 8),
        row(date(today.year - 1, 6, 1), "Push Day", "40m", "Bench Press (Barbell)", 1, 70, 5),
        row(date(today.year - 2, 6, 1), "Push Day", "40m", "Bench Press (Barbell)", 1, 65, 5),
        row(date(today.year - 2, 6, 2), "Legacy", "30m", "Squat (Barbell)", 1, 80, 5),
    ]
    return HEADER + "".join(rows)


@pytest.fixture
def report_user(db):
    user = get_user_model().objects.create_user(username="report-user", password="x")
    import_workouts_csv(user, report_csv(timezone.localdate()))
    return user


@pytest.fixture
def signed_in(client, report_user):
    client.force_login(report_user)
    return client


def nav_block(content):
    return content.split('<nav class="report-nav"', 1)[1].split("</nav>", 1)[0]


def range_pills(content):
    return content.split('aria-label="Date range"', 1)[1].split("</span>", 1)[0]


@pytest.mark.parametrize("name,label", [(name, label) for name, label, _ in SECTIONS])
def test_each_section_names_itself_in_the_title_and_the_heading(signed_in, name, label):
    content = signed_in.get(reverse(name)).content.decode()
    assert f"<title>{label} — Reports — strong-data</title>" in content
    assert f"<h1>{label}</h1>" in content


def test_the_header_reports_link_keeps_the_filters(signed_in):
    content = signed_in.get(reverse("report_time") + CARRY_QUERY).content.decode()
    assert 'href="/reports/?range=1y&amp;program=Push+Day&amp;kind=bodyweight"' in content


def test_a_section_query_redirects_to_that_section(signed_in):
    response = signed_in.get(reverse("reports") + "?section=time&range=1y")
    assert response.status_code == 302
    assert response["Location"] == "/reports/time/?range=1y"


@pytest.mark.parametrize("name", SECTION_NAMES)
def test_every_section_requires_login(client, name):
    response = client.get(reverse(name))
    assert response.status_code == 302
    assert reverse("login") in response["Location"]


@pytest.mark.parametrize("name", SECTION_NAMES)
def test_site_nav_marks_reports_active_on_every_section(signed_in, name):
    content = signed_in.get(reverse(name)).content.decode()
    marker = "page" if name == "reports" else "true"
    assert f'href="/reports/?range=90d" class="active" aria-current="{marker}"' in content


def test_nav_marks_reports_active_on_the_drill_down(signed_in):
    drill = signed_in.get(reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"}))
    assert drill.status_code == 200
    assert 'href="/reports/?range=90d" class="active" aria-current="true"' in drill.content.decode()


@pytest.mark.parametrize("name", SECTION_NAMES)
def test_the_pill_nav_marks_its_own_section_current(signed_in, name):
    content = signed_in.get(reverse(name) + CARRY_QUERY).content.decode()
    nav = nav_block(content)
    assert nav.count('class="segmented-item') == len(SECTIONS)
    assert nav.count('aria-current="page"') == 1
    for section, label, path in SECTIONS:
        href = path + CARRY_HREF
        if section == name:
            assert (
                f'class="segmented-item is-current" href="{href}" aria-current="page">{label}<'
                in nav
            )
        else:
            assert f'class="segmented-item" href="{href}">{label}<' in nav


@pytest.mark.parametrize("name", SECTION_NAMES)
def test_the_toolbar_submits_to_the_current_section(signed_in, name):
    content = signed_in.get(reverse(name)).content.decode()
    assert (
        f'class="report-toolbar filters" method="get" action="{reverse(name)}" data-filter-form'
        in content
    )


def test_default_state_uses_ninety_days(signed_in):
    response = signed_in.get(reverse("reports"))
    assert response.status_code == 200
    content = response.content.decode()
    assert response.context["range_key"] == "90d"
    assert 'name="range" value="90d"' in content
    assert (
        'class="segmented-item is-current" href="?range=90d" aria-current="true">90 days' in content
    )
    assert 'name="metric"' not in content
    assert 'name="year"' not in content


def test_range_links_keep_the_other_parameters(signed_in):
    content = signed_in.get(reverse("reports") + CARRY_QUERY).content.decode()
    assert 'href="?range=7d&amp;program=Push+Day&amp;kind=bodyweight"' in content
    assert 'name="range" value="1y"' in content
    assert 'name="kind" value="bodyweight"' in content
    assert 'value="Push Day" selected' in content
    assert 'type="submit">Apply' in content
    assert 'name="metric"' not in content


def test_program_filter_changes_the_page_and_preserves_state(signed_in):
    response = signed_in.get(reverse("reports") + "?range=90d&program=Pull%20Day")
    assert response.status_code == 200
    assert response.context["selected_program"] == "Pull Day"
    assert response.context["summary"]["sessions"] == 2
    assert response.context["range_key"] == "90d"


def test_the_training_load_has_no_metric_switch(signed_in):
    response = signed_in.get(reverse("report_progress") + "?metric=time")
    assert response.status_code == 200
    content = response.content.decode()
    assert 'name="metric"' not in content
    assert 'aria-label="Training load metric"' not in content
    assert "Hours per week" not in content


def test_kpis_and_previous_window_deltas(signed_in):
    response = signed_in.get(reverse("reports") + "?range=30d")
    context = response.context
    summary = context["summary"]
    assert (summary["sessions"], summary["sets"]) == (3, 6)
    assert summary["volume_kg"] == 1925.0
    assert summary["hours"] == 2.68
    delta = context["kpis"][0]["delta"]
    assert delta["text"] == "↑ 200%"
    assert delta["aria"] == "up 200 percent versus the previous 30 days"
    content = response.content.decode()
    assert "1.9 t" in content
    assert "↑ 200%" in content


@pytest.mark.parametrize("name", SECTION_NAMES)
def test_range_without_sessions_offers_way_back_and_hides_blocks(signed_in, name):
    content = signed_in.get(reverse(name) + "?range=30d&program=Legacy").content.decode()
    assert "No sessions in" in content
    assert "Show all time" in content
    assert "Clear program" in content
    assert "report-kpis" not in content
    assert "report-card" not in content
    assert "report-fact" not in content


def test_an_unknown_program_with_all_time_still_renders(signed_in):
    response = signed_in.get(reverse("report_time") + "?range=all&program=Nope")
    assert response.status_code == 200
    assert response.context["range"]["start"] is None
    assert response.context["range_empty"] is True
    assert "No sessions in" in response.content.decode()


@pytest.mark.parametrize("name", SECTION_NAMES)
def test_no_sessions_at_all_shows_the_imports_call_to_action(client, db, name):
    user = get_user_model().objects.create_user(username="empty", password="x")
    client.force_login(user)
    content = client.get(reverse(name)).content.decode()
    assert "No sessions yet." in content
    assert "Import CSV export" in content
    assert "report-toolbar" not in content
    assert "<svg" in content
    assert nav_block(content).count('class="segmented-item') == len(SECTIONS)


def test_the_overview_links_each_highlight_to_its_section(signed_in):
    response = signed_in.get(reverse("reports"))
    content = response.content.decode()
    assert content.count('<div class="report-grid report-grid-2x2">') == 1
    block = content.split('<div class="report-grid report-grid-2x2">', 1)[1].split(
        '<div class="report-grid">', 1
    )[0]
    highlights = response.context["overview_highlights"]
    assert [item["key"] for item in highlights] == ["time", "progress", "balance", "records"]
    assert block.count('class="report-fact"') == len(highlights)
    paths = {name.removeprefix("report_"): path for name, _, path in SECTIONS}
    for item in highlights:
        assert f'<h2><a href="{escape(item["url"])}">{item["label"]}</a></h2>' in block
        assert item["fact"]
        assert item["url"].startswith(paths[item["key"]])


def test_the_overview_facts_come_from_the_section_cards(signed_in):
    facts = {
        item["key"]: item
        for item in signed_in.get(reverse("reports")).context["overview_highlights"]
    }

    weekly = signed_in.get(reverse("report_time")).context["weekly"]
    period = weekly["chart"]["aria_label"].removeprefix("Workouts per week from ")
    assert weekly["sessions"] in facts["time"]["fact"]
    assert facts["time"]["fact"].endswith("in " + period)
    assert facts["time"]["detail"].startswith(weekly["per_week"])

    progress = signed_in.get(reverse("report_progress")).context["set_progress"]
    assert facts["progress"]["fact"].startswith(str(progress["count"]))
    gain = progress["gain"]
    assert gain["exercise"] in facts["progress"]["detail"]
    assert gain["text"] in facts["progress"]["detail"]

    muscle = signed_in.get(reverse("report_balance")).context["muscle"]
    top = muscle["items"][0]
    assert top["label"] in facts["balance"]["fact"]
    assert f"{top['share']}%" in facts["balance"]["fact"]

    strength = signed_in.get(reverse("report_records")).context["best_lifts"]
    other_kind = reverse("report_records") + "?kind=bodyweight"
    bodyweight = signed_in.get(other_kind).context["best_lifts"]
    rows = strength["rows"] + bodyweight["rows"]
    prs = [row for row in rows if row["badge"] and row["badge"]["key"] == "pr"]
    assert facts["records"]["fact"].startswith(str(len(prs)))
    assert rows[0]["exercise"] in facts["records"]["detail"]
    assert rows[0]["detail"] in facts["records"]["detail"]
    assert rows[0]["value"] not in facts["records"]["detail"]


def test_custom_range_fills_the_date_inputs_and_the_pill(signed_in):
    response = signed_in.get(reverse("report_time") + "?range=custom&from=2025-01-01&to=2025-03-01")
    content = response.content.decode()
    assert response.context["range"]["key"] == "custom"
    assert response.context["range"]["start"] == date(2025, 1, 1)
    assert response.context["range"]["end"] == date(2025, 3, 1)
    assert "Custom · 1 Jan – 1 Mar 2025" in content
    assert 'id="range-from" type="date" name="from" value="2025-01-01"' in content
    assert 'id="range-to" type="date" name="to" value="2025-03-01"' in content
    assert 'name="range" value="custom"' in content
    assert 'href="?range=7d"' in range_pills(content)


def test_invalid_custom_dates_fall_back_without_a_label(signed_in):
    response = signed_in.get(reverse("reports") + "?range=custom&from=2025-03-01&to=2025-01-01")
    content = response.content.decode()
    assert response.context["range"]["key"] == "90d"
    assert response.context["range_notice"].startswith(
        "From has to be on or before To and not in the future"
    )
    assert "Custom · " not in content
    assert "report-kpis" in content


def test_a_missing_custom_date_leaves_its_input_empty(signed_in):
    response = signed_in.get(reverse("reports") + "?range=custom&from=&to=2025-03-01")
    content = response.content.decode()
    assert response.context["range"]["key"] == "90d"
    assert response.context["range"]["fallback"] == "invalid"
    assert 'id="range-from" type="date" name="from" value=""' in content
    assert 'id="range-to" type="date" name="to" value="2025-03-01"' in content


@pytest.mark.parametrize("name", SECTION_NAMES)
def test_an_invalid_custom_range_shows_the_default_and_keeps_the_attempt(signed_in, name):
    response = signed_in.get(
        reverse(name) + "?range=custom&from=2026-02-10&to=2025-01-01&program=Push%20Day"
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert response.context["range"]["key"] == "90d"
    assert response.context["range_notice"].startswith(
        "From has to be on or before To and not in the future, so this shows"
    )
    assert "From has to be on or before To and not in the future, so this shows" in content
    assert "five-year limit" not in content
    assert (
        'class="segmented-item is-current" '
        'href="?range=90d&amp;program=Push+Day" aria-current="true">90 days' in content
    )
    assert "Custom · " not in content
    assert 'name="range" value="custom"' in content
    assert 'name="from" value="2026-02-10"' in content
    assert 'name="to" value="2025-01-01"' in content
    assert 'id="range-from" type="date" name="from" value="2026-02-10"' in content
    assert 'id="range-to" type="date" name="to" value="2025-01-01"' in content


@pytest.mark.parametrize("name", SECTION_NAMES)
def test_a_too_long_custom_range_says_so_and_keeps_the_attempt(signed_in, name):
    response = signed_in.get(reverse(name) + "?range=custom&from=1990-01-01&to=2026-02-10")
    assert response.status_code == 200
    content = response.content.decode()
    assert response.context["range"]["key"] == "90d"
    assert response.context["range"]["fallback"] == "too_long"
    assert "That window is longer than the five-year limit, so this shows" in content
    assert "From has to be on or before To" not in content
    assert "Custom · " not in content
    assert 'name="range" value="custom"' in content
    assert 'name="from" value="1990-01-01"' in content
    assert 'name="to" value="2026-02-10"' in content
    assert 'id="range-from" type="date" name="from" value="1990-01-01"' in content
    assert 'id="range-to" type="date" name="to" value="2026-02-10"' in content


def test_bodyweight_only_range_draws_a_zero_axis_without_nan(client, db):
    user = get_user_model().objects.create_user(username="bodyweight", password="x")
    today = timezone.localdate()
    import_workouts_csv(
        user,
        HEADER + row(today, "Pull", "30m", "Pull Up", 1, None, 10),
    )
    client.force_login(user)
    response = client.get(reverse("report_progress") + "?range=30d")
    content = response.content.decode()
    assert response.status_code == 200
    assert "No volume in this period." in content
    assert "NaN" not in content
    assert "inf" not in content.lower().replace("in progress", "")


def test_partial_buckets_are_marked_in_the_chart(client, db, monkeypatch):
    pinned = date(2026, 12, 2)
    user = get_user_model().objects.create_user(username="partial-user", password="x")
    import_workouts_csv(user, report_csv(pinned))
    client.force_login(user)
    monkeypatch.setattr("workouts.views.timezone.localdate", lambda: pinned)

    content = client.get(reverse("report_time") + "?range=30d").content.decode()

    assert "bar-partial" in content
    assert "in progress" in content


def test_svg_charts_are_accessible_and_numeric(signed_in):
    content = signed_in.get(reverse("report_time")).content.decode()
    assert 'role="img"' in content
    assert 'aria-label="Workouts per week' in content
    for match in re.finditer(r'(?:x|y|width|height|points|dx|dy)="([^"]*)"', content):
        value = match.group(1).lower()
        assert "nan" not in value
        assert "inf" not in value
        assert "none" not in value


def test_the_training_load_chart_is_accessible_and_numeric(signed_in):
    content = signed_in.get(reverse("report_progress")).content.decode()
    assert 'role="img"' in content
    assert 'aria-label="Tonnage per training day' in content
    for match in re.finditer(r'(?:x|y|width|height|points|dx|dy)="([^"]*)"', content):
        value = match.group(1).lower()
        assert "nan" not in value
        assert "inf" not in value
        assert "none" not in value


def test_training_load_draws_one_bar_per_training_day(signed_in):
    card = signed_in.get(reverse("report_progress")).context["training_load"]
    bars = card["chart"]["bars"]
    rows = card["rows"]
    today = timezone.localdate()
    assert card["chart"]["kind"] == "bars"
    assert len(bars) == len(rows) == 5
    assert [row["date"] for row in rows] == [
        short_date(today - timedelta(days=offset)) for offset in (60, 30, 3, 1, 0)
    ]
    assert card["has_moving_average"] is True
    assert card["chart"]["has_line"] is True
    assert all(bar["height"] > 0 for bar in bars)


def test_training_load_skips_untrained_days_instead_of_dipping(signed_in):
    context = signed_in.get(reverse("report_progress")).context
    card = context["training_load"]
    days = (context["range"]["end"] - context["range"]["start"]).days + 1
    assert len(card["chart"]["bars"]) == 5 < days
    assert not card["chart"]["empty"]


def test_heatmap_is_capped_and_aligned(signed_in):
    content = signed_in.get(reverse("report_time") + "?range=all").content.decode()
    cells = content.split('class="heatmap-grid"', 1)[1].split("</div>", 1)[0]
    assert cells.count("heat-cell") % 7 == 0
    assert cells.count("heat-cell") // 7 <= 53
    assert "is-outside" in cells
    assert "Mon" in content
    assert "Sun" in content
    assert "Less" in content
    assert "More" in content


def test_heatmap_and_streaks_come_from_distinct_training_dates(signed_in):
    context = signed_in.get(reverse("report_time") + "?range=90d").context
    consistency = context["consistency"]
    assert consistency["streaks"]["days"] == 5
    assert consistency["streaks"]["longest"] == 2
    assert consistency["streaks"]["current"] == 2
    assert all(len(week["cells"]) == 7 for week in consistency["weeks"])
    assert len(consistency["heat_rows"]) == 5


def test_weekday_bars_accent_the_busiest_day_and_have_a_table(signed_in):
    response = signed_in.get(reverse("report_time") + "?range=90d")
    context_weekdays = response.context["consistency"]["weekdays"]
    assert len(context_weekdays) == 7
    assert context_weekdays[0]["key"] == "Mon"
    busiest = max(row["sessions"] for row in context_weekdays)
    assert any(row["accent"] for row in context_weekdays) is (busiest > 0)
    content = response.content.decode()
    assert "is-busiest" in content
    assert "Weekday numbers" in content
    assert "Sessions, sets and volume per weekday" in content


def test_the_muscle_chart_is_a_stacked_bar_with_a_full_legend(signed_in):
    response = signed_in.get(reverse("report_balance"))
    content = response.content.decode()
    bar = content.split('class="muscle-share-bar"', 1)[1].split("</div>", 1)[0]
    legend = content.split('class="muscle-legend"', 1)[1].split("</ul>", 1)[0]
    assert "<a " not in bar
    assert "<a " not in legend
    assert 'role="img"' in bar
    assert "Share of sets per muscle group" in bar
    assert "Share of sets" in content

    items = response.context["muscle"]["items"]
    assert len(bar.split('class="muscle-segment"')) - 1 == len(items)
    assert len(legend.split('class="muscle-row"')) - 1 == len(items)
    assert "width: " in bar
    assert round(sum(item["width"] for item in items)) == 100
    assert sum(item["share"] for item in items) == 100
    for item in items:
        assert item["label"] in legend
        assert f"{item['share']}%" in legend
        assert item["volume"] in legend


def test_every_muscle_segment_and_swatch_reads_its_rows_own_colour(signed_in):
    response = signed_in.get(reverse("report_balance"))
    content = response.content.decode()
    bar = content.split('class="muscle-share-bar"', 1)[1].split("</div>", 1)[0]
    legend = content.split('class="muscle-legend"', 1)[1].split("</ul>", 1)[0]
    items = response.context["muscle"]["items"]
    colors = re.findall(r'class="muscle-swatch" style="background: ([^"]+)"', legend)
    assert colors == [item["color"] for item in items]
    assert len(set(colors)) == len(colors) == len(items)
    for color in colors:
        assert color in bar


def test_swedish_muscle_segments_keep_css_decimal_points(signed_in, settings):
    signed_in.cookies[settings.LANGUAGE_COOKIE_NAME] = "sv"
    response = signed_in.get(reverse("report_balance"))
    widths = re.findall(
        r'class="muscle-segment" style="width: ([\d.,]+)%;', response.content.decode()
    )

    assert len(widths) == len(response.context["muscle"]["items"]) > 1
    assert any("." in width for width in widths)
    assert all("," not in width for width in widths)


def test_the_weekly_chart_skips_the_rect_for_a_week_without_sessions(signed_in):
    response = signed_in.get(reverse("report_time") + "?range=90d")
    chart = response.context["weekly"]["chart"]
    content = response.content.decode()
    svg = content.split('class="chart chart-bars"', 1)[1].split("</svg>", 1)[0]
    drawn = [bar for bar in chart["bars"] if not bar["empty"]]
    assert svg.count("<rect") == len(drawn)
    assert svg.count("<rect") < chart["slots"]
    assert 'class="chart-bar"' in svg


def test_records_show_prs_first_records_and_drill_down_links(signed_in):
    content = signed_in.get(reverse("report_records") + "?range=90d").content.decode()
    assert "NEW PR" in content
    assert "First recorded" in content
    assert (
        'href="/reports/exercise/Bench%20Press%20(Barbell)/?range=90d&amp;section=records"'
        in content
    )
    assert "Bench Press (Barbell)" in content
    assert "100 kg × 5" in content


def test_all_time_records_do_not_badge_every_row_as_first_recorded(signed_in):
    response = signed_in.get(reverse("report_records") + "?range=all")
    content = response.content.decode()
    assert response.context["best_lifts"]["rows"]
    assert '<ul class="record-list">' in content
    assert "First recorded" not in content


def test_the_streak_is_not_cut_by_the_selected_range(client, db):
    today = timezone.localdate()
    days = "".join(
        row(today - timedelta(days=offset), "Push", "30m", "Bench Press", 1, 80, 5)
        for offset in range(20)
    )
    user = get_user_model().objects.create_user(username="streaker", password="x")
    import_workouts_csv(user, HEADER + days)
    client.force_login(user)

    streaks = client.get(reverse("report_time") + "?range=7d").context["consistency"]["streaks"]
    assert streaks["current"] == 20
    assert streaks["days"] == 7


def test_the_year_card_says_which_year_it_shows(signed_in):
    content = signed_in.get(reverse("reports") + "?range=7d").content.decode()
    assert f"{timezone.localdate().year} · calendar year" in content


def test_the_records_pills_switch_the_list(signed_in):
    strength = signed_in.get(reverse("report_records")).content.decode()
    bodyweight = signed_in.get(reverse("report_records") + "?kind=bodyweight").content.decode()
    assert strength != bodyweight
    assert 'href="/reports/records/?range=90d&amp;kind=bodyweight"' in strength
    assert (
        'class="segmented-item is-current" href="/reports/records/?range=90d" aria-current="true">'
        "Strength" in strength
    )
    assert (
        'class="segmented-item is-current" '
        'href="/reports/records/?range=90d&amp;kind=bodyweight" aria-current="true">Bodyweight'
        in bodyweight
    )
    assert "Pull Up" in bodyweight
    assert "Pull Up" not in strength
    assert "Bench Press (Barbell)" in strength
    assert "Bench Press (Barbell)" not in bodyweight


def test_the_records_kind_survives_the_nav_and_the_drill_down(signed_in):
    page = signed_in.get(reverse("report_records") + "?range=90d&kind=bodyweight")
    content = page.content.decode()
    assert 'href="/reports/progress/?range=90d&amp;kind=bodyweight"' in content
    rows = signed_in.get(reverse("report_records") + "?range=90d&kind=bodyweight").context[
        "best_lifts"
    ]["bodyweight"]["items"]
    assert rows
    assert f'href="{escape(rows[0]["url"])}"' in content
    assert "kind=bodyweight" in rows[0]["url"]
    assert "section=records" in rows[0]["url"]


def test_the_default_record_kind_stays_out_of_the_url(signed_in):
    content = signed_in.get(reverse("report_records")).content.decode()
    assert 'href="?kind=strength"' not in content
    assert 'href="?range=90d"' in content


def test_record_links_round_trip_awkward_names(client, db):
    user = get_user_model().objects.create_user(username="names", password="x")
    today = timezone.localdate()
    names = ["Bench/Press", "A & B", "Overhead (Barbell)"]
    rows = [row(today, "Push", "30m", name, 1, 60, 5) for name in names]
    import_workouts_csv(user, HEADER + "".join(rows))
    client.force_login(user)

    for name in names:
        response = client.get(reverse("report_exercise", kwargs={"name": name}))
        assert response.status_code == 200, name
        assert escape(name) in response.content.decode()


def test_ten_year_history_renders_the_all_chart(client, db):
    user = get_user_model().objects.create_user(username="long", password="x")
    today = timezone.localdate()
    rows = [
        row(date(today.year - 10, 6, 1), "Old", "30m", "Bench Press (Barbell)", 1, 60, 5),
        row(today, "Recent", "30m", "Bench Press (Barbell)", 1, 90, 5),
    ]
    import_workouts_csv(user, HEADER + "".join(rows))
    client.force_login(user)

    response = client.get(reverse("report_time") + "?range=all")
    assert response.status_code == 200
    content = response.content.decode()
    assert "date range may not exceed" not in content
    assert "chart-bar" in content
    assert response.context["summary"]["sessions"] == 2


def test_data_tables_and_print_attributes(signed_in):
    content = signed_in.get(reverse("reports")).content.decode()
    assert "workouts/print.js" in content
    assert "workouts/keep-scroll.js" in content
    assert "Yearly totals" in content
    assert "Cumulative volume by month" in content
    assert "data-print-open" in content
    time_content = signed_in.get(reverse("report_time")).content.decode()
    assert "Weekday numbers" in time_content
    assert "Training days" in time_content
    assert "Workouts by year" not in time_content
    assert "data-print-open" in time_content
    progress_content = signed_in.get(reverse("report_progress")).content.decode()
    assert "Show the numbers" in progress_content
    assert "data-print-open" in progress_content


def test_no_year_chips_anywhere_and_keep_scroll_survives(signed_in):
    for name in SECTION_NAMES:
        content = signed_in.get(reverse(name)).content.decode()
        assert not re.findall(r'href="[^"]*year=\d{4}', content), name
        assert "#yearly" not in content
        assert "Focus year" not in content

    script = Path(finders.find("workouts/keep-scroll.js")).read_text(encoding="utf-8")
    assert "strong-data:keep-scroll" in script
    assert "window.scrollTo(0, offset)" in script
    assert 'event.target.closest("a[href]")' in script
    assert 'form.hasAttribute("data-filter-form")' in script
    assert "url.pathname === window.location.pathname" in script


def test_the_custom_range_button_reports_its_open_state(signed_in):
    content = signed_in.get(reverse("reports")).content.decode()
    assert 'popovertarget="custom-range-popover" aria-controls="custom-range-popover"' in content
    assert 'aria-expanded="false"' in content

    script = Path(finders.find("workouts/filters.js")).read_text(encoding="utf-8")
    assert 'querySelectorAll("[popovertarget]")' in script
    assert 'panel.addEventListener("toggle"' in script
    assert 'event.newState === "open"' in script
    assert 'setAttribute("aria-expanded"' in script


def test_weekly_chart_spends_a_slot_on_every_week_and_a_bar_only_where_there_were_sessions(
    signed_in,
):
    today = timezone.localdate()
    days = [
        today,
        today - timedelta(days=1),
        today - timedelta(days=3),
        today - timedelta(days=30),
        today - timedelta(days=60),
        date(today.year - 1, 6, 1),
    ]
    for query in ("?range=7d", "?range=90d", "?range=1y"):
        context = signed_in.get(reverse("report_time") + query).context
        chart = context["weekly"]["chart"]
        start, end = context["range"]["start"], context["range"]["end"]
        slots = week_slots(start, end)
        busy = {day - timedelta(days=day.weekday()) for day in days if start <= day <= end}
        assert chart["kind"] == "bars"
        assert chart["slots"] == len(chart["bars"]) == len(slots) == len(set(slots)), query
        assert all(b - a == timedelta(days=7) for a, b in zip(slots, slots[1:], strict=False))
        drawn = [bar for bar in chart["bars"] if not bar["empty"]]
        assert len(drawn) == len(busy), query
        assert all(bar["height"] > 0 for bar in drawn)
        if query in ("?range=90d", "?range=1y"):
            assert len(drawn) < chart["slots"], query
            assert any(bar["empty"] and bar["height"] == 0 for bar in chart["bars"]), query
        assert chart["aria_label"].startswith("Workouts per week from ")
        assert "year" not in chart["aria_label"].lower()


def test_weekly_card_footer_is_scoped_to_the_range(signed_in):
    response = signed_in.get(reverse("report_time") + "?range=90d")
    weekly = response.context["weekly"]
    total = sum(
        int(bar["title"].rsplit(": ", 1)[1].split(",", 1)[0]) for bar in weekly["chart"]["bars"]
    )
    today = timezone.localdate()
    weeks = Counter(
        (today - timedelta(days=offset)).isocalendar()[:2] for offset in (0, 1, 3, 30, 60)
    )
    assert weekly["sessions"] == "5"
    assert weekly["best_week"] == str(max(weeks.values()))
    assert total == 5
    assert weekly["per_week"] != "—"
    content = response.content.decode()
    assert "Workouts" in content
    assert "Best week" in content
    for gone in ("Workouts by year", "Focus year", "Projected year end", "Versus the year before"):
        assert gone not in content


def test_a_year_parameter_is_ignored_without_an_error(signed_in):
    response = signed_in.get(reverse("report_time") + "?year=%C2%B2")
    assert response.status_code == 200
    assert "year" not in response.context
    assert 'name="year"' not in response.content.decode()


def test_report_grid_can_shrink_below_its_preferred_width():
    css = Path(finders.find("workouts/app.css")).read_text(encoding="utf-8")
    assert "minmax(min(22rem, 100%), 1fr)" in css
    assert ".report-card {\n  min-width: 0;" in css


def test_the_volume_card_footer_is_always_the_current_year(signed_in):
    yearly = signed_in.get(reverse("reports")).context["yearly"]
    assert yearly["focus"] == timezone.localdate().year
    footer = yearly["footer"]
    assert set(footer) == {"ytd", "last_year", "can_project", "projected", "needed_per_week"}
    assert "kind" not in footer

    content = signed_in.get(reverse("reports")).content.decode()
    assert "Year to date" in content
    assert "Same point last year" in content
    assert "Versus the year before" not in content


def test_one_year_of_data_has_no_comparison_legend(client, db):
    user = get_user_model().objects.create_user(username="oneyear", password="x")
    today = timezone.localdate()
    import_workouts_csv(
        user,
        HEADER + row(today, "Push", "30m", "Bench Press (Barbell)", 1, 80, 5),
    )
    client.force_login(user)
    content = client.get(reverse("reports")).content.decode()
    assert "chart-legend" not in content
    assert "Year to date" in content


def test_january_withholds_the_projection(signed_in):
    user = get_user_model().objects.create_user(username="january", password="x")
    import_workouts_csv(
        user,
        HEADER + row(date(2026, 1, 5), "Push", "30m", "Bench Press (Barbell)", 1, 80, 5),
    )
    context = build_report(user, {}, date(2026, 1, 10), section="overview")
    footer = context["yearly"]["footer"]
    assert footer["can_project"] is False
    assert footer["projected"] is None

    later = build_report(user, {}, date(2026, 2, 15), section="overview")
    later_footer = later["yearly"]["footer"]
    assert later_footer["can_project"] is True
    assert later_footer["projected"] is not None


def test_weekly_chart_covers_the_whole_resolved_range(client, db):
    user = get_user_model().objects.create_user(username="past", password="x")
    import_workouts_csv(
        user,
        HEADER
        + row(date(2024, 6, 1), "Push", "30m", "Bench Press (Barbell)", 1, 70, 5)
        + row(date(2026, 1, 5), "Push", "30m", "Bench Press (Barbell)", 1, 80, 5),
    )
    context = build_report(user, {"range": "all"}, date(2026, 3, 1), section="time")
    weekly = context["weekly"]
    bars = weekly["chart"]["bars"]
    slots = week_slots(context["range"]["start"], context["range"]["end"])
    assert weekly["chart"]["slots"] == len(bars) == len(slots)
    drawn = [bar for bar in bars if not bar["empty"]]
    assert len(drawn) == 2
    assert all(": 1" in bar["title"] for bar in drawn)
    assert "partial week" in drawn[0]["title"]
    assert "partial" not in drawn[1]["title"]
    assert "year" not in weekly["chart"]["aria_label"].lower()


def test_weekly_card_counts_match_the_summary(signed_in):
    response = signed_in.get(reverse("report_time") + "?range=90d")
    weekly = response.context["weekly"]
    summary = response.context["summary"]
    assert int(weekly["sessions"]) == summary["sessions"]
    hits = sum(1 for bar in weekly["chart"]["bars"] if bar["title"].endswith(": 1"))
    assert hits <= summary["sessions"]


def test_weekly_card_marks_the_running_week_only(signed_in):
    bars = signed_in.get(reverse("report_time")).context["weekly"]["chart"]["bars"]
    assert bars[-1]["partial"] is True
    assert bars[-1]["in_progress"] is True
    assert "in progress" in bars[-1]["title"]
    assert not any(bar["in_progress"] for bar in bars[:-1])
    assert sum("in progress" in bar["title"] for bar in bars) == 1


def test_set_progress_card_lists_exercises_in_the_range(signed_in):
    response = signed_in.get(reverse("report_progress"))
    content = response.content.decode()
    assert "Set progress" in content
    assert "Best set (weight × reps) per exercise" in content

    card = response.context["set_progress"]
    assert card["has_rows"]
    names = [row["exercise"] for row in card["rows"]]
    assert names[0] == "Bench Press (Barbell)"
    first = card["rows"][0]
    assert first["sessions"] and first["sets"]
    assert first["best"].endswith("kg")
    assert first["best_1rm"].endswith("kg")
    assert first["url"].startswith("/reports/exercise/")

    changes = [row["last_change"] for row in card["rows"] if row["last_change"]]
    assert changes
    for change in changes:
        assert f'<span class="visually-hidden">{change["direction"]}</span>' in content
    assert "First → best" in content
    assert "Last move" in content


def test_set_progress_change_uses_the_best_set_not_the_last_session(signed_in):
    card = signed_in.get(reverse("report_progress")).context["set_progress"]
    bench = next(row for row in card["rows"] if row["exercise"] == "Bench Press (Barbell)")
    assert bench["change"]["class"] == "up"
    assert "13%" in bench["change"]["text"]


def test_set_progress_change_is_not_flat_when_the_value_moved_between_the_ends(client, db):
    user = get_user_model().objects.create_user(username="v-shape", password="x")
    import_workouts_csv(
        user,
        HEADER
        + row(date(2026, 1, 5), "Push", "30m", "Bench Press (Barbell)", 1, 80, 5)
        + row(date(2026, 1, 12), "Push", "30m", "Bench Press (Barbell)", 1, 100, 5)
        + row(date(2026, 1, 19), "Push", "30m", "Bench Press (Barbell)", 1, 80, 5),
    )
    client.force_login(user)

    card = client.get(reverse("report_progress") + "?range=all").context["set_progress"]

    assert card["rows"][0]["change"]["class"] == "up"


def test_set_progress_sorts_change_by_the_percentage_it_shows(client, db):
    user = get_user_model().objects.create_user(username="change-order", password="x")
    import_workouts_csv(
        user,
        HEADER
        + row(date(2026, 1, 5), "Push", "30m", "Big Absolute", 1, 100, 5)
        + row(date(2026, 1, 5), "Push", "30m", "Big Percent", 2, 5, 5)
        + row(date(2026, 1, 12), "Push", "30m", "Big Absolute", 1, 104, 5)
        + row(date(2026, 1, 12), "Push", "30m", "Big Percent", 2, 8, 5),
    )
    client.force_login(user)

    content = client.get(reverse("report_progress") + "?range=all&sort=change").content.decode()

    assert content.index("Big Percent") < content.index("Big Absolute")


def test_set_progress_puts_a_zero_baseline_last_when_sorted_by_change(client, db):
    user = get_user_model().objects.create_user(username="zero-baseline", password="x")
    import_workouts_csv(
        user,
        HEADER
        + row(date(2026, 1, 5), "Push", "30m", "Weighted Later", 1, None, 10)
        + row(date(2026, 1, 5), "Push", "30m", "Plain Progress", 2, 60, 5)
        + row(date(2026, 1, 12), "Push", "30m", "Weighted Later", 1, 80, 5)
        + row(date(2026, 1, 12), "Push", "30m", "Plain Progress", 2, 70, 5),
    )
    client.force_login(user)

    content = client.get(reverse("report_progress") + "?range=all&sort=change").content.decode()

    assert content.index("Plain Progress") < content.index("Weighted Later")


def test_set_progress_ranks_rep_gains_after_weighted_gains(client, db):
    user = get_user_model().objects.create_user(username="mixed-units", password="x")
    import_workouts_csv(
        user,
        HEADER
        + row(date(2026, 1, 5), "Push", "30m", "Rep Gain", 1, None, 10)
        + row(date(2026, 1, 5), "Push", "30m", "Percent Gain", 2, 100, 5)
        + row(date(2026, 1, 12), "Push", "30m", "Rep Gain", 1, None, 11)
        + row(date(2026, 1, 12), "Push", "30m", "Percent Gain", 2, 160, 5),
    )
    client.force_login(user)

    content = client.get(reverse("report_progress") + "?range=all&sort=change").content.decode()

    assert content.index("Percent Gain") < content.index("Rep Gain")


def test_set_progress_sorts_sessions_differently_from_sets(client, db):
    user = get_user_model().objects.create_user(username="sessions-order", password="x")
    import_workouts_csv(
        user,
        HEADER
        + row(date(2026, 1, 5), "Push", "30m", "Many Sessions", 1, 60, 5)
        + row(date(2026, 1, 12), "Push", "30m", "Many Sessions", 1, 60, 5)
        + row(date(2026, 1, 19), "Push", "30m", "Many Sessions", 1, 60, 5)
        + row(date(2026, 1, 5), "Push", "30m", "Many Sets", 2, 60, 5)
        + row(date(2026, 1, 5), "Push", "30m", "Many Sets", 3, 60, 5)
        + row(date(2026, 1, 5), "Push", "30m", "Many Sets", 4, 60, 5)
        + row(date(2026, 1, 5), "Push", "30m", "Many Sets", 5, 60, 5),
    )
    client.force_login(user)

    def names(query):
        card = client.get(reverse("report_progress") + query).context["set_progress"]
        return [row["exercise"] for row in card["rows"]]

    assert names("?range=all")[0] == "Many Sets"
    assert names("?range=all&sort=sessions")[0] == "Many Sessions"


def test_set_progress_sorts_by_the_querystring_column(signed_in):
    def names(query):
        card = signed_in.get(reverse("report_progress") + query).context["set_progress"]
        return [row["exercise"] for row in card["rows"]]

    assert names("") == [
        "Bench Press (Barbell)",
        "Pull Up",
        "Seated Row (Cable)",
        "Squat (Barbell)",
    ]
    assert names("?sort=best")[0] == "Seated Row (Cable)"
    assert names("?sort=1rm")[0] == "Squat (Barbell)"
    assert names("?sort=exercise") == sorted(names(""))
    assert names("?sort=tonnage") == [
        "Bench Press (Barbell)",
        "Seated Row (Cable)",
        "Squat (Barbell)",
        "Pull Up",
    ]
    assert names("?sort=sessions") == [
        "Bench Press (Barbell)",
        "Pull Up",
        "Seated Row (Cable)",
        "Squat (Barbell)",
    ]
    assert names("?sort=change") == [
        "Seated Row (Cable)",
        "Bench Press (Barbell)",
        "Squat (Barbell)",
        "Pull Up",
    ]
    assert names("?sort=last_change") == [
        "Bench Press (Barbell)",
        "Pull Up",
        "Seated Row (Cable)",
        "Squat (Barbell)",
    ]
    assert names("?sort=nonsense") == names("")


def test_set_progress_marks_and_carries_the_sort_column(signed_in):
    content = signed_in.get(reverse("report_progress") + "?range=90d&sort=best").content.decode()

    assert 'aria-sort="descending"' in content
    assert content.count("aria-sort=") == 1
    assert "sort=best" in content
    assert "sort=1rm" in content
    assert 'name="sort" value="best"' in content


def test_set_progress_shows_the_tonnage_in_the_range(signed_in):
    response = signed_in.get(reverse("report_progress"))
    content = response.content.decode()
    rows = {row["exercise"]: row for row in response.context["set_progress"]["rows"]}

    assert "Tonnage in range" in content
    assert rows["Bench Press (Barbell)"]["tonnage"] == format_tonnes(1200)
    assert rows["Pull Up"]["tonnage"] is None


def test_set_progress_card_is_empty_without_sets(client, db):
    user = get_user_model().objects.create_user(username="nosets", password="x")
    client.force_login(user)
    content = client.get(reverse("report_progress")).content.decode()
    assert "Set progress" not in content


def test_the_time_section_pairs_the_weekly_and_consistency_cards(signed_in):
    content = signed_in.get(reverse("report_time")).content.decode()
    grid = content.index('<div class="report-grid">')
    block = content[grid:]
    assert block.count('<section class="card report-card">') == 2
    assert "Workouts per week" in block
    assert "Consistency" in block
    assert content.index("Workouts per week") < content.index("Consistency")
    assert "This year vs previous" not in content


def test_the_overview_shows_the_this_year_vs_previous_card(signed_in):
    response = signed_in.get(reverse("reports"))
    content = response.content.decode()
    assert "This year vs previous" in content
    assert "Cumulative volume by month" in content
    assert "Yearly totals" in content
    assert "Workouts per week" not in content

    volume = response.context["yearly"]
    assert volume["chart"]["kind"] == "lines"
    assert len(volume["month_rows"]) == 12
    assert volume["totals_rows"][0]["volume"].endswith(" t")


def test_the_year_card_switches_between_weight_and_workouts(signed_in):
    volume = signed_in.get(reverse("reports")).context["yearly"]
    assert volume["metric"] == "volume"
    assert [option["key"] for option in volume["metric_options"]] == ["volume", "sessions"]
    assert volume["footer"]["ytd"].endswith(" t")
    assert volume["chart"]["ticks"][-1]["label"].endswith(" t")

    response = signed_in.get(reverse("reports") + "?metric=sessions")
    content = response.content.decode()
    sessions = response.context["yearly"]
    assert sessions["metric"] == "sessions"
    assert sessions["chart"]["aria_label"].startswith("Cumulative sessions")
    assert not sessions["footer"]["ytd"].endswith(" t")
    assert sessions["chart"]["ticks"][-1]["label"].isdigit()
    current_month = sessions["month_rows"][timezone.localdate().month - 1]["cells"][0]
    assert current_month["value"] == sessions["footer"]["ytd"]
    assert "Cumulative sessions by month" in content
    assert "Cumulative volume by month" not in content
    assert "?metric=volume" in content
    assert "?metric=sessions" in content

    fallback = signed_in.get(reverse("reports") + "?metric=bogus").context["yearly"]
    assert fallback["metric"] == "volume"


def test_report_links_keep_the_metric(signed_in):
    response = signed_in.get(reverse("reports") + "?metric=sessions")
    assert all("metric=sessions" in item["url"] for item in response.context["report_nav"])


def test_the_toolbar_keeps_the_metric_when_the_range_has_no_sessions(signed_in):
    response = signed_in.get(reverse("reports") + "?range=7d&program=Push+Day+%233&metric=sessions")
    assert "yearly" not in response.context
    assert 'name="metric" value="sessions"' in response.content.decode()


def test_the_sections_build_only_their_own_cards(signed_in):
    overview = signed_in.get(reverse("reports")).context
    assert "overview_highlights" in overview
    assert "yearly" in overview
    for card in ("weekly", "set_progress", "training_load", "muscle", "consistency"):
        assert card not in overview
    assert "best_lifts" not in overview

    time = signed_in.get(reverse("report_time")).context
    assert ("weekly" in time) and ("consistency" in time)
    assert "yearly" not in time
    assert "training_load" not in time

    progress = signed_in.get(reverse("report_progress")).context
    assert ("set_progress" in progress) and ("training_load" in progress)
    assert "muscle" not in progress

    balance = signed_in.get(reverse("report_balance")).context
    assert "muscle" in balance
    assert "consistency" not in balance
    assert "set_progress" not in balance

    records = signed_in.get(reverse("report_records")).context
    assert "best_lifts" in records
    assert "consistency" not in records


def test_query_count_is_bounded(signed_in):
    with CaptureQueriesContext(connection) as captured:
        response = signed_in.get(reverse("reports") + "?range=90d")
    assert response.status_code == 200
    assert len(captured.captured_queries) < 25

    with CaptureQueriesContext(connection) as captured:
        response = signed_in.get(reverse("report_time") + "?range=90d")
    assert response.status_code == 200
    assert len(captured.captured_queries) < 23


def test_the_exercise_page_shares_the_section_pills_and_lists_exercises(signed_in):
    content = signed_in.get(
        reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"})
        + "?range=90d&section=progress"
    ).content.decode()
    nav = nav_block(content)
    assert nav.count('class="segmented-item') == len(SECTIONS)
    assert nav.count('aria-current="location"') == 1
    assert (
        'class="segmented-item is-current" href="/reports/progress/?range=90d" '
        'aria-current="location">Progress' in nav
    )
    assert "← Reports" not in content
    assert "report-back" not in content

    pills = content.split('class="segmented report-nav-exercises"', 1)
    assert len(pills) == 1 or 'aria-label="Exercises"' in content
    exercises = content.split('aria-label="Exercises"', 1)[1].split("</nav>", 1)[0]
    assert exercises.count('class="segmented-item') == 4
    assert (
        'class="segmented-item is-current" '
        'href="/reports/exercise/Bench%20Press%20(Barbell)/?range=90d&amp;section=progress" '
        'aria-current="page"' in exercises
    )
    assert "Squat (Barbell)" in exercises
    assert "Pull Up" in exercises


def test_the_exercise_page_falls_back_to_the_progress_section(signed_in):
    content = signed_in.get(
        reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"})
    ).content.decode()
    nav = nav_block(content)
    assert 'href="/reports/progress/?range=90d" aria-current="location"' in nav


def test_the_records_drill_down_marks_the_records_section(signed_in):
    content = signed_in.get(
        reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"}) + "?section=records"
    ).content.decode()
    nav = nav_block(content)
    assert (
        'class="segmented-item is-current" href="/reports/records/?range=90d" '
        'aria-current="location">Records' in nav
    )


@pytest.mark.parametrize("name", SECTION_NAMES)
def test_report_pages_do_not_fetch_external_assets(signed_in, name):
    content = signed_in.get(reverse(name)).content.decode()
    for match in re.findall(r'<script[^>]+src="([^"]+)"', content):
        assert match.startswith("/"), match
    for match in re.findall(r'<link[^>]+href="([^"]+)"', content):
        assert match.startswith("/"), match
