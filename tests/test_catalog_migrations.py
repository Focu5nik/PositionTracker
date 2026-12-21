import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

pytestmark = pytest.mark.migration

OLD = [("catalog", "0001_initial")]
NEW = [("catalog", "0002_location_listings")]
TRACKER_ENABLED = [("catalog", "0003_tenant_tracker_enabled")]
PROVIDERS = [("catalog", "0004_map_provider_codes")]
ADDRESS = [("catalog", "0005_location_address")]


def migrate(target):
    executor = MigrationExecutor(connection)
    executor.migrate(target)
    return executor.loader.project_state(target).apps


@pytest.mark.django_db(transaction=True)
def test_location_address_round_trip():
    try:
        old = migrate(PROVIDERS)
        tenant = old.get_model("catalog", "Tenant").objects.create(name="Tenant")
        company = old.get_model("catalog", "Company").objects.create(
            name="Company", tenant=tenant
        )
        branch = old.get_model("catalog", "Location").objects.create(
            company=company, name="Shop", latitude=0, longitude=0
        )
        new = migrate(ADDRESS)
        locations = new.get_model("catalog", "Location").objects
        assert locations.get(pk=branch.pk).address == ""
        locations.filter(pk=branch.pk).update(address="Address")
        old = migrate(PROVIDERS)
        assert (
            old.get_model("catalog", "Location").objects.get(pk=branch.pk).name
            == "Shop"
        )
    finally:
        migrate(ADDRESS)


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
        migrate(ADDRESS)


@pytest.mark.django_db(transaction=True)
def test_tracker_entitlement_migration_round_trip():
    try:
        old = migrate(NEW)
        tenants = old.get_model("catalog", "Tenant").objects
        existing = tenants.create(name="Existing")
        company = old.get_model("catalog", "Company").objects.create(
            name="Company", tenant=existing
        )

        upgraded = migrate(TRACKER_ENABLED)
        tenants = upgraded.get_model("catalog", "Tenant").objects
        assert tenants.get(pk=existing.pk).tracker_enabled is True
        created = tenants.create(name="New")
        assert created.tracker_enabled is False

        downgraded = migrate(NEW)
        tenant = downgraded.get_model("catalog", "Tenant")
        with connection.cursor() as cursor:
            columns = connection.introspection.get_table_description(
                cursor, tenant._meta.db_table
            )
        assert "tracker_enabled" not in {column.name for column in columns}
        assert set(tenant.objects.values_list("pk", flat=True)) == {
            existing.pk,
            created.pk,
        }
        assert (
            downgraded.get_model("catalog", "Company")
            .objects.get(pk=company.pk)
            .tenant_id
            == existing.pk
        )
    finally:
        migrate(ADDRESS)


@pytest.mark.django_db(transaction=True)
def test_listing_provider_codes_round_trip():
    try:
        old = migrate(TRACKER_ENABLED)
        tenant = old.get_model("catalog", "Tenant").objects.create(name="Tenant")
        company = old.get_model("catalog", "Company").objects.create(
            name="Company", tenant=tenant
        )
        branch = old.get_model("catalog", "Location").objects.create(
            company=company, name="Branch", latitude=0, longitude=0
        )
        listings = old.get_model("catalog", "LocationListing").objects
        codes = ("fake_maps", "fake_directory", "fake_catalog_3")
        for code in codes:
            listings.create(
                location=branch, catalog_code=code, external_place_id=f"id-{code}"
            )

        def cards():
            return list(
                listings.order_by("pk").values_list(
                    "pk", "external_place_id", "catalog_code"
                )
            )

        original = cards()
        migrate(PROVIDERS)
        assert cards() == [
            (pk, place_id, code)
            for (pk, place_id, _), code in zip(
                original, ("fake_maps", "yandex_maps", "2gis_maps"), strict=True
            )
        ]
        migrate(TRACKER_ENABLED)
        assert cards() == original
    finally:
        migrate(ADDRESS)
