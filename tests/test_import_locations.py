from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier

import pytest
from django.core.management import CommandError, call_command
from django.db import connection, connections

from apps.monolith.catalog.models import Company, Location, LocationListing, Tenant

pytestmark = pytest.mark.django_db

ROW = "Светофор;Минск, 1;https://2gis.by/minsk/firm/70000001042021762/;https://yandex.ru/maps/org/123;53.866152;27.521146  \n"
SECOND = "Светофор;Минск, 2;https://2gis.by/minsk/firm/70000001042021763/;https://yandex.ru/maps/org/124;53.866153;27.521147\n"
OTHER = "Альфа;Минск, 3;https://2gis.by/minsk/firm/70000001042021764/;https://yandex.ru/maps/org/125;53.866154;27.521148\n"


@pytest.fixture
def source(tmp_path, django_user_model):
    django_user_model.objects.create_user(username="owner")
    path = tmp_path / "input.csv"
    path.write_text(ROW, encoding="utf-8-sig")
    return path


def run(path, **options):
    call_command(
        "import_locations",
        "--file",
        str(path),
        "--owner",
        "owner",
        **options,
    )


@pytest.mark.fast
def test_extra_file_appends_to_default_owner(tmp_path, monkeypatch, django_user_model):
    owner = django_user_model.objects.create_user(username="demo-owner")
    monkeypatch.chdir(tmp_path)
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "data.csv").write_text(ROW, encoding="utf-8")
    call_command("import_locations")
    original = Company.objects.get()

    extra = fixtures / "shops.csv"
    extra.write_text(ROW + SECOND + OTHER, encoding="utf-8")
    call_command("import_locations", "--file", "fixtures/shops.csv", dry_run=True)
    assert Location.objects.count() == 1
    for _ in range(2):
        call_command("import_locations", "--file", "fixtures/shops.csv")

    assert Company.objects.filter(tenant__membership__user=owner).count() == 2
    assert Location.objects.filter(company=original).count() == 2
    assert Location.objects.count() == 3
    assert LocationListing.objects.count() == 6


@pytest.mark.fast
@pytest.mark.parametrize(
    "conflict",
    [
        ROW.replace("/123;", "/999;"),
        ROW.replace("762/", "765/"),
        ROW.replace("/123;", "/124;"),
    ],
)
def test_partial_or_mixed_cards_cannot_merge_branches(source, conflict):
    source.write_text(ROW + SECOND, encoding="utf-8")
    run(source)
    source.write_text(conflict, encoding="utf-8")
    with pytest.raises(CommandError, match="Row 1: conflicting"):
        run(source)
    assert Location.objects.count() == 2
    assert LocationListing.objects.count() == 4


@pytest.mark.fast
def test_preview_and_repeat(source, client, django_user_model):
    run(source, dry_run=True)
    assert not Tenant.objects.exists()
    run(source)
    run(source)
    branch = Location.objects.get()
    assert branch.name == branch.company.name == "Светофор"
    assert branch.company.tenant.tracker_enabled
    assert set(branch.listings.values_list("external_place_id", flat=True)) == {
        "123",
        "70000001042021762",
    }
    client.force_login(django_user_model.objects.get(username="owner"))
    response = client.get(f"/api/v1/companies/{branch.company_id}/locations")
    assert response.json()[0]["address"] == "Минск, 1"
    assert response.json()[0]["catalogs"] == ["2gis_maps", "yandex_maps"]


@pytest.mark.fast
@pytest.mark.parametrize(
    "data",
    [
        "",
        ROW.split(";", 1)[1],
        ROW.replace("Светофор", "   "),
        ROW.replace("Светофор", "А" * 256),
        ROW + ROW,
        ROW.replace("53.866152", "90.000001"),
        ROW.replace("yandex.ru", "example.org"),
    ],
)
def test_bad_row(source, data):
    source.write_text(data, encoding="utf-8")
    with pytest.raises(CommandError):
        run(source)
    assert not Company.objects.exists()


@pytest.mark.fast
def test_company_name_from_csv_at_length_limit(source):
    name = "Я" * 255
    source.write_text(ROW.replace("Светофор", f" {name} "), encoding="utf-8")
    run(source)
    branch = Location.objects.get()
    assert branch.name == branch.company.name == name


@pytest.mark.fast
def test_interleaved_companies_preview_import_and_repeat(source):
    source.write_text(ROW + OTHER + SECOND, encoding="utf-8")
    preview = StringIO()
    run(source, dry_run=True, stdout=preview)
    assert preview.getvalue().count("company_id=new") == 2
    assert not Tenant.objects.exists()
    run(source)
    repeat = StringIO()
    run(source, stdout=repeat)
    assert "new=0 unchanged=2 new_listings=0" in repeat.getvalue()
    assert "new=0 unchanged=1 new_listings=0" in repeat.getvalue()
    assert (
        Tenant.objects.filter(
            membership__user__username="owner", membership__role="owner"
        ).count()
        == 2
    )
    assert list(
        Location.objects.order_by("address").values_list("company__name", "address")
    ) == [
        ("Светофор", "Минск, 1"),
        ("Светофор", "Минск, 2"),
        ("Альфа", "Минск, 3"),
    ]
    assert LocationListing.objects.count() == 6


@pytest.mark.fast
def test_listing_ids_are_scoped_to_company(source):
    source.write_text(ROW + ROW.replace("Светофор", "Альфа"), encoding="utf-8")
    run(source)
    assert LocationListing.objects.filter(external_place_id="123").count() == 2


@pytest.mark.fast
def test_duplicate_in_non_adjacent_rows(source):
    source.write_text(ROW + OTHER + SECOND.replace("/124;", "/123;"), encoding="utf-8")
    with pytest.raises(CommandError, match="Row 3: duplicate listing"):
        run(source)
    assert not Tenant.objects.exists()


@pytest.mark.fast
def test_conflicting_last_row_rolls_back(source):
    run(source)
    source.write_text(
        SECOND + OTHER + ROW.replace("Минск", "Другой"),
        encoding="utf-8",
    )
    output = StringIO()
    with pytest.raises(CommandError, match="Row 3: conflicting"):
        run(source, stdout=output)
    assert not output.getvalue()
    assert Company.objects.count() == Tenant.objects.count() == 1
    assert Location.objects.count() == 1
    assert LocationListing.objects.count() == 2


@pytest.mark.django_postgres
@pytest.mark.race
@pytest.mark.django_db(transaction=True)
def test_concurrent_first_import(source):
    if connection.vendor != "postgresql":
        pytest.skip("requires PostgreSQL")
    barrier = Barrier(2, timeout=10)
    reverse = source.with_name("reverse.csv")
    source.write_text(ROW + OTHER, encoding="utf-8")
    reverse.write_text(OTHER + ROW, encoding="utf-8")

    def import_once(path):
        try:
            barrier.wait()
            run(path)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(import_once, (source, reverse)))
    assert Company.objects.count() == Location.objects.count() == 2
    assert LocationListing.objects.count() == 4
