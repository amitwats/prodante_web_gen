from pydantic import BaseModel

from rhcframe import BaseRHC


class PingResponse(BaseModel):
    pong: bool = True
    instance: int


class Ping(BaseRHC[BaseModel, PingResponse]):
    response_model = PingResponse

    async def handle(self, ctx, payload):
        return PingResponse(instance=id(self))
