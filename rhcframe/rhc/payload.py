"""Body reading, query/body merge and input validation (section 6.6, steps 5 and 7)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable
from urllib.parse import parse_qsl

from pydantic import BaseModel, ValidationError
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.requests import Request

from ..errors import BadRequest, PayloadTooLarge, UnsupportedMediaType, ValidationFailed

JSON_TYPE = "application/json"
URLENCODED_TYPE = "application/x-www-form-urlencoded"
MULTIPART_TYPE = "multipart/form-data"


@dataclass
class Body:
    kind: str = "none"  # none | json | form
    fields: dict[str, Any] = field(default_factory=dict)
    files: dict[str, UploadFile] = field(default_factory=dict)

    @property
    def is_form(self) -> bool:
        return self.kind == "form"


def multi_dict(items: Iterable[tuple[str, Any]]) -> dict[str, Any]:
    """Repeated keys become a list."""
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            existing = result[key]
            if isinstance(existing, list):
                existing.append(value)
            else:
                result[key] = [existing, value]
        else:
            result[key] = value
    return result


def query_dict(request: Request) -> dict[str, Any]:
    return multi_dict(request.query_params.multi_items())


async def _read_limited(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > limit:
                raise PayloadTooLarge()
        except ValueError:
            raise BadRequest("Invalid Content-Length header") from None
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise PayloadTooLarge()
        chunks.append(chunk)
    return b"".join(chunks)


async def read_body(request: Request, max_body_bytes: int) -> Body:
    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()

    if media_type == MULTIPART_TYPE:
        # Size is limited by NGINX (client_max_body_size).
        try:
            form = await request.form()
        except HTTPException as exc:
            raise BadRequest(str(exc.detail)) from None
        except Exception:
            raise BadRequest("Malformed multipart body") from None
        fields: list[tuple[str, Any]] = []
        files: dict[str, UploadFile] = {}
        for key, value in form.multi_items():
            if isinstance(value, UploadFile):
                files[key] = value
            else:
                fields.append((key, value))
        return Body(kind="form", fields=multi_dict(fields), files=files)

    raw = await _read_limited(request, max_body_bytes)
    if not raw:
        return Body()
    if media_type == JSON_TYPE or (media_type.startswith("application/") and media_type.endswith("+json")):
        try:
            data = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise BadRequest("Malformed JSON body") from None
        if not isinstance(data, dict):
            raise BadRequest("JSON body must be an object")
        return Body(kind="json", fields=data)
    if media_type == URLENCODED_TYPE:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise BadRequest("Form body is not valid UTF-8") from None
        return Body(kind="form", fields=multi_dict(parse_qsl(text, keep_blank_values=True)))
    raise UnsupportedMediaType()


def validate_model(model: type[BaseModel] | None, data: dict[str, Any]) -> BaseModel | None:
    if model is None:
        return None
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise ValidationFailed.from_pydantic(exc) from None
