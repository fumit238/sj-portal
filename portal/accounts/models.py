from uuid import uuid4

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.validators import RegexValidator
from django.db import models


LOGIN_ID_PATTERN = r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,49}\Z"


class UserManager(BaseUserManager):
    def get_by_natural_key(self, email):
        return self.get(email=email.strip().lower())

    async def aget_by_natural_key(self, email):
        return await self.aget(email=email.strip().lower())

    def create_user(self, email=None, password=None, **fields):
        email = (email or "").strip().lower() or None
        login_id = (fields.pop("login_id", None) or "").strip().lower() or None
        if not (email or login_id):
            raise ValueError("Email or login ID is required.")
        user = self.model(email=email, login_id=login_id, **fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **fields):
        fields.setdefault("is_staff", True)
        fields.setdefault("is_superuser", True)
        fields.setdefault("must_change_password", False)
        if not fields["is_staff"] or not fields["is_superuser"]:
            raise ValueError("A superuser must have is_staff and is_superuser.")
        return self.create_user(email, password, **fields)


class User(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    email = models.EmailField(unique=True, null=True, blank=True)
    login_id = models.CharField(
        max_length=50, unique=True, null=True, blank=True,
        validators=[RegexValidator(LOGIN_ID_PATTERN)],
    )
    display_name = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True, db_column="status")
    is_staff = models.BooleanField(default=False)
    must_change_password = models.BooleanField(default=True)
    session_version = models.PositiveIntegerField(default=0)
    last_login = models.DateTimeField(blank=True, null=True, db_column="last_login_at")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["display_name"]

    class Meta:
        db_table = "users"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(email__isnull=False) | models.Q(login_id__isnull=False),
                name="users_has_login_identifier",
            ),
        ]

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower() or None
        self.login_id = (self.login_id or "").strip().lower() or None
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.email or self.login_id or self.display_name


class RoleGrant(models.Model):
    class Role(models.TextChoices):
        SJ = "sj", "SJメンバー"
        STAFF = "staff", "職員"

    pk = models.CompositePrimaryKey("user_id", "role")
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="role_grants")
    role = models.CharField(max_length=20, choices=Role)
    granted_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    granted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "role_grants"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(role__in=["sj", "staff"]),
                name="role_grants_known_role",
            ),
        ]
