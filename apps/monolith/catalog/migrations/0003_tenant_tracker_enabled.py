from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps


def enable_existing_tenants(
    apps: StateApps, schema_editor: BaseDatabaseSchemaEditor
) -> None:
    tenant = apps.get_model("catalog", "Tenant")
    tenant.objects.using(schema_editor.connection.alias).update(tracker_enabled=True)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0002_location_listings")]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="tracker_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(enable_existing_tenants, migrations.RunPython.noop),
    ]
