from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0003_tenant_tracker_enabled"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="locationlisting",
            name="catalog_listing_code_valid",
        ),
        migrations.RunSQL(
            sql=[
                "UPDATE catalog_locationlisting SET catalog_code='yandex_maps' WHERE catalog_code='fake_directory'",
                "UPDATE catalog_locationlisting SET catalog_code='2gis_maps' WHERE catalog_code='fake_catalog_3'",
            ],
            reverse_sql=[
                "UPDATE catalog_locationlisting SET catalog_code='fake_directory' WHERE catalog_code='yandex_maps'",
                "UPDATE catalog_locationlisting SET catalog_code='fake_catalog_3' WHERE catalog_code='2gis_maps'",
            ],
        ),
        migrations.AlterField(
            model_name="locationlisting",
            name="catalog_code",
            field=models.CharField(
                choices=[
                    ("fake_maps", "fake_maps"),
                    ("yandex_maps", "yandex_maps"),
                    ("2gis_maps", "2gis_maps"),
                ],
                max_length=32,
            ),
        ),
        migrations.AddConstraint(
            model_name="locationlisting",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("catalog_code__in", ["fake_maps", "yandex_maps", "2gis_maps"])
                ),
                name="catalog_listing_code_valid",
            ),
        ),
    ]
