"""Shared Pydantic models (hot-reloaded because app.reload_also lists `models`)."""

from pydantic import BaseModel, Field


class OrderLine(BaseModel):
    product_id: str = Field(min_length=1, max_length=40)
    quantity: int = Field(gt=0, le=100)
