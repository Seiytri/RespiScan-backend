from rest_framework.permissions import BasePermission


class IsAccountAdmin(BasePermission):
    """Require an application administrator."""
    def has_permission(self, request, view):
        return bool(
            request.user and
            request.user.is_authenticated and
            request.user.is_admin
        )
