from pydantic import BaseModel

from models.shared import VERSION
from rhcframe import BaseRHC


class VersionResult(BaseModel):
    code: str
    models: str


class Version(BaseRHC[BaseModel, VersionResult]):
    response_model = VersionResult

    async def handle(self, ctx, payload):
        return VersionResult(code="code-v1", models=VERSION)
