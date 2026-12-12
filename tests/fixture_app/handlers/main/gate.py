from pydantic import BaseModel

from rhcframe import BaseRHC


class GateResult(BaseModel):
    version: str


class Gate(BaseRHC[BaseModel, GateResult]):
    """Waits until the test opens the gate, then answers with this code's version."""

    response_model = GateResult

    async def handle(self, ctx, payload):
        probe = ctx.services.get("probe")
        probe.events.append("gate-entered")
        await probe.gate("gate").wait()
        ctx.session.data["gate"] = "passed"
        return GateResult(version="v1")
