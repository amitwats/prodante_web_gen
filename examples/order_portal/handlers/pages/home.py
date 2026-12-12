from rhcframe import HtmlRHC


class HomePage(HtmlRHC):
    template = "home.html"

    async def get_context(self, ctx, payload):
        orders = await ctx.services.get("orders").list_for(ctx.require_user().key)
        return {"recent_orders": orders[:5]}
