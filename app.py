"""Local NiceGUI entry point. Start with: python app.py."""
from nicegui import app, ui
from starlette.formparsers import MultiPartException
from starlette.responses import PlainTextResponse
from invoice_app.resource_limits import MAX_FILE_BYTES
from invoice_app.ui.workbench import Workbench


# Quasar's max-file-size is a browser hint. Bound the HTTP stream too,
# allowing a small multipart envelope; the review service enforces the file cap.
MAX_UPLOAD_BYTES = MAX_FILE_BYTES + 65_536


class UploadLimit:
    def __init__(self, app):
        self.application = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/_nicegui/client/") or "/upload/" not in path:
            await self.application(scope, receive, send)
            return
        try:
            declared = int(dict(scope.get("headers", [])).get(b"content-length", b"0"))
        except ValueError:
            declared = -1
        if declared < 0 or declared > MAX_UPLOAD_BYTES:
            await PlainTextResponse("Choose an invoice up to 25 MB.", status_code=413)(scope, receive, send)
            return
        received = 0

        async def bounded_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_UPLOAD_BYTES:
                # Starlette closes partial multipart files on this exception.
                raise MultiPartException("Choose an invoice up to 25 MB.")
            return message

        await self.application(scope, bounded_receive, send)


app.add_middleware(UploadLimit)


@ui.page("/")
async def index():
    await Workbench().open()


if __name__ == "__main__":
    ui.run(host="127.0.0.1", port=8080, reload=False, show=False,
           title="Invoice Workbench", on_air=None)
