from rhcframe import Session


class AppSession(Session):
    cart_id: str | None = None
