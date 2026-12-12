from models.orders import OrderLine
from rhcframe import HtmlRHC


class NewOrderForm(OrderLine):
    pass


class NewOrderPage(HtmlRHC):
    template = "orders/new.html"
    form_model = NewOrderForm

    async def get_context(self, ctx, payload):
        return {"products": await ctx.services.get("catalog").list()}

    async def post(self, ctx, payload, form):
        if await ctx.services.get("catalog").get(form.product_id) is None:
            context = await self.get_context(ctx, payload)
            context |= {"form_errors": [{"field": "product_id", "message": "No such product"}],
                        "form_values": ctx.form_data}
            return ctx.render(self.template, context, status_code=422)
        order = await ctx.services.get("orders").create(ctx.require_user().key, form)
        ctx.flash("Order placed", "success")
        return ctx.redirect("orders.view.page", order_id=order.id)
