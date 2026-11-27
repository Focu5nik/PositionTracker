import django.db.models.deletion
from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps


def copy_listings(apps: StateApps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    locations = apps.get_model("catalog", "Location").objects.using(
        schema_editor.connection.alias
    )
    listings = apps.get_model("catalog", "LocationListing").objects.using(
        schema_editor.connection.alias
    )
    batch = []
    for location_id, place_id in locations.values_list(
        "pk", "fake_external_place_id"
    ).iterator():
        if not place_id.strip():
            raise RuntimeError("v0.7 requires nonblank legacy fake_maps listing IDs.")
        batch.append(
            listings.model(
                location_id=location_id,
                catalog_code="fake_maps",
                external_place_id=place_id,
            )
        )
        if len(batch) == 500:
            listings.bulk_create(batch)
            batch.clear()
    listings.bulk_create(batch)


def restore_legacy_listings(
    apps: StateApps, schema_editor: BaseDatabaseSchemaEditor
) -> None:
    alias = schema_editor.connection.alias
    locations = apps.get_model("catalog", "Location").objects.using(alias)
    listings = apps.get_model("catalog", "LocationListing").objects.using(alias)
    if (
        listings.exclude(catalog_code="fake_maps").exists()
        or locations.exclude(pk__in=listings.values("location_id")).exists()
    ):
        raise RuntimeError(
            "Downgrade requires one fake_maps listing per location and no other catalog listings."
        )
    duplicates = (
        listings.values("location__company_id", "external_place_id")
        .annotate(total=models.Count("pk"))
        .filter(total__gt=1)
    )
    if duplicates.exists():
        raise RuntimeError(
            "Downgrade requires unique fake_maps listing IDs in each company."
        )
    place = listings.filter(location_id=models.OuterRef("pk")).values(
        "external_place_id"
    )
    locations.update(fake_external_place_id=models.Subquery(place))


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_initial")]
    operations = [
        migrations.CreateModel(
            name="LocationListing",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "catalog_code",
                    models.CharField(
                        choices=[
                            ("fake_maps", "fake_maps"),
                            ("fake_directory", "fake_directory"),
                            ("fake_catalog_3", "fake_catalog_3"),
                        ],
                        max_length=32,
                    ),
                ),
                ("external_place_id", models.CharField(max_length=255)),
                (
                    "location",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="listings",
                        to="catalog.location",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("location", "catalog_code"),
                        name="catalog_listing_location_catalog_unique",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            catalog_code__in=[
                                "fake_maps",
                                "fake_directory",
                                "fake_catalog_3",
                            ]
                        ),
                        name="catalog_listing_code_valid",
                    ),
                    models.CheckConstraint(
                        condition=~models.Q(external_place_id=""),
                        name="catalog_listing_place_nonempty",
                    ),
                ]
            },
        ),
        migrations.RemoveConstraint(
            model_name="location", name="catalog_location_company_place_unique"
        ),
        migrations.AlterField(
            model_name="location",
            name="fake_external_place_id",
            field=models.CharField(max_length=255, null=True),
        ),
        migrations.RunPython(copy_listings, restore_legacy_listings),
        migrations.RemoveField(model_name="location", name="fake_external_place_id"),
    ]
