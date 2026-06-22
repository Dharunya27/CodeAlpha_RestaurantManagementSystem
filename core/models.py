from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models


# ---------------------------------------------------------------------------
# Menu
# ---------------------------------------------------------------------------

class Category(models.Model):
    """Menu category, e.g. Starters, Main Course, Beverages."""
    name = models.CharField(max_length=100, unique=True)

    class Meta:
        verbose_name_plural = "Categories"
        ordering = ["name"]

    def __str__(self):
        return self.name


class MenuItem(models.Model):
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True,
                                  related_name="menu_items")
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=8, decimal_places=2,
                                 validators=[MinValueValidator(Decimal("0.00"))])
    is_available = models.BooleanField(default=True,
                                        help_text="Manually toggle off to 86 an item.")
    prep_time_minutes = models.PositiveIntegerField(default=15)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category__name", "name"]

    def __str__(self):
        return self.name

    @property
    def in_stock(self):
        """A menu item is sellable only if every ingredient it needs is in stock."""
        for recipe_line in self.recipe_lines.select_related("ingredient"):
            if recipe_line.ingredient.quantity_in_stock < recipe_line.quantity_required:
                return False
        return True


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

class InventoryItem(models.Model):
    """A raw ingredient / stock-keeping unit, e.g. Tomato, Chicken Breast, Cheese."""

    class Unit(models.TextChoices):
        GRAM = "g", "Grams"
        KILOGRAM = "kg", "Kilograms"
        MILLILITRE = "ml", "Millilitres"
        LITRE = "l", "Litres"
        PIECE = "pc", "Pieces"

    name = models.CharField(max_length=150, unique=True)
    unit = models.CharField(max_length=4, choices=Unit.choices, default=Unit.PIECE)
    quantity_in_stock = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                             validators=[MinValueValidator(Decimal("0.00"))])
    reorder_threshold = models.DecimalField(
        max_digits=10, decimal_places=2, default=0,
        help_text="When stock falls at or below this level, a low-stock alert is raised.")
    cost_per_unit = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.quantity_in_stock}{self.unit})"

    @property
    def is_low_stock(self):
        return self.quantity_in_stock <= self.reorder_threshold


class MenuItemIngredient(models.Model):
    """Recipe line: how much of an ingredient one unit of a menu item consumes."""
    menu_item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="recipe_lines")
    ingredient = models.ForeignKey(InventoryItem, on_delete=models.CASCADE, related_name="used_in")
    quantity_required = models.DecimalField(max_digits=10, decimal_places=2,
                                             validators=[MinValueValidator(Decimal("0.01"))])

    class Meta:
        unique_together = ("menu_item", "ingredient")

    def __str__(self):
        return f"{self.menu_item.name} needs {self.quantity_required}{self.ingredient.unit} {self.ingredient.name}"


# ---------------------------------------------------------------------------
# Tables & Reservations
# ---------------------------------------------------------------------------

class Table(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        OCCUPIED = "OCCUPIED", "Occupied"
        RESERVED = "RESERVED", "Reserved"
        CLEANING = "CLEANING", "Being Cleaned"

    table_number = models.PositiveIntegerField(unique=True)
    capacity = models.PositiveIntegerField(default=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.AVAILABLE)
    location = models.CharField(max_length=100, blank=True,
                                 help_text="e.g. Patio, Window, Main Hall")

    class Meta:
        ordering = ["table_number"]

    def __str__(self):
        return f"Table {self.table_number} (seats {self.capacity})"


class Reservation(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "CONFIRMED", "Confirmed"
        CANCELLED = "CANCELLED", "Cancelled"
        COMPLETED = "COMPLETED", "Completed"
        NO_SHOW = "NO_SHOW", "No Show"

    table = models.ForeignKey(Table, on_delete=models.CASCADE, related_name="reservations")
    customer_name = models.CharField(max_length=150)
    customer_phone = models.CharField(max_length=20)
    party_size = models.PositiveIntegerField(default=1)
    reservation_time = models.DateTimeField()
    duration_minutes = models.PositiveIntegerField(default=90)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.CONFIRMED)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["reservation_time"]

    def __str__(self):
        return f"{self.customer_name} @ Table {self.table.table_number} ({self.reservation_time:%Y-%m-%d %H:%M})"

    @property
    def end_time(self):
        from datetime import timedelta
        return self.reservation_time + timedelta(minutes=self.duration_minutes)


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

class Order(models.Model):
    class OrderType(models.TextChoices):
        DINE_IN = "DINE_IN", "Dine In"
        TAKEAWAY = "TAKEAWAY", "Takeaway"
        DELIVERY = "DELIVERY", "Delivery"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PREPARING = "PREPARING", "Preparing"
        READY = "READY", "Ready"
        SERVED = "SERVED", "Served"
        PAID = "PAID", "Paid"
        CANCELLED = "CANCELLED", "Cancelled"

    table = models.ForeignKey(Table, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="orders")
    order_type = models.CharField(max_length=10, choices=OrderType.choices, default=OrderType.DINE_IN)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    customer_name = models.CharField(max_length=150, blank=True)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Order #{self.pk} ({self.status})"

    def recalculate_total(self, save=True):
        total = sum((line.subtotal for line in self.items.all()), Decimal("0.00"))
        self.total_amount = total
        if save:
            self.save(update_fields=["total_amount"])
        return total


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    menu_item = models.ForeignKey(MenuItem, on_delete=models.PROTECT, related_name="order_lines")
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=8, decimal_places=2,
                                      help_text="Snapshot of the menu price at order time.")

    def __str__(self):
        return f"{self.quantity} x {self.menu_item.name}"

    @property
    def subtotal(self):
        return self.unit_price * self.quantity
