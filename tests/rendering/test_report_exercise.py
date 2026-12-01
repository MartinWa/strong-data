from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from tests.rendering.test_reports_page import HEADER, row
from workouts.services import import_workouts_csv


def make_user(username, csv_text):
    user = get_user_model().objects.create_user(username=username, password="x")
    import_workouts_csv(user, csv_text)
    return user


@pytest.fixture
def weighted_user(db):
    today = timezone.localdate()
    csv_text = HEADER + (
        row(today, "Push Day #1", "54m", "Bench Press (Barbell)", 1, 80, 5)
        + row(today - timedelta(days=7), "Push Day #2", "50m", "Bench Press (Barbell)", 1, 85, 5)
        + row(today - timedelta(days=14), "Pull Day", "40m", "Seated Row (Cable)", 1, 60, 10)
    )
    return make_user("weighted", csv_text)


@pytest.fixture
def bodyweight_user(db):
    today = timezone.localdate()
    csv_text = HEADER + (
        row(today, "Pull Day #1", "40m", "Pull Up", 1, None, 8)
        + row(today - timedelta(days=7), "Pull Day #2", "40m", "Pull Up", 1, None, 12)
    )
    return make_user("bodyweight", csv_text)


def test_unknown_exercise_is_a_404(client, weighted_user):
    client.force_login(weighted_user)
    response = client.get(reverse("report_exercise", kwargs={"name": "Unknown Lift"}))
    assert response.status_code == 404


def test_foreign_exercise_is_a_404(client, weighted_user, db):
    make_user(
        "other",
        HEADER + row(timezone.localdate(), "Secret", "30m", "Secret Lift", 1, 50, 5),
    )
    client.force_login(weighted_user)
    response = client.get(reverse("report_exercise", kwargs={"name": "Secret Lift"}))
    assert response.status_code == 404


