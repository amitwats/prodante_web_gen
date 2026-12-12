from pydantic import BaseModel

from rhcframe import BaseRHC


class Hello(BaseModel):
    greeting: str


class HelloHandler(BaseRHC[BaseModel, Hello]):
    response_model = Hello

    async def handle(self, ctx, payload):
        return Hello(greeting=self.settings["greeting"])
