from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("catalog", "0004_map_provider_codes")]
    operations = [
        migrations.AddField(
            model_name="location",
            name="address",
            field=models.CharField(blank=True, default="", max_length=512),
        ),
    ]
