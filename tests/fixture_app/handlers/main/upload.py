from pydantic import BaseModel

from rhcframe import BaseRHC


class UploadResult(BaseModel):
    fields: dict
    files: dict


class Upload(BaseRHC[BaseModel, UploadResult]):
    response_model = UploadResult

    async def handle(self, ctx, payload):
        files = {}
        for name, upload in ctx.files.items():
            files[name] = {"filename": upload.filename, "size": len(await upload.read())}
        return UploadResult(fields=ctx.form_data, files=files)
