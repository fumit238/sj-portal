from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from portal.collaboration.models import AuditEvent

from .models import ShiftMonthResponse, ShiftPreference, ShiftSlot
from .schedule import can_edit_preferences, month_preferences, month_value, preference_key
from .schedule import saved_selection


class StaleShiftSelection(Exception):
    pass


@transaction.atomic
def save_month(user, month, selected, token, valid_slots):
    actor = get_user_model().objects.select_for_update().get(pk=user.pk)
    if not can_edit_preferences(actor):
        raise PermissionDenied

    current = saved_selection(actor, month)
    if current == selected:
        return
    if current.token != token:
        raise StaleShiftSelection

    now = timezone.now()
    existing = {
        preference_key(item.slot.shift_date, item.slot.period.code): item
        for item in month_preferences(month).filter(user=actor).select_related("slot__period")
    }

    # Preferences for disabled periods are kept if the grid cannot edit them.
    for key in (current.picks - selected.picks) & valid_slots.keys():
        item = existing[key]
        item.canceled_at = now
        item.save(update_fields=["canceled_at", "updated_at"])

    for key in sorted(selected.picks - current.picks):
        if key in existing:
            item = existing[key]
            item.canceled_at = None
            item.save(update_fields=["canceled_at", "updated_at"])
        else:
            day, period = valid_slots[key]
            slot, _ = ShiftSlot.objects.get_or_create(shift_date=day, period=period)
            ShiftPreference.objects.create(slot=slot, user=actor)

    responses = ShiftMonthResponse.objects.filter(user=actor, month_start=month)
    if selected.no_preference:
        ShiftMonthResponse.objects.get_or_create(user=actor, month_start=month)
    else:
        responses.delete()

    AuditEvent.objects.create(
        actor=actor,
        subject_user=actor,
        action="shift.preferences_saved",
        metadata={
            "month": month_value(month),
            "slot_count": len(selected.picks),
            "no_preference": selected.no_preference,
        },
    )
