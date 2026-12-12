"""Access levels per RHC entry (section 8.7)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..errors import ApprovalPending, AuthenticationRequired, PermissionDenied

if TYPE_CHECKING:
    from ..rhc.context import RequestContext
    from ..rhc.registry import RegistryEntry


class AuthGuard:
    """public / optional / authenticated (approved user) / admin.

    Pages are redirected (to sign-in, or to the pending page) by render_error; API RHCs get
    401 ``auth_required`` or 403 ``approval_pending``. Anything unknown is refused.
    """

    def check(self, entry: "RegistryEntry", ctx: "RequestContext") -> None:
        access = entry.access
        if access in ("public", "optional"):
            return
        if ctx.user is None:
            if ctx.session.pending_identity is not None:
                raise ApprovalPending()
            raise AuthenticationRequired()
        if access == "authenticated":
            return
        if access == "admin" and ctx.is_admin:
            return
        raise PermissionDenied()
