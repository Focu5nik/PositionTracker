from django.contrib import admin
from django.urls import include, path

from apps.monolith.catalog.project_views import tracking_project, tracking_projects
from apps.monolith.catalog.run_read_views import (
    project_run_history,
    run_grid,
    run_status,
    run_summary,
)
from apps.monolith.catalog.run_views import tracking_runs
from apps.monolith.catalog.tracker_views import get_tracker_identity
from apps.monolith.catalog.views import CompanyList, CompanyLocationList, LocationDetail

from . import health, session_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api-auth/", include("rest_framework.urls")),
    path("health/live", health.live),
    path("health/ready", health.ready),
    path("api/v1/auth/csrf", session_views.csrf_token, name="auth-csrf"),
    path("api/v1/auth/login", session_views.sign_in, name="auth-login"),
    path("api/v1/auth/logout", session_views.sign_out, name="auth-logout"),
    path("api/v1/companies", CompanyList.as_view(), name="company-list"),
    path(
        "api/v1/companies/<int:company_id>/tracking-projects",
        tracking_projects,
        name="company-tracking-projects",
    ),
    path(
        "api/v1/companies/<int:company_id>/tracking-projects/<uuid:project_id>",
        tracking_project,
        name="company-tracking-project",
    ),
    path(
        "api/v1/companies/<int:company_id>/tracking-runs",
        tracking_runs,
        name="company-tracking-runs",
    ),
    path(
        "api/v1/companies/<int:company_id>/tracking-projects/<uuid:project_id>/runs",
        project_run_history,
        name="company-project-run-history",
    ),
    path(
        "api/v1/companies/<int:company_id>/tracking-runs/<uuid:run_id>",
        run_status,
        name="company-tracking-run",
    ),
    path(
        "api/v1/companies/<int:company_id>/tracking-runs/<uuid:run_id>/summary",
        run_summary,
        name="company-tracking-run-summary",
    ),
    path(
        "api/v1/companies/<int:company_id>/tracking-runs/<uuid:run_id>/grid",
        run_grid,
        name="company-tracking-run-grid",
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
