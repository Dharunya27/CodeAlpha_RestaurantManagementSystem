from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum, Count, F
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import (
    Category, MenuItem, InventoryItem, Table, Reservation, Order, OrderItem,
)
from .serializers import (
    CategorySerializer, MenuItemSerializer, InventoryItemSerializer,
    StockAdjustmentSerializer, TableSerializer, ReservationSerializer,
    OrderReadSerializer, OrderCreateSerializer,
)


# ---------------------------------------------------------------------------
# Menu
# ---------------------------------------------------------------------------

class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer


class MenuItemViewSet(viewsets.ModelViewSet):
    """
    GET /api/menu/                 -> full menu
    GET /api/menu/?category=2      -> filter by category id
    GET /api/menu/?is_available=true
    """
    queryset = MenuItem.objects.select_related("category").prefetch_related("recipe_lines__ingredient")
    serializer_class = MenuItemSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ["category", "is_available"]
    search_fields = ["name", "description"]


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

class InventoryItemViewSet(viewsets.ModelViewSet):
    queryset = InventoryItem.objects.all()
    serializer_class = InventoryItemSerializer

    @action(detail=False, methods=["get"], url_path="low-stock")
    def low_stock(self, request):
        """GET /api/inventory/low-stock/ -> items at or below their reorder threshold."""
        items = [i for i in self.get_queryset() if i.is_low_stock]
        serializer = self.get_serializer(items, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=["post"], url_path="adjust-stock")
    def adjust_stock(self, request, pk=None):
        """
        POST /api/inventory/{id}/adjust-stock/  {"delta": 5, "reason": "restock"}
        Positive delta restocks, negative manually deducts (e.g. wastage/spoilage).
        """
        item = self.get_object()
        serializer = StockAdjustmentSerializer(data=request.data, context={"inventory_item": item})
        serializer.is_valid(raise_exception=True)
        item.quantity_in_stock += serializer.validated_data["delta"]
        item.save(update_fields=["quantity_in_stock"])
        return Response(InventoryItemSerializer(item).data)


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

class TableViewSet(viewsets.ModelViewSet):
    queryset = Table.objects.all()
    serializer_class = TableSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["status"]

    @action(detail=False, methods=["get"], url_path="availability")
    def availability(self, request):
        """
        GET /api/tables/availability/?party_size=4
        GET /api/tables/availability/?party_size=4&datetime=2026-06-21T19:00:00&duration=90

        Without datetime: returns tables that are physically free right now (status=AVAILABLE).
        With datetime: returns tables with no overlapping CONFIRMED reservation in that window,
        which is the check used before confirming a new reservation.
        """
        party_size = request.query_params.get("party_size")
        dt_param = request.query_params.get("datetime")
        duration = int(request.query_params.get("duration", 90))

        qs = self.get_queryset()
        if party_size:
            qs = qs.filter(capacity__gte=int(party_size))

        if not dt_param:
            qs = qs.filter(status=Table.Status.AVAILABLE)
            return Response(TableSerializer(qs, many=True).data)

        requested_start = parse_datetime(dt_param)
        if requested_start is None:
            return Response({"detail": "datetime must be ISO-8601, e.g. 2026-06-21T19:00:00"},
                             status=status.HTTP_400_BAD_REQUEST)
        if timezone.is_naive(requested_start):
            requested_start = timezone.make_aware(requested_start)
        requested_end = requested_start + timedelta(minutes=duration)

        available_table_ids = []
        for table in qs:
            has_overlap = False
            for r in table.reservations.filter(status=Reservation.Status.CONFIRMED):
                if requested_start < r.end_time and r.reservation_time < requested_end:
                    has_overlap = True
                    break
            if not has_overlap:
                available_table_ids.append(table.id)

        qs = qs.filter(id__in=available_table_ids)
        return Response(TableSerializer(qs, many=True).data)


# ---------------------------------------------------------------------------
# Reservations
# ---------------------------------------------------------------------------

class ReservationViewSet(viewsets.ModelViewSet):
    queryset = Reservation.objects.select_related("table")
    serializer_class = ReservationSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["status", "table"]

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        """POST /api/reservations/{id}/cancel/"""
        reservation = self.get_object()
        reservation.status = Reservation.Status.CANCELLED
        reservation.save(update_fields=["status"])
        return Response(ReservationSerializer(reservation).data)

    @action(detail=True, methods=["post"], url_path="complete")
    def complete(self, request, pk=None):
        """POST /api/reservations/{id}/complete/ -- mark the guest as seated & visit finished."""
        reservation = self.get_object()
        reservation.status = Reservation.Status.COMPLETED
        reservation.save(update_fields=["status"])
        return Response(ReservationSerializer(reservation).data)


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

