import hashlib
import hmac
import json
import secrets
import time
from datetime import date, datetime
from decimal import InvalidOperation
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Count, Q
from django.forms import modelformset_factory
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_POST

from parsing import InvalidCSVError, classify_muscle, parse_workouts

from . import pending
from .forms import (
    MUSCLE_CHOICES,
    TOKEN_NAME_TAKEN_MESSAGE,
    MuscleGroupForm,
    TokenForm,
    UploadForm,
    clean_group_name,
    muscle_group_options,
)
from .limits import MAX_UPLOAD_BYTES, MULTIPART_OVERHEAD_BYTES
from .models import ApiToken, Exercise, ExerciseMeta, WorkoutSession, WorkoutSet
from .reports import REPORT_SECTIONS, build_exercise_report, build_report
from .services import (
    EmptyImportError,
    ImportLimitError,
    compare_import,
    import_workouts_csv,
    restore_stash,
    stash_session,
)

MUSCLES_PAGE_SIZE = 100
ExerciseMetaFormSet = modelformset_factory(
    ExerciseMeta,
    form=MuscleGroupForm,
    extra=0,
    max_num=MUSCLES_PAGE_SIZE,
    absolute_max=MUSCLES_PAGE_SIZE,
)
PENDING_IMPORT_KEY = "pending_import"
UNDO_STASHES_KEY = "undo_stashes"
SESSIONS_PAGE_SIZE = 25
TOO_LARGE_MESSAGE = gettext_lazy("CSV export must be 10 MB or smaller. Choose a smaller file.")
PREVIEW_MISSING_MESSAGE = gettext_lazy(
    "Your preview expired or was not found. Upload the CSV again."
)
NO_ROWS_MESSAGE = gettext_lazy("CSV export contains no importable rows")
STORE_FAILED_MESSAGE = gettext_lazy("The upload could not be stored. Try again.")
TOKEN_MISSING_MESSAGE = gettext_lazy("That token was not found.")
UNREADABLE_FILE_MESSAGE = gettext_lazy("The file is not UTF-8 text.")
CSV_FAILURES = {
    "Invalid CSV: ": gettext_lazy("Invalid CSV: %(detail)s"),
    "Missing required CSV headers: ": gettext_lazy("Missing required CSV headers: %(detail)s"),
    "CSV export exceeds the ": gettext_lazy("CSV export exceeds the %(detail)s"),
}
EMPTY_FILE_MESSAGE = gettext_lazy("CSV file is empty")


def _import_failure_message(error):
    if isinstance(error, UnicodeDecodeError):
        return UNREADABLE_FILE_MESSAGE
    detail = str(error)
    if detail == "CSV file is empty":
        return EMPTY_FILE_MESSAGE
    for prefix, template in CSV_FAILURES.items():
        if detail.startswith(prefix):
            return str(template) % {"detail": detail[len(prefix) :]}
    return detail


def _count_sessions(count):
    return ngettext("%(count)s session", "%(count)s sessions", count) % {"count": count}


def _count_sets(count):
    return ngettext("%(count)s set", "%(count)s sets", count) % {"count": count}


def _count_exercises(count):
    return ngettext("%(count)s exercise", "%(count)s exercises", count) % {"count": count}


def _import_message(result):
    sessions = _count_sessions(result.added_sessions)
    sets = _count_sets(result.added_sets)
    notes = []
    if result.skipped_sets:
        notes.append(
            gettext("%(count)s skipped as already stored or repeated in the file")
            % {"count": result.skipped_sets}
        )
    if result.conflicted:
        notes.append(
            ngettext(
                "%(count)s conflict kept as stored",
                "%(count)s conflicts kept as stored",
                result.conflicted,
            )
            % {"count": result.conflicted}
        )
    if notes:
        return gettext("Imported %(sessions)s and %(sets)s. (%(notes)s)") % {
            "sessions": sessions,
            "sets": sets,
            "notes": "; ".join(notes),
        }
    return gettext("Imported %(sessions)s and %(sets)s.") % {
        "sessions": sessions,
        "sets": sets,
    }


