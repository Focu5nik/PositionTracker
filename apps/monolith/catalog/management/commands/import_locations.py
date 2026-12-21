import csv
import re
from argparse import ArgumentParser
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.tracker_contract.catalog import CatalogCode

from ...models import Company, Location, LocationListing, Membership, Tenant

type Cards = dict[CatalogCode, str]
type BranchRow = tuple[int, Location, Cards]


def parse_row(line: int, row: list[str]) -> tuple[Location, Cards]:
    if len(row) != 6:
        raise CommandError(f"Row {line}: expected 6 fields.")
    name, address, gis, yandex, lat, lon = (value.strip() for value in row)
    if not name or len(name) > 255 or "\x00" in name:
        raise CommandError(f"Row {line}: invalid company name.")

    firm = re.fullmatch(r"https://2gis\.by/minsk/firm/([0-9]{1,255})/?", gis)
    org = re.fullmatch(r"https://yandex\.(?:ru|by)/maps/org/([0-9]{1,255})/?", yandex)
    if not address or not firm or not org:
        raise CommandError(f"Row {line}: invalid address or listing link.")
    try:
        branch = Location(
            name=name, address=address, latitude=Decimal(lat), longitude=Decimal(lon)
        )
        branch.full_clean(exclude=["company"])
    except ValueError, InvalidOperation, ValidationError:
        raise CommandError(f"Row {line}: invalid address or coordinates.") from None
    return branch, {CatalogCode.TWO_GIS_MAPS: firm[1], CatalogCode.YANDEX_MAPS: org[1]}


def read_rows(path: Path) -> dict[str, list[BranchRow]]:
    groups: dict[str, list[BranchRow]] = {}
    seen: set[tuple[str, CatalogCode, str]] = set()
    with path.open(encoding="utf-8-sig", newline="") as file:
        for line, row in enumerate(csv.reader(file, delimiter=";", strict=True), 1):
            branch, cards = parse_row(line, row)
            for code, place_id in cards.items():
                key = (branch.name, code, place_id)
                if key in seen:
                    raise CommandError(
                        f"Row {line}: duplicate listing for {branch.name!r}."
                    )
                seen.add(key)
            groups.setdefault(branch.name, []).append((line, branch, cards))
    if not groups:
        raise CommandError("No locations in file.")
    return groups


def get_or_create_company(name: str, owner_id: int, *, dry_run: bool) -> Company | None:
    try:
        company: Company = Company.objects.select_for_update(of=("self",)).get(
            tenant__membership__user_id=owner_id,
            tenant__membership__role=Membership.Role.OWNER,
            name=name,
        )
    except Company.MultipleObjectsReturned:
        raise CommandError(
            f"Ambiguous company name for this owner: {name!r}."
        ) from None
    except Company.DoesNotExist:
        if dry_run:
            return None
        tenant = Tenant.objects.create(name=name, tracker_enabled=True)
        Membership.objects.create(
            tenant=tenant, user_id=owner_id, role=Membership.Role.OWNER
        )
        company = Company.objects.create(tenant=tenant, name=name)
    return company


def new_branches(company: Company, rows: list[BranchRow]) -> list[BranchRow]:
    listings = LocationListing.objects.filter(location__company=company).select_related(
        "location"
    )
    existing = {
        (card.catalog_code, card.external_place_id): card.location for card in listings
    }
    pending = []
    for line, branch, cards in rows:
        gis = existing.get((CatalogCode.TWO_GIS_MAPS, cards[CatalogCode.TWO_GIS_MAPS]))
        yandex = existing.get((CatalogCode.YANDEX_MAPS, cards[CatalogCode.YANDEX_MAPS]))
        if gis is None and yandex is None:
            pending.append((line, branch, cards))
        elif (
            gis is not None
            and gis == yandex
            and gis.name == branch.name
            and gis.address == branch.address
            and gis.latitude == branch.latitude
            and gis.longitude == branch.longitude
        ):
            continue
        else:
            raise CommandError(f"Row {line}: conflicting branch or listing.")
    return pending


def import_branch(company: Company, branch: Location, cards: Cards) -> None:
    branch.company = company
    branch.save()
    for code, place_id in cards.items():
        LocationListing.objects.create(
            location=branch, catalog_code=code, external_place_id=place_id
        )


class Command(BaseCommand):
    help = "Import Minsk companies and their branches for an existing owner."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("--file", type=Path, default=Path("fixtures/data.csv"))
        parser.add_argument("--owner", default="demo-owner")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args: object, **options: Any) -> None:
        try:
            groups = read_rows(options["file"])
        except (OSError, UnicodeError, csv.Error) as exc:
            raise CommandError(f"Cannot read UTF-8 CSV: {options['file']}") from exc

        dry_run = options["dry_run"]
        messages = []
        with transaction.atomic():
            owner = (
                get_user_model()
                .objects.select_for_update()
                .filter(username=options["owner"], is_active=True)
                .first()
            )
            if owner is None:
                raise CommandError("Active owner account required.")

            for name, rows in sorted(groups.items()):
                company = get_or_create_company(name, owner.pk, dry_run=dry_run)
                pending = new_branches(company, rows) if company else rows
                if company and not dry_run:
                    for _, branch, cards in pending:
                        import_branch(company, branch, cards)
                created = len(pending)
                messages.append(
                    f"dry_run={dry_run} company={name!r} company_id={company.pk if company else 'new'} "
                    f"new={created} unchanged={len(rows) - created} new_listings={created * 2}"
                )

        for message in messages:
            self.stdout.write(message)
