from pydantic import BaseModel

from rhcframe import BaseRHC


class EchoRequest(BaseModel):
    text: str
    n: int = 1
    tags: list[str] = []


class EchoResponse(BaseModel):
    text: str
    n: int
    tags: list[str]
    method: str
    user: str | None
    form_data: dict


class Echo(BaseRHC[EchoRequest, EchoResponse]):
    request_model = EchoRequest
    response_model = EchoResponse

    async def handle(self, ctx, payload):
        return EchoResponse(text=payload.text, n=payload.n, tags=payload.tags, method=ctx.request.method,
                            user=ctx.user.email if ctx.user else None, form_data=ctx.form_data)