WARNING_CAUSES = {
    "distance out of range; stored as null": gettext_lazy("distance out of range; stored as null"),
    "estimated 1RM out of range; stored as null": gettext_lazy(
        "estimated 1RM out of range; stored as null"
    ),
    "incomplete row; row skipped": gettext_lazy("incomplete row; row skipped"),
    "invalid RPE; stored as null": gettext_lazy("invalid RPE; stored as null"),
    "invalid date; row skipped": gettext_lazy("invalid date; row skipped"),
    "invalid distance; stored as null": gettext_lazy("invalid distance; stored as null"),
    "invalid duration; stored as null": gettext_lazy("invalid duration; stored as null"),
    "invalid reps; row skipped": gettext_lazy("invalid reps; row skipped"),
    "invalid seconds; stored as null": gettext_lazy("invalid seconds; stored as null"),
    "invalid set order; row skipped": gettext_lazy("invalid set order; row skipped"),
    "invalid weight; stored as null": gettext_lazy("invalid weight; stored as null"),
    "missing workout and exercise; row skipped": gettext_lazy(
        "missing workout and exercise; row skipped"
    ),
    "name too long; row skipped": gettext_lazy("name too long; row skipped"),
    "negative distance; stored as null": gettext_lazy("negative distance; stored as null"),
    "negative seconds; stored as null": gettext_lazy("negative seconds; stored as null"),
    "negative weight; row skipped": gettext_lazy("negative weight; row skipped"),
    "seconds out of range; stored as null": gettext_lazy("seconds out of range; stored as null"),
    "session duration differs from an earlier row; using the longest": gettext_lazy(
        "session duration differs from an earlier row; using the longest"
    ),
    "session volume out of range; row skipped": gettext_lazy(
        "session volume out of range; row skipped"
    ),
    "volume out of range; row skipped": gettext_lazy("volume out of range; row skipped"),
    "weight out of range; stored as null": gettext_lazy("weight out of range; stored as null"),
}


def translated_warnings(groups):
    for group in groups:
        group["message"] = str(WARNING_CAUSES.get(group["message"], group["message"]))
    return groups


def _discard_pending(request, import_id):
    pending.discard(import_id)
    request.session.pop(PENDING_IMPORT_KEY, None)


def _expired(request, import_id):
    _discard_pending(request, import_id)
    messages.error(request, gettext("This preview expired. Upload the CSV again."))
    return redirect("imports")


def _available_undo_stashes(request):
    return {
        stash_id: info
        for stash_id, info in request.session.get(UNDO_STASHES_KEY, {}).items()
        if pending.stash_available(stash_id)
    }


def _forget_undo_stash(request, stash_id):
    stashes = request.session.get(UNDO_STASHES_KEY, {})
    if stash_id in stashes:
        stashes.pop(stash_id)
        if stashes:
            request.session[UNDO_STASHES_KEY] = stashes
        else:
            request.session.pop(UNDO_STASHES_KEY, None)


def _optional_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _render_imports(request, form, too_large=None):
    if too_large:
        form.fields["csv_file"].widget.attrs["aria-describedby"] = (
            "id_csv_file_helptext id_csv_file_error"
        )
    return render(
        request,
        "workouts/imports.html",
        {
            "form": form,
            "too_large": too_large,
            "max_upload_bytes": MAX_UPLOAD_BYTES,
            "too_large_message": TOO_LARGE_MESSAGE,
        },
    )


