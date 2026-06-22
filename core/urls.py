from django.urls import path, include
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register(r"categories", views.CategoryViewSet, basename="category")
router.register(r"menu", views.MenuItemViewSet, basename="menuitem")
router.register(r"inventory", views.InventoryItemViewSet, basename="inventoryitem")
router.register(r"tables", views.TableViewSet, basename="table")
router.register(r"reservations", views.ReservationViewSet, basename="reservation")
router.register(r"orders", views.OrderViewSet, basename="order")
router.register(r"reports", views.ReportViewSet, basename="report")

urlpatterns = [
    path("", include(router.urls)),
]
