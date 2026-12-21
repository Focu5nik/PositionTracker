from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db import router
from django.forms import BaseInlineFormSet
from django.http import HttpRequest

from .models import Company, Location, LocationListing, Membership, Tenant


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("id", "name")
    search_fields = ("name",)


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "tenant")
    search_fields = ("name", "tenant__name")


class LocationListingFormSet(BaseInlineFormSet):
    def clean(self) -> None:
        super().clean()
        location = self.instance
        if not location.company_id:
            return
        using = router.db_for_write(Location, instance=location)
        Company.objects.using(using).select_for_update().get(pk=location.company_id)
        for form in self.forms:
            if self._should_delete_form(form) or not form.cleaned_data or form.errors:
                continue
            if not (form.instance.catalog_code and form.instance.external_place_id):
                continue
            try:
                form.instance.validate_company_place(location.company_id, using)
            except ValidationError as error:
                form.add_error(None, error.messages[0])


class LocationListingInline(admin.TabularInline):
    model = LocationListing
    formset = LocationListingFormSet
    extra = 1


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "address", "company", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "address", "company__name", "listings__external_place_id")
    inlines = (LocationListingInline,)

    def get_readonly_fields(
        self, request: HttpRequest, obj: Location | None = None
    ) -> tuple[str, ...]:
        return ("company",) if obj is not None else ()


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "tenant", "role")
    list_filter = ("role",)
    search_fields = ("user__username", "tenant__name")
