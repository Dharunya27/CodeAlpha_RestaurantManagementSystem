from decimal import Decimal

from django.db import transaction
from rest_framework import serializers

from .models import (
    Category, MenuItem, MenuItemIngredient, InventoryItem,
    Table, Reservation, Order, OrderItem,
)


# ---------------------------------------------------------------------------
# Menu
# ---------------------------------------------------------------------------

class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name"]


class RecipeLineSerializer(serializers.ModelSerializer):
    ingredient_name = serializers.CharField(source="ingredient.name", read_only=True)

    class Meta:
        model = MenuItemIngredient
        fields = ["id", "ingredient", "ingredient_name", "quantity_required"]


class MenuItemSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    in_stock = serializers.BooleanField(read_only=True)
    recipe_lines = RecipeLineSerializer(many=True, read_only=True)

    class Meta:
        model = MenuItem
        fields = [
            "id", "name", "description", "price", "category", "category_name",
            "is_available", "prep_time_minutes", "in_stock", "recipe_lines",
            "created_at", "updated_at",
        ]


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

class InventoryItemSerializer(serializers.ModelSerializer):
    is_low_stock = serializers.BooleanField(read_only=True)

    class Meta:
        model = InventoryItem
        fields = [
            "id", "name", "unit", "quantity_in_stock", "reorder_threshold",
            "cost_per_unit", "is_low_stock", "updated_at",
        ]


class StockAdjustmentSerializer(serializers.Serializer):
    """Used by the /inventory/{id}/adjust-stock/ endpoint."""
    delta = serializers.DecimalField(
        max_digits=10, decimal_places=2,
        help_text="Positive to restock, negative to manually deduct (e.g. wastage).")
    reason = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs):
        item: InventoryItem = self.context["inventory_item"]
        new_qty = item.quantity_in_stock + attrs["delta"]
        if new_qty < 0:
            raise serializers.ValidationError(
                f"Adjustment would result in negative stock ({new_qty}{item.unit}).")
        return attrs


# ---------------------------------------------------------------------------
# Tables & Reservations
# ---------------------------------------------------------------------------

class TableSerializer(serializers.ModelSerializer):
    class Meta:
        model = Table
        fields = ["id", "table_number", "capacity", "status", "location"]


class ReservationSerializer(serializers.ModelSerializer):
    table_number = serializers.IntegerField(source="table.table_number", read_only=True)

    class Meta:
        model = Reservation
        fields = [
            "id", "table", "table_number", "customer_name", "customer_phone",
            "party_size", "reservation_time", "duration_minutes", "status",
            "notes", "created_at",
        ]
        read_only_fields = ["status"]

    def validate(self, attrs):
        table = attrs.get("table") or getattr(self.instance, "table", None)
        party_size = attrs.get("party_size") or getattr(self.instance, "party_size", None)
        reservation_time = attrs.get("reservation_time") or getattr(self.instance, "reservation_time", None)
        duration = attrs.get("duration_minutes") or getattr(self.instance, "duration_minutes", 90)

        if table and party_size and party_size > table.capacity:
            raise serializers.ValidationError(
                f"Table {table.table_number} only seats {table.capacity}, party size is {party_size}.")

        if table and reservation_time:
            from datetime import timedelta
            new_start = reservation_time
            new_end = reservation_time + timedelta(minutes=duration)

            conflicts = Reservation.objects.filter(
                table=table, status=Reservation.Status.CONFIRMED,
            ).exclude(pk=getattr(self.instance, "pk", None))

            for existing in conflicts:
                if new_start < existing.end_time and existing.reservation_time < new_end:
                    raise serializers.ValidationError(
                        f"Table {table.table_number} is already reserved for "
                        f"{existing.customer_name} from {existing.reservation_time:%H:%M} "
                        f"to {existing.end_time:%H:%M} on that day."
                    )
        return attrs


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

class OrderItemReadSerializer(serializers.ModelSerializer):
    menu_item_name = serializers.CharField(source="menu_item.name", read_only=True)
    subtotal = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = OrderItem
        fields = ["id", "menu_item", "menu_item_name", "quantity", "unit_price", "subtotal"]


class OrderItemWriteSerializer(serializers.Serializer):
    menu_item = serializers.PrimaryKeyRelatedField(queryset=MenuItem.objects.all())
    quantity = serializers.IntegerField(min_value=1)


