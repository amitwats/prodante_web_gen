from pydantic import BaseModel

from rhcframe import BaseRHC


class WhoAmI(BaseModel):
    email: str | None
    is_admin: bool


class WhoAmIHandler(BaseRHC[BaseModel, WhoAmI]):
    response_model = WhoAmI

    async def handle(self, ctx, payload):
        ctx.logger.info("whoami called")
        return WhoAmI(email=ctx.user.email if ctx.user else None, is_admin=ctx.is_admin)
