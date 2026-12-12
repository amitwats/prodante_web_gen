from pydantic import BaseModel

from rhcframe import BaseRHC


class Ok(BaseModel):
    ok: bool = True


class OwnTimeout(BaseRHC[BaseModel, Ok]):
    response_model = Ok

    async def handle(self, ctx, payload):
        raise TimeoutError("the handler's own timeout")


class Boom(BaseRHC[BaseModel, Ok]):
    response_model = Ok

    async def handle(self, ctx, payload):
        raise RuntimeError("secret internal detail")


class AfterFails(BaseRHC[BaseModel, Ok]):
    response_model = Ok

    async def handle(self, ctx, payload):
        return Ok()

    async def after(self, ctx, result):
        raise RuntimeError("after failed")


class BadReturn(BaseRHC[BaseModel, Ok]):
    response_model = Ok

    async def handle(self, ctx, payload):
        return {"ok": True}
