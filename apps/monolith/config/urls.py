from django.contrib import admin
from django.urls import include, path

from apps.monolith.catalog.run_views import start_tracking_runs
from apps.monolith.catalog.tracker_views import get_tracker_identity
from apps.monolith.catalog.views import CompanyLocationList, LocationDetail

from . import health, session_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api-auth/", include("rest_framework.urls")),
    path("health/live", health.live),
    path("health/ready", health.ready),
    path("api/v1/auth/csrf", session_views.csrf_token, name="auth-csrf"),
    path("api/v1/auth/login", session_views.sign_in, name="auth-login"),
    path("api/v1/auth/logout", session_views.sign_out, name="auth-logout"),
    path(
        "api/v1/companies/<int:company_id>/tracking-runs",
        start_tracking_runs,
        name="company-tracking-runs",
    ),
    path(
        "api/v1/companies/<int:company_id>/locations",
        CompanyLocationList.as_view(),
        name="company-locations",
    ),
    path("api/v1/locations/<int:pk>", LocationDetail.as_view(), name="location-detail"),
    path(
        "api/v1/tenants/<int:tenant_id>/tracker/whoami",
        get_tracker_identity,
        name="tracker-whoami",
    ),
]
