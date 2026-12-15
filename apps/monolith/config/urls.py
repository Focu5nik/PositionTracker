from django.contrib import admin
from django.urls import include, path

from apps.monolith.integrations.tracker.diagnostics import get_tracker_identity

from . import health, session_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api-auth/", include("rest_framework.urls")),
    path("health/live", health.live),
    path("health/ready", health.ready),
    path("api/v1/auth/csrf", session_views.csrf_token, name="auth-csrf"),
    path("api/v1/auth/login", session_views.sign_in, name="auth-login"),
    path("api/v1/auth/logout", session_views.sign_out, name="auth-logout"),
    path("api/v1/", include("apps.monolith.catalog.urls")),
    path("api/v1/companies/", include("apps.monolith.monitoring.urls")),
    path(
        "api/v1/tenants/<int:tenant_id>/tracker/whoami",
        get_tracker_identity,
        name="tracker-whoami",
    ),
]
