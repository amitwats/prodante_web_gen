from pydantic import BaseModel

from rhcframe import HtmlRHC


class XssQuery(BaseModel):
    value: str = ""


class VarsPage(HtmlRHC):
    template = "vars.html"


class XssPage(HtmlRHC[XssQuery]):
    template = "xss.html"
    request_model = XssQuery

    async def get_context(self, ctx, payload):
        return {"value": payload.value}


class BadLinkPage(HtmlRHC):
    template = "badlink.html"
