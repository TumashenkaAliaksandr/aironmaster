from django.contrib import admin
from telegram_bot.models import (
    Tender,
    TenderRegion,
    TenderSearchQuery,
    TenderSource,
)


@admin.register(TenderSearchQuery)
class TenderSearchQueryAdmin(admin.ModelAdmin):
    list_display = ("title", "is_active", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("title", "keywords")
    ordering = ("title",)


@admin.register(TenderRegion)
class TenderRegionAdmin(admin.ModelAdmin):
    list_display = ("name", "country", "is_active")
    list_filter = ("country", "is_active")
    search_fields = ("name",)
    ordering = ("country", "name")


@admin.register(TenderSource)
class TenderSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "base_url", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "code")


@admin.register(Tender)
class TenderAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "source",
        "buyer",
        "region",
        "price",
        "currency",
        "deadline",
        "status",
        "notification_sent_at",
    )
    list_filter = (
        "status",
        "source",
        "region__country",
        "region",
    )
    search_fields = (
        "title",
        "buyer",
        "description",
        "external_id",
    )
    filter_horizontal = ("search_queries",)
    readonly_fields = (
        "discovered_at",
        "updated_at",
        "notification_sent_at",
    )
    date_hierarchy = "discovered_at"
