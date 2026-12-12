import asyncio

from pydantic import BaseModel

from rhcframe import BaseRHC


class Done(BaseModel):
    done: bool


class Slow(BaseRHC[BaseModel, Done]):
    response_model = Done

    async def handle(self, ctx, payload):
        probe = ctx.services.get("probe")
        try:
            await asyncio.sleep(2)
        except asyncio.CancelledError:
            probe.events.append("slow-cancelled")
            raise
        return Done(done=True)
