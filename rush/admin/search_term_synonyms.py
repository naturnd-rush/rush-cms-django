from django.contrib import admin

from rush.admin.utils import SuperuserOnlyAdminMixin
from rush.models import SearchTermSynonyms


@admin.register(SearchTermSynonyms)
class SearchTermSynonymsAdmin(SuperuserOnlyAdminMixin, admin.ModelAdmin):
    list_display = ["__str__", "last_updated_at"]
    search_fields = ["terms"]
    readonly_fields = ["last_updated_at", "created_at"]
    fields = ["terms", "last_updated_at", "created_at"]
