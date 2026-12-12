from ninja import File, Router, UploadedFile

from parsing import InvalidCSVError
from workouts.services import EmptyImportError, ImportLimitError, import_workouts_csv

from ..contract import ApiError, envelope
from ..schemas import ImportOut

router = Router()


@router.post(
    "/imports",
    response=ImportOut,
    tags=["import"],
    summary="Import a Strong CSV export",
)
def import_csv(request, csv_file: UploadedFile = File(...)):
    try:
        raw = csv_file.read().decode("utf-8-sig")
        result = import_workouts_csv(request.auth, raw)
    except UnicodeDecodeError:
        raise ApiError(422, "validation_error", "The file is not UTF-8 text.") from None
    except (EmptyImportError, ImportLimitError, InvalidCSVError) as exc:
        raise ApiError(422, "validation_error", str(exc)) from exc
    return {
        **envelope(),
        "added_sessions": result.added_sessions,
        "skipped_sessions": result.skipped_sessions,
        "added_sets": result.added_sets,
        "skipped_sets": result.skipped_sets,
        "conflicted": result.conflicted,
        "exercises": result.exercises,
    }