@login_required
def imports(request):
    if request.method == "POST":
        content_length = request.META.get("CONTENT_LENGTH", "")
        size = int(content_length) if content_length.isdigit() else 0
        if size > MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD_BYTES:
            return _render_imports(request, UploadForm(), too_large=TOO_LARGE_MESSAGE)
        form = UploadForm(request.POST, request.FILES)
        if form.is_valid():
            upload_file = form.cleaned_data["csv_file"]
            if upload_file.size > MAX_UPLOAD_BYTES:
                form.add_error("csv_file", TOO_LARGE_MESSAGE)
            else:
                try:
                    raw = upload_file.read().decode("utf-8-sig")
                    parsed = parse_workouts(raw)
                except (UnicodeDecodeError, InvalidCSVError) as exc:
                    form.add_error("csv_file", _import_failure_message(exc))
                else:
                    if not parsed.sessions:
                        form.add_error("csv_file", NO_ROWS_MESSAGE)
                    else:
                        previous = request.session.get(PENDING_IMPORT_KEY)
                        if previous:
                            pending.discard(previous["id"])
                        pending.purge_stale()
                        import_id = secrets.token_urlsafe(16)
                        try:
                            pending.save(import_id, raw, parsed)
                        except OSError:
                            form.add_error("csv_file", STORE_FAILED_MESSAGE)
                        else:
                            request.session[PENDING_IMPORT_KEY] = {
                                "id": import_id,
                                "fingerprint": hashlib.sha256(raw.encode()).hexdigest(),
                                "created_at": time.time(),
                            }
                            return redirect("preview")
    else:
        form = UploadForm()
    return _render_imports(request, form)


@login_required
def preview(request):
    pending.purge_stale()
    stored = request.session.get(PENDING_IMPORT_KEY)
    if not stored:
        messages.warning(request, PREVIEW_MISSING_MESSAGE)
        return redirect("imports")
    import_id = stored["id"]
    if time.time() - stored.get("created_at", 0) > pending.PENDING_TTL_SECONDS:
        return _expired(request, import_id)
    summary = pending.load_summary(import_id)
    if summary is None:
        return _expired(request, import_id)
    if request.method == "POST":
        posted_id = request.POST.get("import_id", "")
        posted_fingerprint = request.POST.get("fingerprint", "")
        if not hmac.compare_digest(
            posted_id.encode(), import_id.encode()
        ) or not hmac.compare_digest(posted_fingerprint.encode(), stored["fingerprint"].encode()):
            messages.error(request, gettext("This preview is stale. Upload the CSV again."))
            return redirect("imports")
        if request.POST.get("action") == "cancel":
            _discard_pending(request, import_id)
            messages.info(request, gettext("Preview discarded. Nothing was imported."))
            return redirect("imports")
        raw = pending.load_csv(import_id)
        if raw is None:
            return _expired(request, import_id)
        try:
            result = import_workouts_csv(request.user, raw)
        except (EmptyImportError, ImportLimitError, InvalidCSVError) as exc:
            messages.error(request, _import_failure_message(exc))
            _discard_pending(request, import_id)
            return redirect("imports")
        except OperationalError as exc:
            if "lock" not in str(exc).lower():
                raise
            messages.error(request, gettext("The database was busy, please try again"))
            return redirect("preview")
        except IntegrityError:
            messages.error(
                request,
                gettext("Another import landed at the same time. Confirm again to merge."),
            )
            return redirect("preview")
        _discard_pending(request, import_id)
        messages.success(request, _import_message(result))
        return redirect("sessions")
    raw = pending.load_csv(import_id)
    if raw is None:
        return _expired(request, import_id)
    comparison = compare_import(request.user, parse_workouts(raw))
    translated_warnings(summary["warning_groups"])
    return render(
        request,
        "workouts/preview.html",
        {
            "summary": summary,
            "import_id": import_id,
            "fingerprint": stored["fingerprint"],
            "current_sessions": WorkoutSession.objects.filter(owner=request.user).count(),
            "current_sets": WorkoutSet.objects.filter(owner=request.user).count(),
            "comparison": comparison,
        },
    )


