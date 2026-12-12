from pydantic import BaseModel

from models.orders import OrderLine
from rhcframe import BaseRHC, ValidationFailed


class CreateOrderRequest(OrderLine):
    pass


class CreateOrderResponse(BaseModel):
    order_id: str
    status: str


class CreateOrderHandler(BaseRHC[CreateOrderRequest, CreateOrderResponse]):
    request_model = CreateOrderRequest
    response_model = CreateOrderResponse

    async def before(self, ctx, payload):
        if await ctx.services.get("catalog").get(payload.product_id) is None:
            raise ValidationFailed("Unknown product", details=[
                {"field": "product_id", "issue": "unknown", "message": "No such product"}])

    async def handle(self, ctx, payload):
        user = ctx.require_user()
        order = await ctx.services.get("orders").create(user.key, payload)
        ctx.session.data["last_order_id"] = order.id
        ctx.logger.info("order created", extra={"fields": {"order_id": order.id}})
        return CreateOrderResponse(order_id=order.id, status="created")
