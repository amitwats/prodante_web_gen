from pydantic import BaseModel

from rhcframe import HtmlRHC, NotFound


class ViewQuery(BaseModel):
    order_id: str


class ViewOrderPage(HtmlRHC[ViewQuery]):
    template = "orders/view.html"
    request_model = ViewQuery

    async def get_context(self, ctx, payload):
        order = await ctx.services.get("orders").get(payload.order_id)
        if order is None or order.owner != ctx.require_user().key:
            raise NotFound("No such order")
        product = await ctx.services.get("catalog").get(order.product_id)
        return {"order": order, "product": product}
