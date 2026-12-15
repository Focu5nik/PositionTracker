from django.http import JsonResponse

from apps.monolith.integrations.tracker import exceptions as tracker

from .access import AuthenticationRequired, CompanyNotFound, TrackerDisabled


def error_response(
    error: AuthenticationRequired
    | CompanyNotFound
    | TrackerDisabled
    | tracker.TrackerError,
) -> JsonResponse:
    match error:
        case AuthenticationRequired():
            return JsonResponse({"detail": "Authentication required."}, status=403)
        case CompanyNotFound():
            return JsonResponse({"detail": "Company not found."}, status=404)
        case TrackerDisabled():
            return JsonResponse({"detail": "Tracker is disabled."}, status=403)
        case tracker.ProjectNotFound():
            return JsonResponse({"detail": "Project not found."}, status=404)
        case tracker.ProjectAlreadyExists():
            return JsonResponse(
                {"detail": "A project already exists for this company and catalog."},
                status=409,
            )
        case tracker.ProjectVersionConflict():
            return JsonResponse(
                {
                    "detail": "Project version conflict.",
                    "current_version": error.current_version,
                },
                status=409,
            )
        case tracker.InvalidProjectSettings():
            return JsonResponse({"detail": "Invalid project settings."}, status=422)
        case tracker.RunResourceNotFound():
            return JsonResponse({"detail": "Resource not found."}, status=404)
        case tracker.InvalidHistoryPagination():
            return JsonResponse({"detail": "Invalid history pagination."}, status=422)
        case tracker.MissingCatalogProject():
            return JsonResponse(
                {"detail": "A selected catalog has no Tracker project."}, status=404
            )
        case tracker.IdempotencyKeyConflict():
            return JsonResponse(
                {"detail": "Idempotency key already used with different catalogs."},
                status=409,
            )
        case tracker.TrackerConfigurationError():
            return JsonResponse(
                {"detail": "Tracker integration unavailable."}, status=503
            )
        case tracker.TrackerTimeout():
            return JsonResponse({"detail": "Tracker request timed out."}, status=504)
        case tracker.TrackerError():
            return JsonResponse({"detail": "Tracker request failed."}, status=502)