@login_required
def sessions(request):
    pending.purge_stale()
    undo_stashes = [
        {
            "id": stash_id,
            "session": info["session"],
            "deleted_at": datetime.fromisoformat(info["at"]),
        }
        for stash_id, info in reversed(_available_undo_stashes(request).items())
    ]
    owned = WorkoutSession.objects.filter(owner=request.user)
    has_data = owned.exists()
    program = request.GET.get("program", "").strip()
    query = request.GET.get("q", "").strip()
    date_from = _optional_date(request.GET.get("from", ""))
    date_to = _optional_date(request.GET.get("to", ""))
    filtered = bool(program or query or date_from or date_to)

    selected = owned
    if program:
        selected = selected.filter(program=program)
    if date_from:
        selected = selected.filter(session_date__gte=date_from)
    if date_to:
        selected = selected.filter(session_date__lte=date_to)
    if query:
        selected = selected.filter(
            Q(workout_name__icontains=query) | Q(sets__exercise__name__icontains=query)
        ).distinct()

    selected = selected.order_by("-session_date", "-id").prefetch_related("sets__exercise")
    page = Paginator(selected, SESSIONS_PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "workouts/sessions.html",
        {
            "page": page,
            "has_data": has_data,
            "filtered": filtered,
            "total_sessions": owned.count(),
            "programs": owned.values_list("program", flat=True).distinct().order_by("program"),
            "selected_program": program,
            "query": query,
            "date_from": date_from.isoformat() if date_from else "",
            "date_to": date_to.isoformat() if date_to else "",
            "undo_stashes": undo_stashes,
        },
    )


def _render_report(request, section):
    context = build_report(request.user, request.GET, timezone.localdate(), section=section)
    return render(request, "workouts/reports.html", context)


@login_required
def reports(request):
    wanted = request.GET.get("section")
    target = next((name for key, _, name in REPORT_SECTIONS if key == wanted), None)
    if target is not None and target != "reports":
        query = request.GET.copy()
        query.pop("section")
        url = reverse(target)
        return redirect(f"{url}?{query.urlencode()}" if query else url)
    return _render_report(request, "overview")


@login_required
def report_time(request):
    return _render_report(request, "time")


@login_required
def report_progress(request):
    return _render_report(request, "progress")


@login_required
def report_balance(request):
    return _render_report(request, "balance")


@login_required
def report_records(request):
    return _render_report(request, "records")


@login_required
def report_exercise(request, name):
    context = build_exercise_report(request.user, name, request.GET, timezone.localdate())
    if context is None:
        raise Http404
    return render(request, "workouts/report_exercise.html", context)


@login_required
@require_POST
def delete_sessions(request):
    owned = WorkoutSession.objects.filter(owner=request.user)
    session_total = owned.count()
    set_total = WorkoutSet.objects.filter(owner=request.user).count()
    with transaction.atomic():
        owned.delete()
        Exercise.objects.filter(owner=request.user).delete()
    messages.success(
        request,
        gettext("Deleted %(sessions)s and %(sets)s.")
        % {
            "sessions": _count_sessions(session_total),
            "sets": _count_sets(set_total),
        },
    )
    return redirect("sessions")


@login_required
@require_POST
def delete_session(request, pk):
    stash_id = secrets.token_urlsafe(16)
    confirmed = request.POST.get("confirm") == "1"
    keep_stash = False
    try:
        with transaction.atomic():
            session = get_object_or_404(WorkoutSession, owner=request.user, pk=pk)
            payload = stash_session(request.user, session)
            too_big = len(json.dumps(payload).encode("utf-8")) > pending.STASH_MAX_BYTES
            if too_big and not confirmed:
                params = request.GET.copy()
                params["confirm_delete"] = str(session.pk)
                params["open"] = str(session.pk)
                return redirect(f"{reverse('sessions')}?{params.urlencode()}")
            stashed = not too_big and pending.save_stash(stash_id, payload)
            if not stashed and not confirmed:
                messages.error(
                    request,
                    gettext(
                        "The undo backup could not be written, so the session was not deleted."
                    ),
                )
                return redirect("sessions")
            set_total = len(payload["sets"])
            session.delete()
        keep_stash = stashed
    except OperationalError as exc:
        if "lock" not in str(exc).lower():
            raise
        messages.error(
            request, gettext("The database was busy. Please try deleting the session again.")
        )
        return redirect("sessions")
    finally:
        if not keep_stash:
            pending.discard_stash(stash_id)
    if keep_stash:
        stashes = _available_undo_stashes(request)
        stashes[stash_id] = {"session": str(session), "at": timezone.now().isoformat()}
        request.session[UNDO_STASHES_KEY] = stashes
    sets = _count_sets(set_total)
    if keep_stash:
        message = gettext("Deleted %(session)s (%(sets)s).") % {
            "session": session,
            "sets": sets,
        }
    else:
        message = gettext("Deleted %(session)s (%(sets)s). No undo backup was kept.") % {
            "session": session,
            "sets": sets,
        }
    messages.success(request, message)
    return redirect("sessions")


