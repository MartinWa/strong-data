import calendar
import math
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.db.models import Max, Min
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.translation import gettext, gettext_lazy, ngettext

from api.contract import MAX_RANGE_DAYS
from api.queries import (
    breakdown_data,
    curve_data,
    exercise_progress_data,
    exercise_record_data,
    iter_buckets,
    muscle_totals,
    owned_sets,
    pace_data,
    personal_best_data,
    progress_data,
    series_data,
    summary_data,
    yearly_data,
)

from .models import Exercise, WorkoutSession

RANGE_KEYS = ("7d", "30d", "90d", "1y", "all", "custom")
DEFAULT_RANGE = "90d"
RANGE_LABELS = {
    "7d": gettext_lazy("Last 7 days"),
    "30d": gettext_lazy("30 days"),
    "90d": gettext_lazy("90 days"),
    "1y": gettext_lazy("1 year"),
    "all": gettext_lazy("All time"),
    "custom": gettext_lazy("Custom"),
}
RANGE_COMPARISON_LABELS = {
    "7d": gettext_lazy("7 days"),
    "30d": gettext_lazy("30 days"),
    "90d": gettext_lazy("90 days"),
    "1y": gettext_lazy("1 year"),
}
RANGE_DAYS = {"7d": 7, "30d": 30, "90d": 90, "1y": 365}
PROGRESS_SORT_KEYS = (
    "exercise",
    "sessions",
    "sets",
    "tonnage",
    "best",
    "change",
    "last_change",
    "1rm",
)
DEFAULT_PROGRESS_SORT = "sets"
REPORT_SECTIONS = (
    ("overview", gettext_lazy("Overview"), "reports"),
    ("time", gettext_lazy("Time"), "report_time"),
    ("progress", gettext_lazy("Progress"), "report_progress"),
    ("balance", gettext_lazy("Balance"), "report_balance"),
    ("records", gettext_lazy("Records"), "report_records"),
)
SECTION_KEYS = tuple(key for key, _, _ in REPORT_SECTIONS)
RECORD_KINDS = ("strength", "bodyweight")
DEFAULT_RECORD_KIND = "strength"
RECORD_LABELS = {
    "strength": gettext_lazy("Strength"),
    "bodyweight": gettext_lazy("Bodyweight"),
}
YEARLY_METRICS = ("volume", "sessions")
DEFAULT_YEARLY_METRIC = "volume"
YEARLY_METRIC_LABELS = {
    "volume": gettext_lazy("Total weight"),
    "sessions": gettext_lazy("Workouts"),
}
WEEKDAYS = (
    gettext_lazy("Mon"),
    gettext_lazy("Tue"),
    gettext_lazy("Wed"),
    gettext_lazy("Thu"),
    gettext_lazy("Fri"),
    gettext_lazy("Sat"),
    gettext_lazy("Sun"),
)
MONTHS = (
    gettext_lazy("Jan"),
    gettext_lazy("Feb"),
    gettext_lazy("Mar"),
    gettext_lazy("Apr"),
    gettext_lazy("May"),
    gettext_lazy("Jun"),
    gettext_lazy("Jul"),
    gettext_lazy("Aug"),
    gettext_lazy("Sep"),
    gettext_lazy("Oct"),
    gettext_lazy("Nov"),
    gettext_lazy("Dec"),
)
BUCKET_NOUNS = {
    "day": gettext_lazy("day"),
    "week": gettext_lazy("week"),
    "month": gettext_lazy("month"),
    "year": gettext_lazy("year"),
}
HEATMAP_DAYS = 364
MAX_BARS = 7
TRAINING_LOAD_MAX_BARS = 120
CHART_WIDTH = 720
CHART_HEIGHT = 240
CHART_LEFT = 54
CHART_RIGHT = 14
CHART_TOP = 14
CHART_BOTTOM = 34


def _get(params, key):
    value = params.get(key, "") if params is not None else ""
    return "" if value is None else str(value).strip()


def _date_param(params, key):
    value = _get(params, key)
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _section_param(params):
    section = _get(params, "section")
    return section if section in SECTION_KEYS else ""


def parse_report_params(params):
    range_key = _get(params, "range")
    if range_key not in RANGE_KEYS:
        range_key = DEFAULT_RANGE
    kind = _get(params, "kind")
    if kind not in RECORD_KINDS:
        kind = DEFAULT_RECORD_KIND
    metric = _get(params, "metric")
    if metric not in YEARLY_METRICS:
        metric = DEFAULT_YEARLY_METRIC
    sort = _get(params, "sort")
    if sort not in PROGRESS_SORT_KEYS:
        sort = DEFAULT_PROGRESS_SORT
    return {
        "range": range_key,
        "program": _get(params, "program"),
        "kind": kind,
        "metric": metric,
        "sort": sort,
        "section": _section_param(params),
        "from": _date_param(params, "from"),
        "to": _date_param(params, "to"),
    }


def _options(keys, labels, current):
    return [
        {"key": key, "label": str(labels.get(key, key)), "current": key == current} for key in keys
    ]


def filtered_url(path, params, extra=None):
    query = {"range": params["range"]}
    if params["program"]:
        query["program"] = params["program"]
    if params.get("kind") not in (None, "", DEFAULT_RECORD_KIND):
        query["kind"] = params["kind"]
    if params.get("metric") not in (None, "", DEFAULT_YEARLY_METRIC):
        query["metric"] = params["metric"]
    if params.get("sort") not in (None, "", DEFAULT_PROGRESS_SORT):
        query["sort"] = params["sort"]
    if params["range"] == "custom":
        if params.get("from") is not None:
            query["from"] = params["from"].isoformat()
        if params.get("to") is not None:
            query["to"] = params["to"].isoformat()
    for key, value in (extra or {}).items():
        if value:
            query[key] = value
    return path + "?" + urlencode(query)


def _exercise_url(name, params, section):
    return filtered_url(
        reverse("report_exercise", kwargs={"name": name}), params, {"section": section}
    )


def _section_name(section):
    return next((name for key, _, name in REPORT_SECTIONS if key == section), "reports")


def _section_label(section):
    label = next((label for key, label, _ in REPORT_SECTIONS if key == section), None)
    return str(label) if label is not None else gettext("Reports")


def _record_options(parsed, section):
    return [
        {
            "key": kind,
            "label": str(label),
            "url": filtered_url(reverse(_section_name(section)), {**parsed, "kind": kind}),
            "current": kind == parsed["kind"],
        }
        for kind, label in RECORD_LABELS.items()
    ]


