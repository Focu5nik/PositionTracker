from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, router, transaction

from apps.tracker_contract.catalog import CatalogCode


class Tenant(models.Model):
    name = models.CharField(max_length=255)
    tracker_enabled = models.BooleanField(default=False)

    def __str__(self) -> str:
        return str(self.name)


class Company(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)

    def __str__(self) -> str:
        return str(self.name)


class Location(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=512, blank=True, default="")
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
    )
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    def __str__(self) -> str:
        return str(self.name)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(latitude__gte=-90, latitude__lte=90),
                name="catalog_location_latitude_range",
            ),
            models.CheckConstraint(
                condition=models.Q(longitude__gte=-180, longitude__lte=180),
                name="catalog_location_longitude_range",
            ),
            models.CheckConstraint(
                condition=models.Q(version__gte=1),
                name="catalog_location_version_positive",
            ),
        ]


class LocationListing(models.Model):
    location = models.ForeignKey(
        Location, on_delete=models.CASCADE, related_name="listings"
    )
    catalog_code = models.CharField(
        max_length=32, choices=[(code.value, code.value) for code in CatalogCode]
    )
    external_place_id = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["location", "catalog_code"],
                name="catalog_listing_location_catalog_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    catalog_code__in=[code.value for code in CatalogCode]
                ),
                name="catalog_listing_code_valid",
            ),
            models.CheckConstraint(
                condition=~models.Q(external_place_id=""),
                name="catalog_listing_place_nonempty",
            ),
        ]

    def validate_company_place(self, company_id: int, using: str) -> None:
        if (
            LocationListing.objects.using(using)
            .filter(
                location__company_id=company_id,
                catalog_code=self.catalog_code,
                external_place_id=self.external_place_id,
            )
            .exclude(pk=self.pk)
            .exists()
        ):
            raise ValidationError(
                {
                    "external_place_id": "This listing is already assigned to a branch of this company."
                }
            )

    def clean(self) -> None:
        if (
            not self.external_place_id
            or not self.external_place_id.strip()
            or "\x00" in self.external_place_id
        ):
            raise ValidationError(
                {
                    "external_place_id": "Enter a nonblank listing ID without NUL characters."
                }
            )

    def save(self, *args: object, using: str | None = None, **kwargs: object) -> None:
        database = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=database):
            company_id = (
                Location.objects.using(database)
                .values_list("company_id", flat=True)
                .get(pk=self.location_id)
            )
            Company.objects.using(database).select_for_update().get(pk=company_id)
            self.full_clean()
            self.validate_company_place(company_id, database)
            super().save(*args, using=database, **kwargs)


class Membership(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        VIEWER = "viewer", "Viewer"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    role = models.CharField(max_length=6, choices=Role.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "tenant"], name="catalog_membership_user_tenant_unique"
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=["owner", "viewer"]),
                name="catalog_membership_role_valid",
            ),
        ]
