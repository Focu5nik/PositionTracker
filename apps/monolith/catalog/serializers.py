from rest_framework.serializers import CharField, ModelSerializer

from .models import Company, Location


class CompanySerializer(ModelSerializer):
    class Meta:
        model = Company
        fields = ("id", "name")
        read_only_fields = fields


class LocationSerializer(ModelSerializer):
    fake_external_place_id = CharField(read_only=True, allow_null=True)

    class Meta:
        model = Location
        fields = (
            "id",
            "company_id",
            "name",
            "latitude",
            "longitude",
            "fake_external_place_id",
            "version",
            "is_active",
        )
        read_only_fields = fields
