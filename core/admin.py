from django.contrib import admin

from .models import (
    Category, MenuItem, MenuItemIngredient, InventoryItem,
    Table, Reservation, Order, OrderItem,
)


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name",)
    search_fields = ("name",)


class RecipeLineInline(admin.TabularInline):
    model = MenuItemIngredient
    extra = 1


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "price", "is_available", "in_stock", "prep_time_minutes")
    list_filter = ("category", "is_available")
    search_fields = ("name", "description")
    inlines = [RecipeLineInline]

    @admin.display(boolean=True, description="In stock")
    def in_stock(self, obj):
        return obj.in_stock


@admin.register(InventoryItem)
class InventoryItemAdmin(admin.ModelAdmin):
    list_display = ("name", "quantity_in_stock", "unit", "reorder_threshold", "is_low_stock", "cost_per_unit")
    list_filter = ("unit",)
    search_fields = ("name",)

    @admin.display(boolean=True, description="Low stock")
    def is_low_stock(self, obj):
        return obj.is_low_stock


@admin.register(Table)
class TableAdmin(admin.ModelAdmin):
    list_display = ("table_number", "capacity", "status", "location")
    list_filter = ("status",)


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = ("customer_name", "table", "party_size", "reservation_time", "duration_minutes", "status")
    list_filter = ("status", "reservation_time")
    search_fields = ("customer_name", "customer_phone")


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ("unit_price",)


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "order_type", "status", "table", "customer_name", "total_amount", "created_at")
    list_filter = ("status", "order_type", "created_at")
    search_fields = ("customer_name",)
    inlines = [OrderItemInline]
    readonly_fields = ("total_amount",)