@login_required
@require_POST
def undo_delete(request):
    stash_id = request.POST.get("stash_id", "")
    if not stash_id:
        messages.info(request, gettext("There is nothing to undo."))
        return redirect("sessions")
    payload = pending.load_stash(stash_id)
    if payload is None or payload.get("owner_id") != request.user.id:
        _forget_undo_stash(request, stash_id)
        messages.error(request, gettext("The undo backup expired or was not found."))
        return redirect("sessions")
    try:
        added = restore_stash(request.user, payload)
    except OperationalError as exc:
        if "lock" not in str(exc).lower():
            raise
        messages.error(
            request, gettext("The database was busy. Please try restoring the session again.")
        )
        return redirect("sessions")
    except ImportLimitError:
        messages.error(
            request,
            gettext(
                "The undo backup cannot be restored yet: the combined volume is out of range. "
                "Remove the overlapping session and try again; the backup is kept until it expires."
            ),
        )
        return redirect("sessions")
    except KeyError, TypeError, ValueError, InvalidOperation:
        pending.discard_stash(stash_id)
        _forget_undo_stash(request, stash_id)
        messages.error(request, gettext("The undo backup could not be read."))
        return redirect("sessions")
    pending.discard_stash(stash_id)
    _forget_undo_stash(request, stash_id)
    messages.success(
        request,
        gettext("Restored %(session)s with %(sets)s.")
        % {
            "session": payload["session"]["workout_name"],
            "sets": _count_sets(added),
        },
    )
    return redirect("sessions")


def _merge_group_spellings(forms):
    spellings = {}
    for form in forms:
        if not form.has_changed():
            continue
        value = form.cleaned_data.get("muscle_group")
        if value:
            spellings.setdefault(value.casefold(), set()).add(value)
    resolved = {key: min(values) for key, values in spellings.items()}
    for form in forms:
        value = form.cleaned_data.get("muscle_group")
        if value and form.has_changed():
            form.instance.muscle_group = resolved[value.casefold()]


def _muscle_change_message(changed):
    if not changed:
        return gettext("No changes to save.")
    if len(changed) == 1:
        meta = changed[0].instance
        return gettext("%(exercise)s → %(group)s saved.") % {
            "exercise": meta.exercise_name,
            "group": meta.muscle_group,
        }
    return gettext("Saved %(count)s muscle groups.") % {"count": len(changed)}


def _custom_groups(user):
    built_in = {choice.casefold() for choice in MUSCLE_CHOICES}
    counts = (
        ExerciseMeta.objects.filter(owner=user)
        .order_by()
        .values("muscle_group")
        .annotate(total=Count("id"))
    )
    return [
        {"name": row["muscle_group"], "total": row["total"]}
        for row in sorted(counts, key=lambda row: row["muscle_group"].casefold())
        if row["muscle_group"].casefold() not in built_in
    ]


def _muscles_url(number, query):
    params = {"page": number}
    if query:
        params["q"] = query
    return f"{reverse('muscles')}?{urlencode(params)}"


