from pydantic import BaseModel, Field

from rhcframe import HtmlRHC


class PersonForm(BaseModel):
    name: str = Field(min_length=1)
    age: int = Field(ge=0)


class FormPage(HtmlRHC):
    template = "form.html"
    form_model = PersonForm

    async def post(self, ctx, payload, form):
        ctx.session.data["person"] = form.model_dump()
        ctx.flash(f"Saved {form.name}", "success")
        return ctx.redirect("form.page")
