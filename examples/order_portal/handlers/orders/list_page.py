from rhcframe import HtmlRHC


class OrderListPage(HtmlRHC):
    template = "orders/list.html"

    async def get_context(self, ctx, payload):
        catalog = ctx.services.get("catalog")
        names = {p.id: p.name for p in await catalog.list()}
        orders = await ctx.services.get("orders").list_for(ctx.require_user().key)
        return {"orders": orders, "names": names}
