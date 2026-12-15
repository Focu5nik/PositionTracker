from django.urls import path

from .views import CompanyList, CompanyLocationList, LocationDetail

urlpatterns = [
    path("companies", CompanyList.as_view(), name="company-list"),
    path(
        "companies/<int:company_id>/locations",
        CompanyLocationList.as_view(),
        name="company-locations",
    ),
    path("locations/<int:pk>", LocationDetail.as_view(), name="location-detail"),
]