def _report_nav(parsed, active):
    return [
        {
            "key": key,
            "label": str(label),
            "url": filtered_url(reverse(name), parsed),
            "current": key == active,
        }
        for key, label, name in REPORT_SECTIONS
    ]


def _toolbar_dates(resolved, today):
    start = resolved["start"]
    end = resolved["end"]
    if start is None:
        start = today - timedelta(days=29)
    return start.isoformat(), end.isoformat()


def _custom_dates(params, parsed, resolved, today):
    start, end = _toolbar_dates(resolved, today)
    if parsed["range"] != "custom":
        return (start, end)
    return (_get(params, "from"), _get(params, "to"))


def local_datetime(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return timezone.localtime(parsed)


def shift_months(value, months):
    index = value.month - 1 + months
    year = value.year + index // 12
    month = index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def shift_years(value, years):
    year = value.year + years
    day = min(value.day, calendar.monthrange(year, value.month)[1])
    return date(year, value.month, day)


def period_label(start, end):
    if start is None:
        return str(RANGE_LABELS["all"])
    left = f"{start.day} {MONTHS[start.month - 1]}"
    right = f"{end.day} {MONTHS[end.month - 1]}"
    if start.year == end.year:
        return gettext("%(from)s – %(to)s %(year)s") % {
            "from": left,
            "to": right,
            "year": end.year,
        }
    return gettext("%(from)s %(from_year)s – %(to)s %(to_year)s") % {
        "from": left,
        "from_year": start.year,
        "to": right,
        "to_year": end.year,
    }


def short_date(value):
    return f"{value.day} {MONTHS[value.month - 1]} {value.year}"


def bucket_end(current, bucket):
    if bucket == "day":
        return current
    if bucket == "week":
        return current + timedelta(days=6)
    if bucket == "month":
        return shift_months(current, 1) - timedelta(days=1)
    return date(current.year, 12, 31)


def partial_buckets(start, end, bucket, today=None):
    if today is None:
        today = end
    info = {}
    for current in iter_buckets(start, end, bucket):
        final = bucket_end(current, bucket)
        clipped_start = max(current, start)
        clipped_end = min(final, end)
        days = max(0, (clipped_end - clipped_start).days + 1)
        total = (final - current).days + 1
        in_progress = end == today and current <= today <= final
        partial = days < total or in_progress
        if in_progress:
            note = gettext("in progress")
        elif partial:
            note = gettext("partial %(label)s, %(days)s of %(total)s days") % {
                "label": BUCKET_NOUNS[bucket],
                "days": days,
                "total": total,
            }
        else:
            note = ""
        info[current] = {
            "partial": partial,
            "in_progress": in_progress,
            "days": days,
            "total": total,
            "note": note,
        }
    return info


def _fallback_range(today, earliest, reason):
    resolved = resolve_range(DEFAULT_RANGE, today, earliest)
    resolved["fallback"] = reason
    return resolved


def resolve_range(key, today, earliest, date_from=None, date_to=None):
    if key not in RANGE_KEYS:
        key = DEFAULT_RANGE
    previous = None
    if key == "custom":
        if date_from is None or date_to is None or date_from > date_to:
            return _fallback_range(today, earliest, "invalid")
        start = date_from
        end = min(date_to, today)
        if start > end:
            return _fallback_range(today, earliest, "invalid")
        days = (end - start).days + 1
        if days > MAX_RANGE_DAYS:
            return _fallback_range(today, earliest, "too_long")
        try:
            previous = {"start": start - timedelta(days=days), "end": start - timedelta(days=1)}
        except OverflowError:
            previous = None
        bucket = "week"
    elif key == "all":
        start = earliest.replace(day=1) if earliest else None
        end = today
        bucket = "month"
    else:
        end = today
        if key == "1y":
            start = shift_years(today, -1) + timedelta(days=1)
            bucket = "month"
        else:
            start = today - timedelta(days=RANGE_DAYS[key] - 1)
            bucket = "week"
        span = (end - start).days + 1
        previous_end = start - timedelta(days=1)
        previous = {
            "start": previous_end - timedelta(days=span - 1),
            "end": previous_end,
        }
    return {
        "key": key,
        "start": start,
        "end": end,
        "bucket": bucket,
        "previous": previous,
        "label": period_label(start, end),
        "partial": partial_buckets(start, end, bucket, today) if start else {},
    }


def session_span(user, program=None):
    queryset = WorkoutSession.objects.filter(owner=user)
    if program:
        queryset = queryset.filter(program=program)
    return queryset.aggregate(first=Min("session_date"), last=Max("session_date"))


def session_dates(user, start, end, program=None):
    queryset = WorkoutSession.objects.filter(owner=user)
    if start is not None:
        queryset = queryset.filter(session_date__gte=start)
    if end is not None:
        queryset = queryset.filter(session_date__lte=end)
    if program:
        queryset = queryset.filter(program=program)
    return list(queryset.order_by("session_date").values_list("session_date", flat=True).distinct())


def training_streaks(dates, today):
    ordered = sorted(set(dates))
    longest = 0
    run = 0
    previous = None
    for current in ordered:
        run = run + 1 if previous is not None and current == previous + timedelta(days=1) else 1
        longest = max(longest, run)
        previous = current
    last = ordered[-1] if ordered else None
    current_streak = run if last is not None and (today - last).days <= 1 else None
    return {"longest": longest, "current": current_streak, "last": last, "days": len(ordered)}


def _year_chunks(start, end):
    for year in range(start.year, end.year + 1):
        yield max(start, date(year, 1, 1)), min(end, date(year, 12, 31))


def series_for_range(user, metric, bucket, start, end, moving_average, program):
    if start is None or (end - start).days <= MAX_RANGE_DAYS:
        return series_data(user, metric, bucket, None, start, end, moving_average, program)
    if bucket not in {"month", "year"}:
        return series_data(user, metric, bucket, None, start, end, False, program)
    items = []
    for chunk_start, chunk_end in _year_chunks(start, end):
        chunk = series_data(user, metric, bucket, None, chunk_start, chunk_end, False, program)
        items.extend(chunk["items"])
    return {"bucket": bucket, "group_by": None, "count": len(items), "items": items}


def nice_max(value):
    if value is None or not math.isfinite(float(value)) or value <= 0:
        return 1.0
    exponent = math.floor(math.log10(value))
    for multiplier in (1, 2, 4, 5, 10):
        candidate = multiplier * (10**exponent)
        if candidate >= value:
            return float(candidate)
    return float(10 ** (exponent + 1))


def _round_coord(value):
    if value is None or not math.isfinite(float(value)):
        return 0.0
    return round(float(value), 2)


def _tick_label(value, unit):
    number = Decimal(f"{value:g}")
    places = max(0, -number.as_tuple().exponent)
    text = number_format(number, decimal_pos=places)
    return f"{text}{unit}" if unit else text


def axis_ticks(maximum, unit=""):
    return [
        {"value": 0, "label": _tick_label(0, unit)},
        {"value": maximum / 2, "label": _tick_label(maximum / 2, unit)},
        {"value": maximum, "label": _tick_label(maximum, unit)},
    ]


def _full_bucket_label(value, bucket):
    if bucket == "day":
        return short_date(value)
    if bucket == "week":
        return gettext("Week of %(day)s %(month)s %(year)s") % {
            "day": value.day,
            "month": MONTHS[value.month - 1],
            "year": value.year,
        }
    if bucket == "month":
        return f"{MONTHS[value.month - 1]} {value.year}"
    return str(value.year)


def _tick_bucket_label(value, bucket, multi_year):
    if bucket == "day":
        return f"{value.day} {MONTHS[value.month - 1]}"
    if bucket == "week":
        label = f"{value.day} {MONTHS[value.month - 1]}"
        return f"{label} {value.year}" if multi_year else label
    if bucket == "month":
        if multi_year and value.month == 1:
            return str(value.year)
        return MONTHS[value.month - 1]
    return str(value.year)


def thin_indexes(count, maximum=MAX_BARS):
    if count <= maximum:
        return list(range(count))
    indexes = []
    for step in range(maximum):
        index = round(step * (count - 1) / (maximum - 1))
        if index not in indexes:
            indexes.append(index)
    return indexes


def _plot_frame():
    plot_width = CHART_WIDTH - CHART_LEFT - CHART_RIGHT
    plot_height = CHART_HEIGHT - CHART_TOP - CHART_BOTTOM
    return plot_width, plot_height


def bar_chart(points, *, unit="", bucket="week", multi_year=False, value_text=None, aria_label=""):
    plot_width, plot_height = _plot_frame()
    maximum = nice_max(max((point["value"] for point in points), default=0))
    ticks = axis_ticks(maximum, unit)
    count = len(points)
    slot = plot_width / count if count else plot_width
    bar_width = slot * 0.62
    bars = []
    ma_points = []
    for index, point in enumerate(points):
        value = point["value"]
        height = plot_height * (value / maximum) if maximum else 0
        x = CHART_LEFT + slot * index + (slot - bar_width) / 2
        y = CHART_TOP + plot_height - height
        label = _full_bucket_label(point["date"], bucket)
        text = value_text(point) if value_text else _tick_label(value, unit)
        title = f"{label}: {text}"
        if point.get("note"):
            title = f"{title}, {point['note']}"
        bars.append(
            {
                "x": _round_coord(x),
                "y": _round_coord(y),
                "width": _round_coord(bar_width),
                "height": _round_coord(height),
                "title": title,
                "partial": point.get("partial", False),
                "in_progress": point.get("in_progress", False),
                "empty": point.get("empty", False),
                "index": index,
            }
        )
        if point.get("moving_average") is not None:
            ma_value = point["moving_average"]
            ma_y = CHART_TOP + plot_height - plot_height * (ma_value / maximum)
            ma_points.append(
                f"{_round_coord(CHART_LEFT + slot * index + slot / 2)},{_round_coord(ma_y)}"
            )
    indexes = thin_indexes(count)
    xlabels = [
        {
            "x": _round_coord(CHART_LEFT + slot * index + slot / 2),
            "label": _tick_bucket_label(points[index]["date"], bucket, multi_year),
        }
        for index in indexes
    ]
    tick_positions = [
        {"y": _round_coord(CHART_TOP + plot_height), "label": ticks[0]["label"]},
        {
            "y": _round_coord(CHART_TOP + plot_height / 2),
            "label": ticks[1]["label"],
        },
        {"y": _round_coord(CHART_TOP), "label": ticks[2]["label"]},
    ]
    return {
        "kind": "bars",
        "width": CHART_WIDTH,
        "height": CHART_HEIGHT,
        "left": CHART_LEFT,
        "right": CHART_RIGHT,
        "top": CHART_TOP,
        "bottom": CHART_BOTTOM,
        "plot_bottom": _round_coord(CHART_TOP + plot_height),
        "right_edge": CHART_WIDTH - CHART_RIGHT,
        "slots": count,
        "bars": bars,
        "line": " ".join(ma_points),
        "has_line": len(ma_points) >= 2,
        "xlabels": xlabels,
        "ticks": tick_positions,
        "aria_label": aria_label,
        "empty": maximum <= 1.0 and all(point["value"] == 0 for point in points),
    }


def line_chart(lines, *, x_max, x_ticks, y_unit="", aria_label=""):
    plot_width, plot_height = _plot_frame()
    values = [value for line in lines for _, value in line["points"]]
    maximum = nice_max(max(values, default=0))
    x_max = x_max if x_max > 0 else 1

    def project(x_value, y_value):
        x = CHART_LEFT + plot_width * (x_value / x_max)
        y = CHART_TOP + plot_height - plot_height * (y_value / maximum)
        return f"{_round_coord(x)},{_round_coord(y)}"

    drawn = []
    for index, line in enumerate(lines):
        if not line["points"]:
            continue
        projected = [project(x, y) for x, y in line["points"]]
        dots = []
        if len(projected) == 1:
            x, y = projected[0].split(",")
            dots.append({"x": x, "y": y})
        drawn.append(
            {
                "label": line["label"],
                "class": f"series-{index + 1}",
                "points": " ".join(projected),
                "dots": dots,
            }
        )
    tick_positions = [
        {"y": _round_coord(CHART_TOP + plot_height), "label": _tick_label(0, y_unit)},
        {
            "y": _round_coord(CHART_TOP + plot_height / 2),
            "label": _tick_label(maximum / 2, y_unit),
        },
        {"y": _round_coord(CHART_TOP), "label": _tick_label(maximum, y_unit)},
    ]
    xlabels = [
        {
            "x": _round_coord(CHART_LEFT + plot_width * (position / x_max)),
            "label": label,
        }
        for position, label in x_ticks
    ]
    return {
        "kind": "lines",
        "width": CHART_WIDTH,
        "height": CHART_HEIGHT,
        "left": CHART_LEFT,
        "right": CHART_RIGHT,
        "top": CHART_TOP,
        "bottom": CHART_BOTTOM,
        "plot_bottom": _round_coord(CHART_TOP + plot_height),
        "right_edge": CHART_WIDTH - CHART_RIGHT,
        "lines": drawn,
        "xlabels": xlabels,
        "ticks": tick_positions,
        "aria_label": aria_label,
        "empty": maximum <= 1.0 and all(value == 0 for value in values),
    }


def delta(current, previous, *, absolute=False, suffix="", comparison=""):
    if previous is None:
        return None
    if absolute:
        change = current - previous
        if change > 0:
            text = f"+{_rate(change)}{suffix}"
            direction = "up"
        elif change < 0:
            text = f"−{_rate(abs(change))}{suffix}"
            direction = "down"
        else:
            text = "—"
            direction = "flat"
        spoken = (
            gettext("up %(value)s") % {"value": f"{_rate(abs(change))}{suffix}"}
            if change > 0
            else gettext("down %(value)s") % {"value": f"{_rate(abs(change))}{suffix}"}
            if change < 0
            else gettext("unchanged")
        )
        return {
            "text": text,
            "class": direction,
            "aria": gettext("%(change)s versus %(comparison)s")
            % {"change": spoken, "comparison": comparison},
        }
    if previous == 0:
        return {
            "text": "—",
            "class": "flat",
            "aria": gettext("no value in %(comparison)s to compare") % {"comparison": comparison},
        }
    change = (current - previous) / previous * 100
    percent = round(abs(change))
    if change > 0:
        text = f"↑ {percent}%"
        direction = "up"
        spoken = gettext("up %(percent)s percent") % {"percent": percent}
    elif change < 0:
        text = f"↓ {percent}%"
        direction = "down"
        spoken = gettext("down %(percent)s percent") % {"percent": percent}
    else:
        text = "—"
        direction = "flat"
        spoken = gettext("unchanged")
    return {
        "text": text,
        "class": direction,
        "aria": gettext("%(change)s versus %(comparison)s")
        % {"change": spoken, "comparison": comparison},
    }


def format_tonnes(kg):
    return f"{number_format(round(float(kg) / 1000, 1), decimal_pos=1)} t"


def format_hours(hours):
    return f"{number_format(round(float(hours), 1), decimal_pos=1)} h"


def format_kg(kg):
    return f"{number_format(round(float(kg), 1), decimal_pos=1)} kg"


def format_int(value):
    return number_format(int(value))


def _rate(value):
    return number_format(round(float(value), 1), decimal_pos=1)


PER_WEEK = gettext_lazy("/wk")


def _last_session_text(last, today):
    if last is None:
        return gettext("no sessions yet")
    days = (today - last).days
    if days <= 0:
        return gettext("last session today")
    if days == 1:
        return gettext("last session yesterday")
    return ngettext("last session %(days)s day ago", "last session %(days)s days ago", days) % {
        "days": days
    }


def _kpi_cards(summary, previous, comparison):
    cards = [
        {
            "key": "sessions",
            "label": gettext("Sessions"),
            "value": format_int(summary["sessions"]),
            "delta": delta(
                summary["sessions"],
                previous["sessions"] if previous else None,
                comparison=comparison,
            ),
        },
        {
            "key": "volume",
            "label": gettext("Volume"),
            "value": format_tonnes(summary["volume_kg"]),
            "delta": delta(
                summary["volume_kg"],
                previous["volume_kg"] if previous else None,
                comparison=comparison,
            ),
        },
        {
            "key": "hours",
            "label": gettext("Training time"),
            "value": format_hours(summary["hours"]),
            "delta": delta(
                summary["hours"],
                previous["hours"] if previous else None,
                comparison=comparison,
            ),
        },
        {
            "key": "sets",
            "label": gettext("Sets"),
            "value": format_int(summary["sets"]),
            "delta": delta(
                summary["sets"],
                previous["sets"] if previous else None,
                comparison=comparison,
            ),
        },
        {
            "key": "per-week",
            "label": gettext("Per week"),
            "value": _rate(summary["sessions_per_week"]),
            "delta": delta(
                summary["sessions_per_week"],
                previous["sessions_per_week"] if previous else None,
                absolute=True,
                suffix=str(PER_WEEK),
                comparison=comparison,
            ),
        },
    ]
    return cards


def _training_load(user, resolved, program):
    start = resolved["start"]
    end = resolved["end"]
    tonnage = {}
    for item in _chunked_day_series(user, "volume", start, end, program):
        day = date.fromisoformat(item["bucket_start"])
        tonnage[day] = tonnage.get(day, 0) + float(item["value"])
    trained = set(session_dates(user, start, end, program))
    days = [day for day in sorted(tonnage) if day in trained]
    weekly = len(days) > TRAINING_LOAD_MAX_BARS
    if weekly:
        grouped = {}
        for day in days:
            monday = day - timedelta(days=day.weekday())
            grouped[monday] = grouped.get(monday, 0) + tonnage[day]
        tonnage = grouped
        days = sorted(grouped)
    points = []
    rows = []
    for index, day in enumerate(days):
        window = [tonnage[other] for other in days[max(0, index - 3) : index + 1]]
        moving = sum(window) / len(window) / 1000 if len(window) >= 4 else None
        points.append(
            {
                "date": day,
                "value": tonnage[day] / 1000,
                "moving_average": moving,
                "partial": False,
                "in_progress": False,
                "note": "",
            }
        )
        rows.append({"date": short_date(day), "text": format_tonnes(tonnage[day])})

    caption = (
        gettext("Tonnage per training week from %(period)s")
        if weekly
        else gettext("Tonnage per training day from %(period)s")
    ) % {"period": resolved["label"]}
    chart = bar_chart(
        points,
        unit=" t",
        bucket="week" if weekly else "day",
        multi_year=start is not None and start.year != end.year,
        value_text=lambda point: format_tonnes(point["value"] * 1000),
        aria_label=caption,
    )
    return {
        "chart": chart,
        "caption": caption,
        "weekly": weekly,
        "rows": rows,
        "has_moving_average": len(points) >= 4 and chart["has_line"],
        "empty": chart["empty"],
        "empty_text": gettext("No volume in this period."),
    }


def _group_color(index, count):
    return f"hsl({index * 360 / count:.2f}, 65%, 45%)"


def muscle_totals_card(user, start, end, program):
    rows = muscle_totals(user, start, end, program)
    rows.sort(key=lambda row: (-row["sets"], row["key"]))
    total_sets = sum(row["sets"] for row in rows)
    groups = len(rows)
    items = []
    cumulative = 0
    previous_edge = 0.0
    for row in rows:
        cumulative += row["sets"]
        edge = round(cumulative / total_sets * 100, 2) if total_sets else 0.0
        items.append(
            {
                "key": row["key"],
                "label": gettext("Other") if row["key"] == "Other" else row["key"],
                "sets": row["sets"],
                "volume": format_tonnes(row["volume_kg"]),
                "share": round(edge) - round(previous_edge),
                "width": edge - previous_edge,
                "color": _group_color(len(items), groups),
            }
        )
        previous_edge = edge
    return {
        "items": items,
        "total_sets": total_sets,
        "aria_label": gettext("Share of sets per muscle group: %(shares)s")
        % {
            "shares": ", ".join(
                gettext("%(group)s %(share)s percent")
                % {"group": item["label"], "share": item["share"]}
                for item in items
            )
        },
    }


def _consistency_card(user, start, end, today, program):
    dates = session_dates(user, start, end, program)
    streaks = training_streaks(session_dates(user, None, end, program), today)
    streaks["days"] = len(set(dates))

    heat_start = max(start, end - timedelta(days=HEATMAP_DAYS))
    grid_start = heat_start - timedelta(days=heat_start.weekday())
    grid_end = end + timedelta(days=6 - end.weekday())
    day_rows = series_data(user, "sessions", "day", None, heat_start, end, False, program)["items"]
    counts = {date.fromisoformat(item["bucket_start"]): int(item["value"]) for item in day_rows}
    weeks = []
    month_label = None
    last_label_column = None
    current = grid_start
    while current <= grid_end:
        column = (current - grid_start).days // 7
        cells = []
        for offset in range(7):
            day = current + timedelta(days=offset)
            active = heat_start <= day <= end
            count = counts.get(day, 0) if active else None
            level = (
                None
                if not active
                else 0
                if count == 0
                else 1
                if count == 1
                else 2
                if count < 3
                else 3
            )
            if not active:
                title = ""
            elif count == 0:
                title = gettext("%(date)s: no training") % {"date": short_date(day)}
            else:
                title = ngettext(
                    "%(date)s: %(count)s session", "%(date)s: %(count)s sessions", count
                ) % {"date": short_date(day), "count": count}
            cells.append(
                {
                    "date": day,
                    "level": level,
                    "count": count,
                    "title": title,
                    "label": short_date(day),
                }
            )
        week_label = ""
        first = cells[0]
        if first["date"] >= heat_start:
            this_month = MONTHS[first["date"].month - 1]
            if this_month != month_label:
                month_label = this_month
                if last_label_column is None or column - last_label_column >= 4:
                    last_label_column = column
                    week_label = this_month
        weeks.append({"cells": cells, "label": week_label})
        current += timedelta(days=7)

    heat_rows = [
        {
            "date": short_date(day),
            "weekday": WEEKDAYS[day.weekday()],
            "sessions": counts[day],
        }
        for day in sorted(counts)
        if counts[day] > 0
    ]

    weekday_rows = breakdown_data(user, "weekday", start, end, 7, program)["items"]
    busiest = max((row["sessions"] for row in weekday_rows), default=0)
    weekday_items = []
    for row, day_label in zip(weekday_rows, WEEKDAYS, strict=True):
        weekday_items.append(
            {
                "key": day_label,
                "sessions": row["sessions"],
                "sets": row["sets"],
                "volume": format_tonnes(row["volume_kg"]),
                "width": round(row["sessions"] / busiest * 100) if busiest else 0,
                "accent": busiest > 0 and row["sessions"] == busiest,
            }
        )

    return {
        "weeks": weeks,
        "has_heatmap": bool(dates),
        "heat_rows": heat_rows,
        "streaks": streaks,
        "weekdays": weekday_items,
        "busiest": busiest,
    }


def _best_lifts(user, start, end, program, kind, params, section="records", history_before=False):
    rows = personal_best_data(user, start, end, program, kind)["items"][:6]
    items = []
    for row in rows:
        set_date = local_datetime(row["set_time"]).date()
        stamp = f"{set_date.day} {MONTHS[set_date.month - 1]}"
        if set_date.year != end.year:
            stamp = f"{stamp} {set_date.year}"
        if kind == "strength":
            value = format_kg(row["value"])
            detail = f"{row['weight_kg']:g} kg × {row['reps']} · {stamp}"
        else:
            value = f"{row['value']} reps"
            detail = stamp
        if row["is_personal_best"]:
            badge = {"key": "pr", "text": gettext("NEW PR"), "class": "badge-success"}
        elif row["previous_value"] is None and history_before:
            badge = {"key": "first", "text": gettext("First recorded"), "class": "badge"}
        else:
            badge = None
        items.append(
            {
                "exercise": row["exercise"],
                "value": value,
                "detail": detail,
                "badge": badge,
                "url": _exercise_url(row["exercise"], params, section),
            }
        )
    return {"kind": kind, "items": items}


def _best_lifts_card(
    user, start, end, program, params, section="records", kind=None, history_before=False
):
    kinds = ("strength", "bodyweight") if kind is None else (kind,)
    card = {
        current: _best_lifts(user, start, end, program, current, params, section, history_before)
        for current in kinds
    }
    card["rows"] = card[kind]["items"] if kind is not None else []
    card["empty"] = (
        gettext("No bodyweight sets in this period.")
        if kind == "bodyweight"
        else gettext("No weighted sets in this period.")
    )
    return card


def _days_ago(value, today):
    days = (today - value).days
    if days <= 0:
        return gettext("today")
    return ngettext("%(days)s day ago", "%(days)s days ago", days) % {"days": days}


PROGRESS_SORT_FIELDS = {
    "sessions": "sessions",
    "sets": "sets",
    "tonnage": "tonnage_kg",
    "best": "best_value",
    "1rm": "best_est_1rm_kg",
}


def _sort_progress_rows(rows, sort_key):
    def name(row):
        return row["exercise"].casefold()

    if sort_key == "exercise":
        return sorted(rows, key=name)
    if sort_key == "last_change":
        return sorted(
            rows,
            key=lambda row: (
                row["last_change_date"] is None,
                -date.fromisoformat(row["last_change_date"]).toordinal()
                if row["last_change_date"]
                else 0,
                name(row),
            ),
        )
    if sort_key == "change":

        def by_change(row):
            change = _progress_change(row)
            return (change is None, not row["weighted"], -(change or 0), name(row))

        return sorted(rows, key=by_change)
    field = PROGRESS_SORT_FIELDS[sort_key]
    return sorted(rows, key=lambda row: (row[field] is None, -(row[field] or 0), name(row)))


def _progress_change(row):
    if not row["first_value"]:
        return None
    if row["weighted"]:
        return (row["best_value"] - row["first_value"]) / row["first_value"]
    return row["best_value"] - row["first_value"]


def _progress_sort_headers(params, section, current):
    path = reverse(_section_name(section))
    headers = {}
    for key in PROGRESS_SORT_KEYS:
        active = key == current
        headers[key] = {
            "url": filtered_url(path, {**params, "sort": key}),
            "current": active,
            "aria": ("ascending" if key == "exercise" else "descending") if active else "",
        }
    return headers


def _exercise_progress_card(user, start, end, program, today, params, section="progress"):
    sort_key = params.get("sort") or DEFAULT_PROGRESS_SORT
    rows = _sort_progress_rows(exercise_progress_data(user, start, end, program)["items"], sort_key)
    table = []
    gain = None
    for row in rows:
        suffix = " kg" if row["weighted"] else " reps"
        best = (
            format_kg(row["best_value"])
            if row["weighted"]
            else ngettext("%(count)s rep", "%(count)s reps", int(row["best_value"]))
            % {"count": format_int(row["best_value"])}
        )
        changed = (
            date.fromisoformat(row["last_change_date"])
            if row["last_change_date"] is not None
            else None
        )
        item = {
            "exercise": row["exercise"],
            "muscle_group": row["muscle_group"],
            "sessions": format_int(row["sessions"]),
            "sets": format_int(row["sets"]),
            "best": best,
            "best_date": short_date(date.fromisoformat(row["best_date"])),
            "tonnage": format_tonnes(row["tonnage_kg"]) if row["tonnage_kg"] else None,
            "change": delta(
                row["best_value"],
                row["first_value"],
                absolute=not row["weighted"],
                suffix=suffix,
                comparison=gettext("the first session in this period"),
            ),
            "last_change": (
                {
                    "date": short_date(changed),
                    "direction": row["last_change_direction"],
                    "ago": _days_ago(changed, today),
                }
                if changed
                else None
            ),
            "best_1rm": (
                format_kg(row["best_est_1rm_kg"]) if row["best_est_1rm_kg"] is not None else "—"
            ),
            "best_1rm_date": (
                short_date(date.fromisoformat(row["best_est_1rm_date"]))
                if row["best_est_1rm_date"] is not None
                else ""
            ),
            "url": _exercise_url(row["exercise"], params, section),
        }
        table.append(item)
        if row["first_value"] and row["best_value"] > row["first_value"]:
            change = (row["best_value"] - row["first_value"]) / row["first_value"]
            if gain is None or change > gain[0]:
                gain = (change, item)
    return {
        "rows": table,
        "has_rows": bool(table),
        "count": len(table),
        "sort": {"headers": _progress_sort_headers(params, section, sort_key)},
        "gain": (
            {"exercise": gain[1]["exercise"], "text": gain[1]["change"]["text"]}
            if gain and gain[1]["change"]
            else None
        ),
    }


def _chunked_day_series(user, metric, start, end, program):
    if start is None or (end - start).days <= MAX_RANGE_DAYS:
        return series_data(user, metric, "day", None, start, end, False, program)["items"]
    items = []
    for chunk_start, chunk_end in _year_chunks(start, end):
        chunk = series_data(user, metric, "day", None, chunk_start, chunk_end, False, program)
        items.extend(chunk["items"])
    return items


def week_slots(start, end):
    slots = []
    last = end - timedelta(days=end.weekday())
    current = start - timedelta(days=start.weekday())
    while current <= last:
        slots.append(current)
        current += timedelta(days=7)
    return slots


def _weekly_card(user, resolved, program, sessions_per_week, today):
    start = resolved["start"]
    end = resolved["end"]
    counts = {}
    for item in _chunked_day_series(user, "sessions", start, end, program):
        day = date.fromisoformat(item["bucket_start"])
        week = day - timedelta(days=day.weekday())
        counts[week] = counts.get(week, 0) + int(item["value"])
    partial = partial_buckets(start, end, "week", today)
    slots = week_slots(start, end)
    points = []
    for week in slots:
        info = partial.get(week, {})
        sessions_in_week = counts.get(week, 0)
        points.append(
            {
                "date": week,
                "value": sessions_in_week,
                "empty": sessions_in_week == 0,
                "partial": info.get("partial", False),
                "in_progress": info.get("in_progress", False),
                "note": info.get("note", ""),
            }
        )
    chart = bar_chart(
        points,
        unit="",
        bucket="week",
        multi_year=start.year != end.year,
        value_text=lambda point: format_int(point["value"]),
        aria_label=gettext("Workouts per week from %(period)s") % {"period": resolved["label"]},
    )
    sessions = sum(counts.values())
    return {
        "chart": chart,
        "has_data": any(counts.values()),
        "empty": chart["empty"],
        "sessions": format_int(sessions),
        "per_week": _rate(sessions_per_week),
        "best_week": format_int(max(counts.values(), default=0)),
    }


def _month_tick_positions(year):
    return [
        (date(year, month, 1).timetuple().tm_yday, MONTHS[month - 1]) for month in range(1, 13, 3)
    ]


def _volume_card(user, today, program, metric=DEFAULT_YEARLY_METRIC):
    sessions_mode = metric == "sessions"
    curve_key = "cumulative_sessions" if sessions_mode else "cumulative_volume_kg"
    pace_key = "sessions" if sessions_mode else "volume_kg"
    format_total = format_int if sessions_mode else format_tonnes
    format_pace = _rate if sessions_mode else format_tonnes
    focus = today.year
    yearly = yearly_data(user, program)
    years = [item["year"] for item in yearly["items"]]
    by_year = {item["year"]: item for item in yearly["items"]}
    drawn = [year for year in sorted(years, reverse=True) if year <= focus][:3]
    curve = curve_data(user, focus, sorted(drawn), today, program) if drawn else {"items": []}

    grouped = {year: [] for year in sorted(drawn)}
    for item in curve["items"]:
        grouped.setdefault(item["year"], []).append(item)

    lines = []
    for year in sorted(drawn, reverse=True):
        points = [
            (
                item["day_of_year"],
                item["cumulative_sessions"]
                if sessions_mode
                else item["cumulative_volume_kg"] / 1000,
            )
            for item in grouped[year]
        ]
        lines.append({"label": str(year), "points": points})
    if drawn:
        joined = ", ".join(str(year) for year in sorted(drawn, reverse=True))
        aria_label = (
            gettext("Cumulative sessions for %(years)s") % {"years": joined}
            if sessions_mode
            else gettext("Cumulative volume for %(years)s") % {"years": joined}
        )
    else:
        aria_label = (
            gettext("Cumulative sessions") if sessions_mode else gettext("Cumulative volume")
        )
    chart = line_chart(
        lines,
        x_max=366,
        x_ticks=_month_tick_positions(focus),
        y_unit="" if sessions_mode else " t",
        aria_label=aria_label,
    )

    totals_rows = [
        {
            "year": year,
            "sessions": by_year[year]["sessions"],
            "sets": by_year[year]["sets"],
            "volume": format_tonnes(by_year[year]["volume_kg"]),
            "hours": format_hours(by_year[year]["hours"]),
        }
        for year in sorted(drawn, reverse=True)
    ]

    month_rows = []
    for month in range(1, 13):
        cells = []
        for year in sorted(drawn, reverse=True):
            month_items = [
                item
                for item in grouped.get(year, [])
                if date.fromisoformat(item["date"]).month == month
            ]
            cells.append(
                {
                    "year": year,
                    "value": (format_total(month_items[-1][curve_key]) if month_items else "—"),
                }
            )
        month_rows.append({"month": MONTHS[month - 1], "cells": cells})

    pace = pace_data(user, focus, today, program)
    elapsed_days = (today - date(focus, 1, 1)).days + 1
    can_project = elapsed_days >= 28
    footer = {
        "ytd": format_total(pace["ytd"][pace_key]),
        "last_year": format_total(pace["last_year_to_date"][pace_key]),
        "can_project": can_project,
        "projected": (format_total(round(pace["projected"][pace_key])) if can_project else None),
        "needed_per_week": (
            format_pace(pace["needed_per_week"][pace_key]) + str(PER_WEEK) if can_project else None
        ),
    }

    return {
        "focus": focus,
        "metric": metric,
        "metric_options": _options(YEARLY_METRICS, YEARLY_METRIC_LABELS, metric),
        "month_heading": (
            gettext("Cumulative sessions by month")
            if sessions_mode
            else gettext("Cumulative volume by month")
        ),
        "month_caption": (
            gettext("Cumulative sessions at each month end")
            if sessions_mode
            else gettext("Cumulative volume at each month end")
        ),
        "drawn": sorted(drawn, reverse=True),
        "has_data": bool(drawn),
        "chart": chart,
        "totals_rows": totals_rows,
        "month_rows": month_rows,
        "month_years": sorted(drawn, reverse=True),
        "footer": footer,
    }


def _highlight(nav_items, key, fact, detail=""):
    item = nav_items[key]
    return {
        "key": key,
        "label": item["label"],
        "url": item["url"],
        "fact": fact,
        "detail": detail,
    }


def _overview_highlights(nav, period_label, weekly, set_progress, muscle, best_lifts):
    items = {item["key"]: item for item in nav}
    if weekly["has_data"]:
        time_fact = gettext("%(sessions)s workouts in %(period)s") % {
            "sessions": weekly["sessions"],
            "period": period_label,
        }
        time_detail = gettext("%(per_week)s per week") % {"per_week": weekly["per_week"]}
    else:
        time_fact = gettext("No training in this period.")
        time_detail = ""

    gain = set_progress["gain"]
    progress_fact = (
        gettext("%(count)s exercises with sets") % {"count": format_int(set_progress["count"])}
        if set_progress["has_rows"]
        else gettext("No sets in this period.")
    )
    progress_detail = (
        gettext("largest gain %(exercise)s, %(change)s")
        % {"exercise": gain["exercise"], "change": gain["text"]}
        if gain
        else ""
    )

    if muscle["items"]:
        top = muscle["items"][0]
        balance_fact = gettext("%(group)s leads with %(share)s%% of sets") % {
            "group": top["label"],
            "share": top["share"],
        }
        balance_detail = ngettext("%(count)s set", "%(count)s sets", muscle["total_sets"]) % {
            "count": format_int(muscle["total_sets"])
        }
    else:
        balance_fact = gettext("No sets in this period.")
        balance_detail = ""

    rows = best_lifts["strength"]["items"] + best_lifts["bodyweight"]["items"]
    prs = sum(1 for row in rows if row["badge"] and row["badge"]["key"] == "pr")
    top_set = f"{rows[0]['exercise']} · {rows[0]['detail']}" if rows else ""
    if prs:
        records_fact = ngettext("%(count)s new PR", "%(count)s new PRs", prs) % {
            "count": format_int(prs)
        }
        records_detail = top_set
    elif rows:
        records_fact = top_set
        records_detail = gettext("No new PRs in this period.")
    else:
        records_fact = gettext("No sets in this period.")
        records_detail = ""

    return [
        _highlight(items, "time", time_fact, time_detail),
        _highlight(items, "progress", progress_fact, progress_detail),
        _highlight(items, "balance", balance_fact, balance_detail),
        _highlight(items, "records", records_fact, records_detail),
    ]


RANGE_NOTICES = {
    "invalid": gettext_lazy(
        "From has to be on or before To and not in the future, so this shows %(period)s."
    ),
    "too_long": gettext_lazy(
        "That window is longer than the five-year limit, so this shows %(period)s."
    ),
}


def _range_notice(resolved):
    reason = resolved.get("fallback")
    if reason not in RANGE_NOTICES:
        return ""
    return str(RANGE_NOTICES[reason]) % {"period": resolved["label"]}


def _range_toolbar_context(params, parsed, resolved, today):
    custom_from, custom_to = _custom_dates(params, parsed, resolved, today)
    return {
        "custom_from": custom_from,
        "custom_to": custom_to,
        "range_options": _options(RANGE_KEYS, RANGE_LABELS, resolved["key"]),
        "range_notice": _range_notice(resolved),
    }


def _comparison_text(resolved):
    label = RANGE_COMPARISON_LABELS.get(resolved["key"])
    if label is None:
        return gettext("the previous period")
    return gettext("the previous %(range)s") % {"range": label}


def build_report(user, params, today, section="overview"):
    parsed = parse_report_params(params)
    program = parsed["program"] or None
    owned = WorkoutSession.objects.filter(owner=user)
    has_data = owned.exists()
    programs = list(owned.values_list("program", flat=True).distinct().order_by("program"))
    context = {
        "has_data": has_data,
        "programs": programs,
        "selected_program": parsed["program"],
        "range_key": parsed["range"],
        "kind": parsed["kind"],
        "metric": parsed["metric"],
        "sort": parsed["sort"],
        "record_options": _record_options(parsed, section),
        "report_nav": _report_nav(parsed, section),
        "section": section,
        "section_label": _section_label(section),
        "reports_url": filtered_url(reverse("reports"), parsed),
        "toolbar_action": reverse(_section_name(section)),
    }
    if not has_data:
        return context

    span = session_span(user, program)
    resolved = resolve_range(parsed["range"], today, span["first"], parsed["from"], parsed["to"])
    context.update(
        {
            "range": resolved,
            "period_label": resolved["label"],
            "last_session_text": _last_session_text(span["last"], today),
            **_range_toolbar_context(params, parsed, resolved, today),
        }
    )

    start = resolved["start"]
    end = resolved["end"]
    history_before = start is not None and span["first"] is not None and span["first"] < start
    previous_window = resolved["previous"]
    summary = summary_data(user, start, end, program)
    previous = (
        summary_data(user, previous_window["start"], previous_window["end"], program)
        if previous_window
        else None
    )
    comparison = _comparison_text(resolved) if previous_window else gettext("the previous period")
    context.update(
        {
            "summary": summary,
            "previous": previous,
            "comparison": comparison,
            "kpis": _kpi_cards(summary, previous, comparison),
            "range_empty": summary["sessions"] == 0,
        }
    )
    if summary["sessions"] == 0:
        return context

    if section == "time":
        context["weekly"] = _weekly_card(
            user, resolved, program, summary["sessions_per_week"], today
        )
        context["consistency"] = _consistency_card(user, start, end, today, program)
    elif section == "progress":
        context["set_progress"] = _exercise_progress_card(
            user, start, end, program, today, parsed, "progress"
        )
        context["training_load"] = _training_load(user, resolved, program)
    elif section == "balance":
        context["muscle"] = muscle_totals_card(user, start, end, program)
    elif section == "records":
        context["best_lifts"] = _best_lifts_card(
            user, start, end, program, parsed, "records", parsed["kind"], history_before
        )
    else:
        context["yearly"] = _volume_card(user, today, program, parsed["metric"])
        context["overview_highlights"] = _overview_highlights(
            context["report_nav"],
            resolved["label"],
            _weekly_card(user, resolved, program, summary["sessions_per_week"], today),
            _exercise_progress_card(user, start, end, program, today, parsed, "progress"),
            muscle_totals_card(user, start, end, program),
            _best_lifts_card(user, start, end, program, parsed, "records", None, history_before),
        )
    return context


def build_exercise_report(user, name, params, today):
    parsed = parse_report_params(params)
    program = parsed["program"] or None
    if not Exercise.objects.filter(owner=user, name=name).exists():
        return None
    owned = WorkoutSession.objects.filter(owner=user)
    programs = list(owned.values_list("program", flat=True).distinct().order_by("program"))
    span = session_span(user, program)
    resolved = resolve_range(parsed["range"], today, span["first"], parsed["from"], parsed["to"])
    section = parsed["section"] or "progress"
    start = resolved["start"]
    end = resolved["end"]
    items = progress_data(user, name, start, end, "session", program)["items"]
    records = exercise_record_data(user, name, start, end, program)["items"]
    names = (
        owned_sets(user, start=start, end=end, program=program)
        .values_list("exercise__name", flat=True)
        .distinct()
        .order_by("exercise__name")
    )
    exercise_options = [
        {
            "exercise": option,
            "url": _exercise_url(option, parsed, section),
            "current": option == name,
        }
        for option in names
    ]

    uses_1rm = any(item["best_est_1rm_kg"] is not None for item in items)
    value_key = "best_est_1rm_kg" if uses_1rm else "max_reps"
    unit = " kg" if uses_1rm else " reps"
    metric_label = gettext("Estimated 1RM") if uses_1rm else gettext("Max reps")
    points = [
        (index, item[value_key]) for index, item in enumerate(items) if item[value_key] is not None
    ]
    indexes = thin_indexes(len(items), maximum=7)
    x_ticks = []
    for index in indexes:
        item_date = date.fromisoformat(items[index]["date"])
        x_ticks.append((index, f"{item_date.day} {MONTHS[item_date.month - 1]}"))
    chart = line_chart(
        [{"label": name, "points": points}],
        x_max=max(len(items) - 1, 1),
        x_ticks=x_ticks,
        y_unit=unit,
        aria_label=gettext("%(metric)s for %(exercise)s from %(period)s")
        % {"metric": metric_label, "exercise": name, "period": resolved["label"]},
    )
    best_set_points = [(index, item["best_set_volume_kg"]) for index, item in enumerate(items)]
    volume_chart = (
        line_chart(
            [{"label": name, "points": best_set_points}],
            x_max=max(len(items) - 1, 1),
            x_ticks=x_ticks,
            y_unit=" kg",
            aria_label=gettext("Set total weight for %(exercise)s from %(period)s")
            % {"exercise": name, "period": resolved["label"]},
        )
        if any(item["best_set_volume_kg"] > 0 for item in items)
        else None
    )
    table_rows = [
        {
            "date": short_date(date.fromisoformat(item["date"])),
            "sets": item["sets"],
            "best_set": format_kg(item["best_set_volume_kg"]),
            "estimate": format_kg(item["best_est_1rm_kg"])
            if item["best_est_1rm_kg"] is not None
            else "—",
            "top_weight": format_kg(item["top_weight_kg"])
            if item["top_weight_kg"] is not None
            else "—",
            "reps": item["max_reps"],
            "volume": format_tonnes(item["volume_kg"]),
        }
        for item in items
    ]
    record_rows = [
        {
            "reps": row["reps"],
            "set_count": row["set_count"],
            "top_weight": format_kg(row["top_weight_kg"])
            if row["top_weight_kg"] is not None
            else "—",
            "estimate": format_kg(row["best_est_1rm_kg"])
            if row["best_est_1rm_kg"] is not None
            else "—",
            "volume": format_kg(row["volume_kg"]),
            "set_time": local_datetime(row["set_time"]),
        }
        for row in records
    ]
    return {
        "has_data": True,
        "exercise": name,
        "programs": programs,
        "selected_program": parsed["program"],
        "range_key": parsed["range"],
        "range": resolved,
        "period_label": resolved["label"],
        "kind": parsed["kind"],
        "metric": parsed["metric"],
        "toolbar_action": reverse("report_exercise", kwargs={"name": name}),
        "toolbar_section": parsed["section"],
        **_range_toolbar_context(params, parsed, resolved, today),
        "report_nav": _report_nav(parsed, section),
        "reports_url": filtered_url(reverse("reports"), parsed),
        "exercise_options": exercise_options,
        "metric_label": metric_label,
        "chart": chart,
        "volume_chart": volume_chart,
        "has_points": bool(items),
        "table_rows": table_rows,
        "record_rows": record_rows,
    }
