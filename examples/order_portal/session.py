from rhcframe import Session


class AppSession(Session):
    """Typed application session fields, saved and restored with the session."""

    cart_id: str | None = None
    preferred_locale: str = "en-AU"
