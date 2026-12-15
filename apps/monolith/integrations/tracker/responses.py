from django.http import JsonResponse

from .client import TrackerConfigurationError
from .transport import TrackerError, TrackerTimeout


def tracker_error_response(error: TrackerError) -> JsonResponse:
    if isinstance(error, TrackerConfigurationError):
        return JsonResponse({"detail": "Tracker integration unavailable."}, status=503)
    if isinstance(error, TrackerTimeout):
        return JsonResponse({"detail": "Tracker request timed out."}, status=504)
    return JsonResponse({"detail": "Tracker request failed."}, status=502)
