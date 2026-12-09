from django.contrib.auth import get_user_model

from .models import RoleGrant


def can_manage_accounts(user):
    if not user.is_authenticated or not user.is_active or user.must_change_password:
        return False
    return user.role_grants.filter(role=RoleGrant.Role.STAFF).exists()


def managed_members():
    """SJアカウント（職員の役割も持つアカウントは含めない）。停止中も含む。"""
    return (
        get_user_model().objects.filter(
            role_grants__role=RoleGrant.Role.SJ, is_staff=False, is_superuser=False
        )
        .exclude(role_grants__role=RoleGrant.Role.STAFF)
        .order_by("display_name", "email")
    )


def managed_staff():
    """職員アカウント。停止中も含む。"""
    return (
        get_user_model().objects.filter(role_grants__role=RoleGrant.Role.STAFF)
        .order_by("-is_active", "display_name", "email")
    )