@login_required
def muscles(request):
    options = muscle_group_options(request.user)
    owned = ExerciseMeta.objects.filter(owner=request.user)
    query = (request.POST.get("q") or request.GET.get("q", "")).strip()
    matching = owned.filter(exercise_name__icontains=query) if query else owned
    page = Paginator(matching, MUSCLES_PAGE_SIZE).get_page(
        request.POST.get("page") or request.GET.get("page")
    )
    formset = ExerciseMetaFormSet(
        request.POST or None,
        queryset=page.object_list,
        form_kwargs={"options": options},
    )
    if request.method == "POST" and formset.is_valid():
        _merge_group_spellings(formset.forms)
        changed = [form for form in formset.forms if form.has_changed()]
        formset.save()
        messages.success(request, _muscle_change_message(changed))
        return redirect(_muscles_url(page.number, query))
    return render(
        request,
        "workouts/muscles.html",
        {
            "formset": formset,
            "page": page,
            "count": owned.count(),
            "query": query,
            "custom_groups": _custom_groups(request.user),
        },
    )


@login_required
@require_POST
def delete_group(request):
    name = clean_group_name(request.POST.get("group"))
    built_in = {choice.casefold() for choice in MUSCLE_CHOICES}
    if not name or name.casefold() in built_in:
        messages.error(request, gettext("That group cannot be deleted."))
        return redirect("muscles")
    metas = list(ExerciseMeta.objects.filter(owner=request.user, muscle_group=name))
    if not metas:
        messages.info(request, gettext("No exercise uses %(name)s.") % {"name": name})
        return redirect("muscles")
    for meta in metas:
        meta.muscle_group = classify_muscle(meta.exercise_name)
        meta.save(update_fields=["muscle_group"])
    messages.success(
        request,
        gettext("Deleted %(name)s. %(exercises)s reverted to the guessed group.")
        % {
            "name": name,
            "exercises": _count_exercises(len(metas)),
        },
    )
    return redirect("muscles")


@login_required
def tokens(request):
    user_tokens = ApiToken.objects.filter(owner=request.user)
    secret = None
    created_name = ""
    if request.method == "POST":
        form = TokenForm(request.POST, owner=request.user)
        if form.is_valid():
            try:
                with transaction.atomic():
                    created_name = form.cleaned_data["name"]
                    _token, secret = ApiToken.generate(
                        owner=request.user,
                        name=created_name,
                        expires_at=form.cleaned_data["expires_at"],
                    )
            except IntegrityError:
                secret = None
                created_name = ""
                form.add_error("name", TOKEN_NAME_TAKEN_MESSAGE)
            else:
                messages.success(
                    request,
                    gettext("Created %(name)s. Copy the secret now; it is shown only once.")
                    % {"name": created_name},
                )
                form = TokenForm(owner=request.user)
    else:
        form = TokenForm(owner=request.user)
    return render(
        request,
        "workouts/tokens.html",
        {
            "tokens": user_tokens,
            "form": form,
            "secret": secret,
            "created_name": created_name,
            "has_sessions": WorkoutSession.objects.filter(owner=request.user).exists(),
            "hide_language_form": secret is not None,
        },
    )


@login_required
@require_POST
def revoke_token(request, pk):
    token = ApiToken.objects.filter(owner=request.user, pk=pk).first()
    if token is None:
        messages.error(request, TOKEN_MISSING_MESSAGE)
        return redirect("tokens")
    if token.revoked_at is not None:
        messages.info(request, gettext("%(name)s was already revoked.") % {"name": token.name})
        return redirect("tokens")
    token.revoked_at = timezone.now()
    token.save(update_fields=["revoked_at"])
    messages.success(
        request,
        gettext("Revoked %(name)s. Clients using it stop working now.") % {"name": token.name},
    )
    return redirect("tokens")


@login_required
@require_POST
def delete_token(request, pk):
    token = ApiToken.objects.filter(owner=request.user, pk=pk).first()
    if token is None:
        messages.error(request, TOKEN_MISSING_MESSAGE)
        return redirect("tokens")
    if token.is_active:
        messages.error(
            request,
            gettext("Revoke %(name)s first; a working token cannot be deleted.")
            % {"name": token.name},
        )
        return redirect("tokens")
    name = token.name
    token.delete()
    messages.success(
        request, gettext("Deleted %(name)s. That name can be used again.") % {"name": name}
    )
    return redirect("tokens")