def test_weighted_exercise_plots_estimated_1rm(client, weighted_user):
    client.force_login(weighted_user)
    response = client.get(reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"}))
    assert response.status_code == 200
    content = response.content.decode()
    assert response.context["metric_label"] == "Estimated 1RM"
    assert "Estimated 1RM" in content
    assert 'role="img"' in content
    assert "kg" in response.context["chart"]["ticks"][-1]["label"]
    assert "NaN" not in content
    assert "None" not in content


def test_bodyweight_exercise_falls_back_to_max_reps(client, bodyweight_user):
    client.force_login(bodyweight_user)
    response = client.get(reverse("report_exercise", kwargs={"name": "Pull Up"}))
    assert response.status_code == 200
    assert response.context["metric_label"] == "Max reps"
    assert response.context["chart"]["ticks"][-1]["label"].endswith("reps")
    content = response.content.decode()
    assert "No weighted sets" not in content
    assert "Pull Up" in content


def test_range_and_program_carry_over_with_an_accessible_state(client, weighted_user):
    client.force_login(weighted_user)
    response = client.get(
        reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"})
        + "?range=all&program=Push%20Day"
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert response.context["range_key"] == "all"
    assert response.context["selected_program"] == "Push Day"
    assert (
        'class="segmented-item is-current" '
        'href="?range=all&amp;program=Push+Day" aria-current="true">All time'
    ) in content
    assert 'name="range" value="all"' in content
    assert 'value="Push Day" selected' in content
    assert 'type="submit">Apply' in content


def test_the_drill_down_shares_the_toolbar_and_posts_back_to_itself(client, weighted_user):
    client.force_login(weighted_user)
    response = client.get(
        reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"})
        + "?range=custom&from=2025-01-01&to=2025-01-31&section=records"
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert (
        'class="report-toolbar filters" method="get" '
        'action="/reports/exercise/Bench%20Press%20(Barbell)/" data-filter-form' in content
    )
    assert 'id="custom-range-popover"' in content
    assert "Custom · 1 Jan – 31 Jan 2025" in content
    assert 'id="range-from" type="date" name="from" value="2025-01-01"' in content
    program_form, custom_form = content.split('class="report-toolbar filters"', 1)[1].split(
        'id="custom-range-popover"', 1
    )
    for form in (program_form, custom_form):
        assert '<input type="hidden" name="section" value="records">' in form.split("</form>", 1)[0]
    assert response.context["range"]["key"] == "custom"


@pytest.mark.parametrize(
    "date_from,date_to,notice",
    [
        ("2025-01-31", "2025-01-01", "From has to be on or before To"),
        ("1900-01-01", "2025-01-31", "That window is longer than the five-year limit"),
    ],
)
def test_the_drill_down_shows_the_custom_range_fallback(
    client, weighted_user, date_from, date_to, notice
):
    client.force_login(weighted_user)
    response = client.get(
        reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"}),
        {"range": "custom", "from": date_from, "to": date_to},
    )
    content = response.content.decode()

    assert response.context["range"]["key"] == "90d"
    assert notice in content
    assert 'href="?range=90d" aria-current="true">90 days' in content
    assert f'id="range-from" type="date" name="from" value="{date_from}"' in content
    assert f'id="range-to" type="date" name="to" value="{date_to}"' in content


def test_per_session_table_sits_beside_the_line_chart(client, weighted_user):
    client.force_login(weighted_user)
    content = client.get(
        reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"}) + "?range=all"
    ).content.decode()
    assert "Show the numbers" in content
    assert "Best set per session for Bench Press (Barbell)" in content
    assert "data-print-open" in content
    assert content.count("polyline") >= 1


def test_records_table_explains_what_the_time_column_means(client, weighted_user):
    client.force_login(weighted_user)
    content = client.get(
        reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"}) + "?range=all"
    ).content.decode()
    assert "Records by reps" in content
    assert "best set at each rep count" in content
    assert "Set time" in content


def test_exercise_with_no_sets_in_range_shows_a_message_not_a_404(client, weighted_user):
    client.force_login(weighted_user)
    response = client.get(
        reverse("report_exercise", kwargs={"name": "Seated Row (Cable)"})
        + "?range=30d&program=Push%20Day"
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert "No sets for Seated Row (Cable) in" in content
    assert "Records by reps" in content


def test_report_links_lead_to_the_drill_down(client, weighted_user):
    client.force_login(weighted_user)
    content = client.get(reverse("report_records") + "?range=all").content.decode()
    assert (
        'href="/reports/exercise/Bench%20Press%20(Barbell)/?range=all&amp;section=records"'
        in content
    )
    progress = client.get(reverse("report_progress") + "?range=all").content.decode()
    assert (
        'href="/reports/exercise/Bench%20Press%20(Barbell)/?range=all&amp;section=progress"'
        in progress
    )
    response = client.get("/reports/exercise/Bench%20Press%20(Barbell)/?range=all")
    assert response.status_code == 200


@pytest.mark.parametrize(("count", "uses_list"), [(8, False), (9, True)])
def test_the_exercise_switcher_uses_a_list_only_above_eight(client, db, count, uses_list):
    today = timezone.localdate()
    csv_text = HEADER + "".join(
        row(today, "Push", "40m", f"Lift {index}", 1, 50, 5) for index in range(count)
    )
    user = make_user(f"lifts-{count}", csv_text)
    client.force_login(user)

    content = client.get(
        reverse("report_exercise", kwargs={"name": "Lift 0"}) + "?range=all"
    ).content.decode()

    assert f"/reports/exercise/Lift%20{count - 1}/?range=all" in content
    if uses_list:
        assert f"Switch exercise ({count})" in content
        assert 'class="segmented segmented-sm"' not in content
    else:
        assert "Switch exercise" not in content
        assert 'class="segmented segmented-sm"' in content


def test_drill_down_preserves_filters_and_the_originating_section(client, db):
    today = timezone.localdate()
    user = make_user(
        "carry-over",
        HEADER + row(today, "Push Day", "40m", "Pull Up", 1, None, 8),
    )
    client.force_login(user)
    response = client.get(
        reverse("report_records") + "?range=all&kind=bodyweight&program=Push%20Day"
    )
    links = [item["url"] for item in response.context["best_lifts"]["rows"]]
    assert links
    assert "range=all" in links[0]
    assert "program=Push+Day" in links[0]
    assert "kind=bodyweight" in links[0]
    assert "section=records" in links[0]

    drill = client.get(links[0])
    assert drill.status_code == 200
    assert drill.context["range_key"] == "all"
    assert drill.context["selected_program"] == "Push Day"
    content = drill.content.decode()
    nav = content.split('<nav class="report-nav"', 1)[1].split("</nav>", 1)[0]
    assert 'aria-current="location">Records<' in nav
    assert 'href="/reports/progress/?range=all&amp;program=Push+Day&amp;kind=bodyweight"' in nav
    assert "← Reports" not in content


def test_single_session_chart_draws_a_marker(client, db):
    today = timezone.localdate()
    user = make_user(
        "single",
        HEADER + row(today, "Push", "30m", "Bench Press (Barbell)", 1, 80, 5),
    )
    client.force_login(user)

    response = client.get(
        reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"}) + "?range=30d"
    )
    assert response.status_code == 200
    assert response.context["chart"]["lines"][0]["dots"]
    content = response.content.decode()
    assert "chart-dot" in content
    assert "<circle" in content


def test_exercise_report_charts_the_set_total_weight(client, weighted_user):
    client.force_login(weighted_user)
    response = client.get(reverse("report_exercise", kwargs={"name": "Bench Press (Barbell)"}))
    assert response.status_code == 200
    content = response.content.decode()
    assert "Set total weight" in content
    assert "Heaviest set of each session, weight × reps" in content
    assert response.context["volume_chart"]["kind"] == "lines"
    assert response.context["table_rows"][0]["best_set"].endswith("kg")


def test_bodyweight_exercise_skips_the_set_total_weight_chart(client, bodyweight_user):
    client.force_login(bodyweight_user)
    response = client.get(reverse("report_exercise", kwargs={"name": "Pull Up"}))
    assert response.status_code == 200
    assert response.context["volume_chart"] is None
    assert "Set total weight" not in response.content.decode()
