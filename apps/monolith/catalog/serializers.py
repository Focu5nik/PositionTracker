from rest_framework.serializers import (
    BooleanField,
    CharField,
    ModelSerializer,
    SerializerMethodField,
)

from .models import Company, Location


class CompanySerializer(ModelSerializer):
    is_owner = BooleanField(read_only=True)

    class Meta:
        model = Company
        fields = ("id", "name", "is_owner")
        read_only_fields = fields


class LocationSerializer(ModelSerializer):
    fake_external_place_id = CharField(read_only=True, allow_null=True)
    catalogs = SerializerMethodField()

    def get_catalogs(self, obj: Location) -> list[str]:
        return sorted(card.catalog_code for card in obj.listings.all())

    class Meta:
        model = Location
        fields = (
            "id",
            "company_id",
            "name",
            "address",
            "catalogs",
            "latitude",
            "longitude",
            "fake_external_place_id",
            "version",
            "is_active",
        )
        read_only_fields = fields
