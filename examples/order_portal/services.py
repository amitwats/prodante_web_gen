"""Application services. The framework is storage-neutral: the app brings its own data access.

This example keeps orders in memory so it runs with no database; a real app would register a
service that talks to its own database here.
"""

from __future__ import annotations

import asyncio
import itertools
from dataclasses import dataclass, field
from datetime import datetime, timezone

from rhcframe import ServiceContainer
from rhcframe.config import FrameworkConfig


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    price_cents: int


@dataclass
class Order:
    id: str
    owner: str  # the account key, e.g. "google:1043..."
    product_id: str
    quantity: int
    status: str = "created"
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class CatalogService:
    def __init__(self) -> None:
        self._products = [
            Product("p-100", "Espresso beans, 1 kg", 3200),
            Product("p-200", "Milk frother", 5900),
            Product("p-300", "Ceramic cup set", 2400),
        ]

    async def list(self) -> list[Product]:
        return list(self._products)

    async def get(self, product_id: str) -> Product | None:
        return next((p for p in self._products if p.id == product_id), None)


class OrderService:
    def __init__(self) -> None:
        self._orders: dict[str, Order] = {}
        self._ids = itertools.count(1001)
        self._lock = asyncio.Lock()

    async def create(self, owner: str, request) -> Order:
        async with self._lock:
            order = Order(id=str(next(self._ids)), owner=owner, product_id=request.product_id,
                          quantity=request.quantity)
            self._orders[order.id] = order
            return order

    async def get(self, order_id: str) -> Order | None:
        return self._orders.get(order_id)

    async def list_for(self, owner: str) -> list[Order]:
        return sorted((o for o in self._orders.values() if o.owner == owner), key=lambda o: o.created_at,
                      reverse=True)


def register(container: ServiceContainer, config: FrameworkConfig) -> None:
    container.register("catalog", CatalogService())
    container.register("orders", OrderService())
