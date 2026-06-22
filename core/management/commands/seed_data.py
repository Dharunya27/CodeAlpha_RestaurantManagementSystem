from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import timedelta

from core.models import (
    Category, MenuItem, InventoryItem, MenuItemIngredient, Table, Reservation,
)


class Command(BaseCommand):
    help = "Populate the database with sample menu, inventory, table and reservation data."

    def handle(self, *args, **options):
        self.stdout.write("Seeding data...")

        # --- Categories -----------------------------------------------------
        starters, _ = Category.objects.get_or_create(name="Starters")
        mains, _ = Category.objects.get_or_create(name="Main Course")
        beverages, _ = Category.objects.get_or_create(name="Beverages")

        # --- Inventory --------------------------------------------------------
        ingredients = {
            "Chicken Breast": InventoryItem.objects.get_or_create(
                name="Chicken Breast", defaults=dict(unit="g", quantity_in_stock=5000,
                                                       reorder_threshold=1000, cost_per_unit=Decimal("0.40")))[0],
            "Paneer": InventoryItem.objects.get_or_create(
                name="Paneer", defaults=dict(unit="g", quantity_in_stock=3000,
                                              reorder_threshold=500, cost_per_unit=Decimal("0.50")))[0],
            "Tomato": InventoryItem.objects.get_or_create(
                name="Tomato", defaults=dict(unit="g", quantity_in_stock=4000,
                                              reorder_threshold=800, cost_per_unit=Decimal("0.10")))[0],
            "Rice": InventoryItem.objects.get_or_create(
                name="Rice", defaults=dict(unit="g", quantity_in_stock=6000,
                                            reorder_threshold=1000, cost_per_unit=Decimal("0.05")))[0],
            "Mozzarella": InventoryItem.objects.get_or_create(
                name="Mozzarella", defaults=dict(unit="g", quantity_in_stock=200,
                                                  reorder_threshold=500, cost_per_unit=Decimal("0.60")))[0],
            "Cola Syrup": InventoryItem.objects.get_or_create(
                name="Cola Syrup", defaults=dict(unit="ml", quantity_in_stock=5000,
                                                  reorder_threshold=1000, cost_per_unit=Decimal("0.02")))[0],
            "Lemon": InventoryItem.objects.get_or_create(
                name="Lemon", defaults=dict(unit="pc", quantity_in_stock=50,
                                             reorder_threshold=10, cost_per_unit=Decimal("0.20")))[0],
        }
        self.stdout.write(self.style.SUCCESS(f"  Inventory: {len(ingredients)} items "
                                              f"(Mozzarella seeded low to demo stock alerts)"))

        # --- Menu items + recipes ---------------------------------------------
        def make_item(name, category, price, prep_time, recipe):
            item, _ = MenuItem.objects.get_or_create(
                name=name, defaults=dict(category=category, price=Decimal(price), prep_time_minutes=prep_time))
            for ingredient_name, qty in recipe.items():
                MenuItemIngredient.objects.get_or_create(
                    menu_item=item, ingredient=ingredients[ingredient_name],
                    defaults=dict(quantity_required=Decimal(qty)))
            return item

        make_item("Paneer Tikka", starters, "8.99", 15, {"Paneer": 150, "Tomato": 50})
        make_item("Chicken Wings", starters, "9.49", 18, {"Chicken Breast": 200})
        make_item("Butter Chicken", mains, "13.99", 25, {"Chicken Breast": 250, "Tomato": 150})
        make_item("Paneer Butter Masala", mains, "12.49", 22, {"Paneer": 200, "Tomato": 150})
        make_item("Margherita Pizza", mains, "11.99", 20, {"Mozzarella": 180, "Tomato": 100})
        make_item("Veg Fried Rice", mains, "9.99", 15, {"Rice": 300, "Tomato": 50})
        make_item("Lemonade", beverages, "3.49", 5, {"Lemon": 2})
        make_item("Cola", beverages, "2.99", 2, {"Cola Syrup": 50})
        self.stdout.write(self.style.SUCCESS("  Menu: 8 items across 3 categories"))

        # --- Tables -------------------------------------------------------------
        table_defs = [
            (1, 2, "Window"), (2, 2, "Window"), (3, 4, "Main Hall"),
            (4, 4, "Main Hall"), (5, 6, "Main Hall"), (6, 8, "Patio"),
        ]
        for number, capacity, location in table_defs:
            Table.objects.get_or_create(table_number=number,
                                         defaults=dict(capacity=capacity, location=location))
        self.stdout.write(self.style.SUCCESS(f"  Tables: {len(table_defs)} created"))

        # --- A sample reservation tonight --------------------------------------
        table3 = Table.objects.get(table_number=3)
        tonight_730pm = timezone.localtime(timezone.now()).replace(hour=19, minute=30, second=0, microsecond=0)
        Reservation.objects.get_or_create(
            table=table3, customer_name="Asha Rao", customer_phone="+91-9000000000",
            reservation_time=tonight_730pm,
            defaults=dict(party_size=4, duration_minutes=90),
        )
        self.stdout.write(self.style.SUCCESS("  Sample reservation: Asha Rao, Table 3, 7:30 PM"))

        self.stdout.write(self.style.SUCCESS("Done. Try GET /api/menu/ or log into /admin/."))
