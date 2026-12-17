from __future__ import annotations

from django.db.models import QuerySet
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.generics import GenericAPIView, ListAPIView, RetrieveAPIView
from rest_framework.renderers import BrowsableAPIRenderer, JSONRenderer

from .models import Company, Location
from .reads import companies_with_ownership, member_locations_with_listing
from .serializers import CompanySerializer, LocationSerializer


@method_decorator(never_cache, name="dispatch")
class CompanyList(ListAPIView):
    renderer_classes = (JSONRenderer, BrowsableAPIRenderer)
    serializer_class = CompanySerializer

    def get_queryset(self) -> QuerySet[Company]:
        return companies_with_ownership(self.request.user.pk).order_by("pk")


class LocationReadView(GenericAPIView):
    renderer_classes = (JSONRenderer, BrowsableAPIRenderer)
    serializer_class = LocationSerializer

    def get_queryset(self) -> QuerySet[Location]:
        return member_locations_with_listing(self.request.user.pk)


class CompanyLocationList(LocationReadView, ListAPIView):
    def get_queryset(self) -> QuerySet[Location]:
        return (
            super()
            .get_queryset()
            .filter(company_id=self.kwargs["company_id"])
            .order_by("pk")
        )


class LocationDetail(LocationReadView, RetrieveAPIView):
    pass
