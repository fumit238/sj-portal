from uuid import uuid4

from django.conf import settings
from django.db import models


class ShiftPeriod(models.Model):
    code = models.PositiveSmallIntegerField(unique=True)
    label = models.CharField(max_length=12)
    sort_order = models.PositiveSmallIntegerField()
    default_start = models.TimeField(null=True, blank=True)
    default_end = models.TimeField(null=True, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        db_table = "shift_periods"
        ordering = ["sort_order", "code"]


class ShiftSlot(models.Model):
    shift_date = models.DateField()
    period = models.ForeignKey(ShiftPeriod, on_delete=models.PROTECT)

    class Meta:
        db_table = "shift_slots"
        constraints = [
            models.UniqueConstraint(fields=["shift_date", "period"], name="shift_slots_unique_day"),
        ]


class ShiftPreference(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    slot = models.ForeignKey(ShiftSlot, on_delete=models.PROTECT, related_name="preferences")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    canceled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "shift_preferences"
        constraints = [
            models.UniqueConstraint(fields=["slot", "user"], name="shift_preferences_unique_user"),
        ]


class ShiftMonthResponse(models.Model):
    pk = models.CompositePrimaryKey("user_id", "month_start")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    month_start = models.DateField()
    declared_no_preference_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "shift_month_responses"
