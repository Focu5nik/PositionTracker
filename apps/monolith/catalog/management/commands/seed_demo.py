import os
import warnings
from decimal import Decimal
from getpass import GetPassWarning, getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.exceptions import MultipleObjectsReturned, ObjectDoesNotExist
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.tracker_contract.catalog import CatalogCode

from ...models import Company, Location, LocationListing, Membership, Tenant

DEMO_NAME = "Coffee Demo"
OWNER_USERNAME = "demo-owner"
VIEWER_USERNAME = "demo-viewer"
BRANCHES = (
    (101, "55.755800", "37.617600"),
    (102, "55.764500", "37.605600"),
    (103, "55.731700", "37.605500"),
)


def read_password(variable: str, username: str) -> str:
    password = os.environ.get(variable)
    if password is None:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            try:
                password = getpass(f"Password for {username}: ")
            except EOFError, GetPassWarning:
                raise CommandError(
                    f"Set {variable} or run with an interactive terminal."
                ) from None
    if not password:
        raise CommandError(f"Password for {username} cannot be empty.")
    return password


def seed_branches(company: Company) -> None:
    with transaction.atomic():
        Company.objects.select_for_update().get(pk=company.pk)
        for branch, latitude, longitude in BRANCHES:
            name = f"Coffee Demo {branch}"
            location, _ = Location.objects.get_or_create(
                company=company,
                name=name,
                defaults={
                    "latitude": Decimal(latitude),
                    "longitude": Decimal(longitude),
                },
            )
            for catalog in CatalogCode:
                external_id = (
                    f"fake_place_{branch}"
                    if catalog == CatalogCode.FAKE_MAPS
                    else f"{catalog}_{branch}"
                )
                LocationListing.objects.get_or_create(
                    location=location,
                    catalog_code=catalog,
                    defaults={"external_place_id": external_id},
                )


class Command(BaseCommand):
    help = "Create the Coffee Demo tenant, two users and three branches with fake listings."
    requires_migrations_checks = True

    def handle(self, *args: object, **options: object) -> None:
        users = get_user_model().objects
        if users.filter(username=OWNER_USERNAME).exists():
            self.report_existing()
            return

        owner_password = read_password("DEMO_OWNER_PASSWORD", OWNER_USERNAME)
        viewer_password = read_password("DEMO_VIEWER_PASSWORD", VIEWER_USERNAME)
        with transaction.atomic():
            owner, created = users.get_or_create(
                username=OWNER_USERNAME,
                defaults={"password": lambda: make_password(owner_password)},
            )
            if not created:
                self.report_existing()
                return

            viewer, created = users.get_or_create(
                username=VIEWER_USERNAME,
                defaults={"password": lambda: make_password(viewer_password)},
            )
            if not created:
                raise CommandError(f"Username {VIEWER_USERNAME} is already in use.")

            tenant = Tenant.objects.create(name=DEMO_NAME, tracker_enabled=True)
            company = Company.objects.create(tenant=tenant, name=DEMO_NAME)
            Membership.objects.create(
                user=owner, tenant=tenant, role=Membership.Role.OWNER
            )
            Membership.objects.create(
                user=viewer, tenant=tenant, role=Membership.Role.VIEWER
            )
            seed_branches(company)

        self.stdout.write(
            f"Created Coffee Demo (company ID {company.pk}): {OWNER_USERNAME}, {VIEWER_USERNAME}."
        )

    def report_existing(self) -> None:
        try:
            owner = Membership.objects.select_related("tenant").get(
                user__username=OWNER_USERNAME,
                tenant__name=DEMO_NAME,
                role=Membership.Role.OWNER,
            )
            Membership.objects.get(
                user__username=VIEWER_USERNAME,
                tenant=owner.tenant,
                role=Membership.Role.VIEWER,
            )
            company = Company.objects.get(tenant=owner.tenant, name=DEMO_NAME)
        except ObjectDoesNotExist, MultipleObjectsReturned:
            raise CommandError(
                "Existing demo usernames conflict with the Coffee Demo data."
            ) from None

        seed_branches(company)
        self.stdout.write(f"Coffee Demo already exists (company ID {company.pk}).")