class OrderReadSerializer(serializers.ModelSerializer):
    items = OrderItemReadSerializer(many=True, read_only=True)
    table_number = serializers.IntegerField(source="table.table_number", read_only=True, default=None)

    class Meta:
        model = Order
        fields = [
            "id", "table", "table_number", "order_type", "status", "customer_name",
            "total_amount", "items", "created_at", "updated_at",
        ]


class OrderCreateSerializer(serializers.ModelSerializer):
    """
    Handles placing a new order:
      1. Validates the table is available (for dine-in).
      2. Validates every menu item is available.
      3. Validates there is enough inventory for every recipe ingredient.
      4. Atomically creates the order + order lines, deducts inventory,
         and marks the table occupied.
    """
    items = OrderItemWriteSerializer(many=True, write_only=True)

    class Meta:
        model = Order
        fields = ["id", "table", "order_type", "customer_name", "items"]

    def validate(self, attrs):
        order_type = attrs.get("order_type", Order.OrderType.DINE_IN)
        table = attrs.get("table")
        items = attrs.get("items")

        if not items:
            raise serializers.ValidationError({"items": "An order needs at least one item."})

        if order_type == Order.OrderType.DINE_IN:
            if not table:
                raise serializers.ValidationError({"table": "Dine-in orders require a table."})
            if table.status != Table.Status.AVAILABLE:
                raise serializers.ValidationError(
                    {"table": f"Table {table.table_number} is currently {table.status.lower()}, not available."})

        # Check menu item availability
        unavailable = [line["menu_item"].name for line in items if not line["menu_item"].is_available]
        if unavailable:
            raise serializers.ValidationError(
                {"items": f"These items are currently unavailable: {', '.join(unavailable)}."})

        # Aggregate ingredient requirements across all order lines and check stock
        required: dict[int, Decimal] = {}
        for line in items:
            menu_item: MenuItem = line["menu_item"]
            qty = line["quantity"]
            for recipe_line in menu_item.recipe_lines.select_related("ingredient"):
                needed = recipe_line.quantity_required * qty
                required[recipe_line.ingredient_id] = required.get(recipe_line.ingredient_id, Decimal("0")) + needed

        if required:
            ingredients = InventoryItem.objects.in_bulk(required.keys())
            shortages = []
            for ingredient_id, needed_qty in required.items():
                ingredient = ingredients[ingredient_id]
                if ingredient.quantity_in_stock < needed_qty:
                    shortages.append(
                        f"{ingredient.name} (need {needed_qty}{ingredient.unit}, "
                        f"have {ingredient.quantity_in_stock}{ingredient.unit})")
            if shortages:
                raise serializers.ValidationError(
                    {"items": f"Not enough stock to prepare this order: {'; '.join(shortages)}."})

        return attrs

    @transaction.atomic
    def create(self, validated_data):
        items_data = validated_data.pop("items")
        order = Order.objects.create(**validated_data)

        total = Decimal("0.00")
        ingredient_deductions: dict[int, Decimal] = {}

        for line in items_data:
            menu_item: MenuItem = line["menu_item"]
            qty = line["quantity"]
            OrderItem.objects.create(
                order=order, menu_item=menu_item, quantity=qty, unit_price=menu_item.price,
            )
            total += menu_item.price * qty

            for recipe_line in menu_item.recipe_lines.all():
                needed = recipe_line.quantity_required * qty
                ingredient_deductions[recipe_line.ingredient_id] = (
                    ingredient_deductions.get(recipe_line.ingredient_id, Decimal("0")) + needed
                )

        # Auto-update inventory: deduct everything this order consumed, in one
        # locked pass per ingredient so concurrent orders can't oversell stock.
        for ingredient_id, qty in ingredient_deductions.items():
            ingredient = InventoryItem.objects.select_for_update().get(pk=ingredient_id)
            ingredient.quantity_in_stock -= qty
            ingredient.save(update_fields=["quantity_in_stock"])

        order.total_amount = total
        order.save(update_fields=["total_amount"])

        # Mark the table occupied for dine-in orders
        if order.order_type == Order.OrderType.DINE_IN and order.table:
            order.table.status = Table.Status.OCCUPIED
            order.table.save(update_fields=["status"])

        return order
