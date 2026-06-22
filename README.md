# Restaurant Management System

A Django + Django REST Framework backend for running a restaurant's day-to-day
operations: menu, tables, reservations, orders, and inventory — with inventory
that auto-deducts as orders are placed, table-availability checks for
reservations, an order status workflow, and a couple of reporting endpoints.

## Stack

- **Django 6** + **Django REST Framework** — models, API, admin panel
- **SQLite** — zero-config database, good fit for a project this size
- **django-filter** — query-param filtering (`?status=PAID`, `?category=2`, etc.)

## 1. Setup

```bash
# from the restaurant_management/ folder (the one with manage.py)
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate

pip install -r requirements.txt

python manage.py migrate          # create the SQLite database
python manage.py seed_data        # optional: load sample menu/tables/inventory
python manage.py createsuperuser  # for the admin panel at /admin/

python manage.py runserver
```

The API is served at `http://127.0.0.1:8000/api/`, and the admin panel at
`http://127.0.0.1:8000/admin/`. DRF's browsable API works directly in a
browser too — just open any `/api/...` URL.

`seed_data` populates: 3 categories, 8 menu items with linked recipes, 7
inventory ingredients (Mozzarella deliberately seeded below its reorder
threshold so you can see a low-stock alert immediately), 6 tables, and one
sample reservation for tonight at 7:30 PM.

## 2. Data model

```
Category ──< MenuItem >──< MenuItemIngredient >── InventoryItem
                 │
                 └──< OrderItem >── Order ──> Table ──< Reservation
```

| Model | Purpose |
|---|---|
| `Category` | Menu grouping (Starters, Mains, Beverages...) |
| `MenuItem` | A sellable dish: name, price, prep time, `is_available` toggle |
| `InventoryItem` | A raw ingredient/stock unit, with `quantity_in_stock` and `reorder_threshold` |
| `MenuItemIngredient` | Recipe line — how much of an ingredient one unit of a dish consumes |
| `Table` | Physical table: number, capacity, `status` (AVAILABLE / OCCUPIED / RESERVED / CLEANING) |
| `Reservation` | A booking for a table at a specific time + duration |
| `Order` | A dine-in / takeaway / delivery order, with a status workflow |
| `OrderItem` | A line item on an order (menu item + quantity, with the price snapshotted at order time) |

## 3. Business logic

**Placing an order** (`POST /api/orders/`) is the heart of the system. In one
atomic transaction it:
1. Confirms the table is `AVAILABLE` (dine-in only).
2. Confirms every ordered menu item is currently `is_available`.
3. Sums up the ingredients every line item requires and checks each one
   against current stock — if anything's short, the **whole order** is
   rejected with a message naming exactly what's missing and by how much.
4. Creates the order + order lines, deducts the consumed ingredients from
   inventory, computes `total_amount`, and flips the table to `OCCUPIED`.

**Order status** (`PATCH /api/orders/{id}/status/`) is a small state machine:

```
PENDING → PREPARING → READY → SERVED → PAID
   ↓           ↓          ↓
CANCELLED  CANCELLED  CANCELLED
```

Illegal jumps (e.g. `PENDING → SERVED`) are rejected with a 400 explaining
which transitions are valid from the current state. Cancelling an order
**restocks** every ingredient it had consumed. Both `PAID` and `CANCELLED`
free up the table (`status → AVAILABLE`).

**Table availability** (`GET /api/tables/availability/`) has two modes:
- No `datetime` param → tables that are physically free right now.
- With `datetime` (+ optional `duration`, default 90 min) → tables with no
  overlapping `CONFIRMED` reservation in that window. This is what the
  reservation form should call before letting someone book.

**Reservation conflicts**: creating/editing a reservation checks the party
size against the table's capacity and checks for any overlapping confirmed
reservation on that table — overlapping bookings are rejected with a 400
naming the conflicting reservation.

**Inventory auto-update**: deduction happens automatically inside order
placement (and reversal happens automatically on cancellation) — no manual
step needed. Manual restocking (deliveries, wastage, corrections) goes
through `POST /api/inventory/{id}/adjust-stock/`.

## 4. API reference

All endpoints are under `/api/`. List endpoints are paginated (20/page) and
support the filters noted below; `?search=` works on `/menu/`.

### Menu
| Method | Endpoint | Notes |
|---|---|---|
| GET | `/api/categories/` | |
| GET/POST | `/api/menu/` | filter: `?category=<id>`, `?is_available=true`, `?search=chicken` |
| GET/PUT/PATCH/DELETE | `/api/menu/{id}/` | |

### Inventory
| Method | Endpoint | Notes |
|---|---|---|
| GET/POST | `/api/inventory/` | |
| GET | `/api/inventory/low-stock/` | items at/below `reorder_threshold` |
| POST | `/api/inventory/{id}/adjust-stock/` | body: `{"delta": 5, "reason": "restock"}` (negative = manual deduction) |

### Tables
| Method | Endpoint | Notes |
|---|---|---|
| GET/POST | `/api/tables/` | filter: `?status=AVAILABLE` |
| GET | `/api/tables/availability/` | `?party_size=4&datetime=2026-06-21T19:00:00&duration=90` |

### Reservations
| Method | Endpoint | Notes |
|---|---|---|
| GET/POST | `/api/reservations/` | filter: `?status=`, `?table=` |
| POST | `/api/reservations/{id}/cancel/` | |
| POST | `/api/reservations/{id}/complete/` | |

### Orders
| Method | Endpoint | Notes |
|---|---|---|
| GET | `/api/orders/` | filter: `?status=`, `?order_type=`, `?table=` |
| POST | `/api/orders/` | body below |
| PATCH | `/api/orders/{id}/status/` | body: `{"status": "PREPARING"}` |

Example order request:
```json
{
  "table": 1,
  "order_type": "DINE_IN",
  "customer_name": "Ravi",
  "items": [
    {"menu_item": 3, "quantity": 2},
    {"menu_item": 8, "quantity": 1}
  ]
}
```

### Reports
| Method | Endpoint | Notes |
|---|---|---|
| GET | `/api/reports/daily-sales/` | `?date=2026-06-21` (defaults to today); revenue + top items from **PAID** orders |
| GET | `/api/reports/stock-alerts/` | same data as `/inventory/low-stock/`, kept here too for a single "reports" surface |

### Admin panel
`/admin/` gives full CRUD over every model, inline recipe editing on each
menu item (add/remove ingredients directly on the item's page), inline order
items on each order, and `is_low_stock` / `in_stock` flags shown in the list
views for quick scanning.

## 5. Project layout

```
restaurant_management/
├── manage.py
├── requirements.txt
├── restaurant_management/      # project settings, root urls.py
└── core/                       # the one app — models, serializers, views, admin
    ├── models.py
    ├── serializers.py          # order-placement & reservation-conflict logic lives here
    ├── views.py                # viewsets, status state machine, report endpoints
    ├── admin.py
    ├── urls.py                 # DRF router
    └── management/commands/seed_data.py
```

## 6. Notes / things to harden before production

- `SECRET_KEY` and `DEBUG=True` in `settings.py` are dev defaults — change
  before deploying.
- No authentication is enforced on the API yet (DRF defaults to
  `AllowAny`/session auth via `/api-auth/`). Add `IsAuthenticated` /
  token or JWT auth depending on who's allowed to hit these endpoints
  (front-of-house staff vs. kitchen display vs. public menu, etc.).
- SQLite is fine for development; swap `DATABASES` in `settings.py` for
  Postgres/MySQL for concurrent production traffic.