VALID_TRANSITIONS = {
    Order.Status.PENDING: {Order.Status.PREPARING, Order.Status.CANCELLED},
    Order.Status.PREPARING: {Order.Status.READY, Order.Status.CANCELLED},
    Order.Status.READY: {Order.Status.SERVED, Order.Status.CANCELLED},
    Order.Status.SERVED: {Order.Status.PAID},
    Order.Status.PAID: set(),
    Order.Status.CANCELLED: set(),
}


class OrderViewSet(viewsets.ModelViewSet):
    queryset = Order.objects.select_related("table").prefetch_related("items__menu_item")
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["status", "order_type", "table"]

    def get_serializer_class(self):
        if self.action == "create":
            return OrderCreateSerializer
        return OrderReadSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order = serializer.save()
        return Response(OrderReadSerializer(order).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["patch"], url_path="status")
    def update_status(self, request, pk=None):
        """
        PATCH /api/orders/{id}/status/  {"status": "PREPARING"}

        Enforces a sane state machine and, when an order is cancelled or paid,
        frees up its dine-in table. Cancelling also restocks the ingredients
        that were reserved for it.
        """
        order = self.get_object()
        new_status = request.data.get("status")
        if new_status not in Order.Status.values:
            return Response({"detail": f"Unknown status '{new_status}'."}, status=status.HTTP_400_BAD_REQUEST)

        allowed = VALID_TRANSITIONS.get(order.status, set())
        if new_status not in allowed and new_status != order.status:
            allowed_values = sorted(str(s) for s in allowed)
            return Response(
                {"detail": f"Cannot move order from {order.status} to {new_status}. "
                            f"Allowed next steps: {allowed_values or 'none'}."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if new_status == Order.Status.CANCELLED and order.status != Order.Status.CANCELLED:
            # restock ingredients consumed by this order
            for line in order.items.select_related("menu_item").all():
                for recipe_line in line.menu_item.recipe_lines.all():
                    ingredient = recipe_line.ingredient
                    ingredient.quantity_in_stock += recipe_line.quantity_required * line.quantity
                    ingredient.save(update_fields=["quantity_in_stock"])

        order.status = new_status
        order.save(update_fields=["status"])

        if new_status in (Order.Status.PAID, Order.Status.CANCELLED) and order.table:
            order.table.status = Table.Status.AVAILABLE
            order.table.save(update_fields=["status"])

        return Response(OrderReadSerializer(order).data)


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

class ReportViewSet(viewsets.ViewSet):
    """Read-only reporting endpoints. No model behind this viewset directly."""

    @action(detail=False, methods=["get"], url_path="daily-sales")
    def daily_sales(self, request):
        """
        GET /api/reports/daily-sales/?date=2026-06-21
        Defaults to today. Counts only PAID orders as realised sales.
        """
        date_param = request.query_params.get("date")
        target_date = parse_date(date_param) if date_param else timezone.localdate()
        if target_date is None:
            return Response({"detail": "date must be YYYY-MM-DD"}, status=status.HTTP_400_BAD_REQUEST)

        orders = Order.objects.filter(status=Order.Status.PAID, created_at__date=target_date)
        totals = orders.aggregate(revenue=Sum("total_amount"), order_count=Count("id"))

        top_items = (
            OrderItem.objects.filter(order__in=orders)
            .values("menu_item__name")
            .annotate(qty_sold=Sum("quantity"), revenue=Sum(F("unit_price") * F("quantity")))
            .order_by("-qty_sold")[:10]
        )

        return Response({
            "date": str(target_date),
            "total_revenue": totals["revenue"] or Decimal("0.00"),
            "paid_order_count": totals["order_count"] or 0,
            "top_items": list(top_items),
        })

    @action(detail=False, methods=["get"], url_path="stock-alerts")
    def stock_alerts(self, request):
        """GET /api/reports/stock-alerts/ -- ingredients at or below reorder threshold."""
        items = [i for i in InventoryItem.objects.all() if i.is_low_stock]
        return Response(InventoryItemSerializer(items, many=True).data)
