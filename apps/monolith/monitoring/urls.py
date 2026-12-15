from django.urls import path

from .projects.views import ProjectCollectionView, ProjectDetailView
from .runs.views import (
    ProjectRunHistoryView,
    RunCollectionView,
    RunDetailView,
    RunGridView,
    RunSummaryView,
)

urlpatterns = [
    path(
        "<int:company_id>/tracking-projects",
        ProjectCollectionView.as_view(),
        name="company-tracking-projects",
    ),
    path(
        "<int:company_id>/tracking-projects/<uuid:project_id>",
        ProjectDetailView.as_view(),
        name="company-tracking-project",
    ),
    path(
        "<int:company_id>/tracking-runs",
        RunCollectionView.as_view(),
        name="company-tracking-runs",
    ),
    path(
        "<int:company_id>/tracking-projects/<uuid:project_id>/runs",
        ProjectRunHistoryView.as_view(),
        name="company-project-run-history",
    ),
    path(
        "<int:company_id>/tracking-runs/<uuid:run_id>",
        RunDetailView.as_view(),
        name="company-tracking-run",
    ),
    path(
        "<int:company_id>/tracking-runs/<uuid:run_id>/summary",
        RunSummaryView.as_view(),
        name="company-tracking-run-summary",
    ),
    path(
        "<int:company_id>/tracking-runs/<uuid:run_id>/grid",
        RunGridView.as_view(),
        name="company-tracking-run-grid",
    ),
]
