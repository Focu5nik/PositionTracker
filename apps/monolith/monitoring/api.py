from apps.monolith.integrations.tracker import exceptions as tracker

from .access import AuthenticationRequired, CompanyNotFound, TrackerDisabled
from .runs.service import InvalidLocationData, InvalidLocationSelection


def error_details(error: Exception) -> tuple[dict[str, object], int] | None:
    match error:
        case AuthenticationRequired():
            return {"detail": "Authentication required."}, 403
        case CompanyNotFound():
            return {"detail": "Company not found."}, 404
        case TrackerDisabled():
            return {"detail": "Tracker is disabled."}, 403
        case InvalidLocationSelection():
            return {"detail": "Select active branches of this company."}, 422
        case InvalidLocationData():
            return {"detail": "Invalid branch coordinates or listings."}, 422
        case tracker.ProjectNotFound():
            return {"detail": "Project not found."}, 404
        case tracker.ProjectAlreadyExists():
            return {
                "detail": "A project already exists for this company and catalog."
            }, 409
        case tracker.ProjectVersionConflict():
            return {
                "detail": "Project version conflict.",
                "current_version": error.current_version,
            }, 409
        case tracker.InvalidProjectSettings():
            return {"detail": "Invalid project settings."}, 422
        case tracker.RunResourceNotFound():
            return {"detail": "Resource not found."}, 404
        case tracker.InvalidHistoryPagination():
            return {"detail": "Invalid history pagination."}, 422
        case tracker.MissingCatalogProject():
            return {"detail": "A selected catalog has no Tracker project."}, 404
        case tracker.IdempotencyKeyConflict():
            return {
                "detail": "Idempotency key already used with different catalogs."
            }, 409
        case tracker.TrackerConfigurationError():
            return {"detail": "Tracker integration unavailable."}, 503
        case tracker.TrackerTimeout():
            return {"detail": "Tracker request timed out."}, 504
        case tracker.TrackerError():
            return {"detail": "Tracker request failed."}, 502
    return None
