from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

from .models import RoleGrant


class PortalAuthenticationBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        user_model = get_user_model()
        identifier = username if username is not None else kwargs.get(user_model.USERNAME_FIELD)
        if identifier is None or password is None:
            return None
        identifier = identifier.strip().lower()
        field = "email" if "@" in identifier else "login_id"
        try:
            user = user_model._default_manager.get(**{field: identifier})
        except user_model.DoesNotExist:
            # Match the cost of hashing for an unknown identifier.
            user_model().set_password(password)
            return None

        if not user.check_password(password) or not self.user_can_authenticate(user):
            return None
        roles = set(user.role_grants.values_list("role", flat=True))
        sj_sign_in = RoleGrant.Role.SJ in roles and RoleGrant.Role.STAFF not in roles
        if (field == "login_id") == sj_sign_in:
            return user
        return None

    async def aauthenticate(self, request, username=None, password=None, **kwargs):
        return await sync_to_async(self.authenticate)(request, username, password, **kwargs)
