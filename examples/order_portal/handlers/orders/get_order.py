from datetime import datetime

from pydantic import BaseModel

from rhcframe import BaseRHC, NotFound


class GetOrderRequest(BaseModel):
    order_id: str


class OrderResponse(BaseModel):
    order_id: str
    product_id: str
    quantity: int
    status: str
    created_at: datetime


class GetOrderHandler(BaseRHC[GetOrderRequest, OrderResponse]):
    request_model = GetOrderRequest
    response_model = OrderResponse

    async def handle(self, ctx, payload):
        order = await ctx.services.get("orders").get(payload.order_id)
        if order is None or order.owner != ctx.require_user().key:
            raise NotFound("No such order")
        return OrderResponse(order_id=order.id, product_id=order.product_id, quantity=order.quantity,
                             status=order.status, created_at=order.created_at)
