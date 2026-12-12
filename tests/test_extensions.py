"""Extension points (section 10.5): app middleware, custom stores, Session subclass, services."""

from conftest import write

MIDDLEWARE = '''
from starlette.datastructures import MutableHeaders


class SessionPeek:
    """Pure ASGI app middleware: runs inside the session layer, so it can read the session."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        session = scope["state"]["session"]

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Session-Seen"] = type(session).__name__
            await send(message)

        await self.app(scope, receive, send_wrapper)
'''

STORE = '''
from rhcframe.session.stores.memory import MemorySessionStore
from rhcframe.auth.access.memory import MemoryAccessStore

CREATED = []


class CountingSessionStore(MemorySessionStore):
    def __init__(self, settings):
        super().__init__(settings)
        self.label = settings["label"]

    async def create(self, key, payload, user_key, expires_at):
        CREATED.append(self.label)
        await super().create(key, payload, user_key, expires_at)


class CustomAccessStore(MemoryAccessStore):
    pass
'''


def test_app_middleware_sees_the_session(app_dir, make_app):
    write(app_dir / "peek.py", MIDDLEWARE)
    client = make_app({"middleware": ["peek:SessionPeek"]})
    assert client.get("/rhc/public.ping").headers["x-session-seen"] == "AppSession"


def test_custom_store_classes_from_config(app_dir):
    from rhcframe.testing import TestApp

    write(app_dir / "custom_stores.py", STORE)
    config = app_dir / "app.yaml"
    config.write_text(config.read_text().replace(
        "  store: { type: sqlite }",
        "  store: { class: custom_stores:CountingSessionStore, settings: { label: counted } }"))
    with TestApp(config, stores="config") as client:
        assert type(client.runtime.session_store).__name__ == "CountingSessionStore"
        client.login_as("user@example.com")
        import custom_stores

        assert "counted" in custom_stores.CREATED


def test_store_config_needs_exactly_one_of_type_or_class(app_dir):
    import pytest

    from rhcframe.config import load_config
    from rhcframe.errors import ConfigError

    with pytest.raises(ConfigError) as info:
        load_config(app_dir / "app.yaml", {"session": {"store": {"type": "memory", "class": "a:B"}}},
                    env={"APP_BASE_URL": "https://x.example.com"})
    assert any("exactly one" in e for e in info.value.errors)
