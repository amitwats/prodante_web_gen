from pydantic import BaseModel

from rhcframe import BaseRHC


class SessionWrite(BaseModel):
    key: str | None = None
    value: str | None = None
    cart_id: str | None = None


class SessionState(BaseModel):
    data: dict
    cart_id: str | None


class SessionWriter(BaseRHC[SessionWrite, SessionState]):
    request_model = SessionWrite
    response_model = SessionState

    async def handle(self, ctx, payload):
        if payload.key:
            ctx.session.data[payload.key] = payload.value
        if payload.cart_id:
            ctx.session.cart_id = payload.cart_id
        return SessionState(data=ctx.session.data, cart_id=ctx.session.cart_id)
