from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .management_access import managed_members
from .models import RoleGrant


def team_role(user):
    if not user.is_authenticated or not user.is_active or user.must_change_password:
        return None
    roles = set(user.role_grants.values_list("role", flat=True))
    if RoleGrant.Role.STAFF in roles:
        return RoleGrant.Role.STAFF
    if RoleGrant.Role.SJ in roles:
        return RoleGrant.Role.SJ
    return None


def member_required(view):
    @login_required
    @wraps(view)
    def guarded(request, *args, **kwargs):
        role = team_role(request.user)
        if role is None:
            raise PermissionDenied
        return view(request, *args, role=role, **kwargs)
    return guarded


def staff_required(view):
    @member_required
    @wraps(view)
    def guarded(request, *args, role, **kwargs):
        if role != RoleGrant.Role.STAFF:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return guarded


def active_recipients():
    return managed_members().filter(is_active=True)
