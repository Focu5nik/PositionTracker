import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

OLD = [("catalog", "0001_initial")]
NEW = [("catalog", "0002_location_listings")]


def migrate(target):
    executor = MigrationExecutor(connection)
    executor.migrate(target)
    return executor.loader.project_state(target).apps


@pytest.mark.django_db(transaction=True)
def test_card_migration_round_trip_and_guard():
    try:
        old = migrate(OLD)
        tenant = old.get_model("catalog", "Tenant").objects.create(name="Tenant")
        company = old.get_model("catalog", "Company").objects.create(
            name="Company", tenant=tenant
        )
        branch = old.get_model("catalog", "Location").objects.create(
            company=company,
            name="Branch",
            latitude=0,
            longitude=0,
            fake_external_place_id="legacy-card",
            version=4,
        )
        new = migrate(NEW)
        listings = new.get_model("catalog", "LocationListing").objects
        assert listings.values_list(
            "location_id", "catalog_code", "external_place_id"
        ).get() == (
            branch.pk,
            "fake_maps",
            "legacy-card",
        )
        extra = listings.create(
            location_id=branch.pk,
            catalog_code="fake_catalog_3",
            external_place_id="extra",
        )
        with pytest.raises(RuntimeError, match="Downgrade requires"):
            migrate(OLD)
        extra.delete()
        listings.all().delete()
        with pytest.raises(RuntimeError, match="Downgrade requires"):
            migrate(OLD)
        listings.create(
            location_id=branch.pk,
            catalog_code="fake_maps",
            external_place_id="updated-card",
        )
        old = migrate(OLD)
        restored = old.get_model("catalog", "Location").objects.get(pk=branch.pk)
        assert (restored.fake_external_place_id, restored.version) == (
            "updated-card",
            4,
        )
        new = migrate(NEW)
        assert (
            new.get_model("catalog", "LocationListing").objects.get().external_place_id
            == "updated-card"
        )
    finally:
        migrate(NEW)
