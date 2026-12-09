from portal.accounts.models import RoleGrant

from .models import DailyReport


TEAM_ROLES = frozenset({RoleGrant.Role.SJ, RoleGrant.Role.STAFF})


def report_roles(user):
    if not user.is_authenticated or not user.is_active:
        return frozenset()
    return frozenset(user.role_grants.values_list("role", flat=True))


def can_read_reports(user):
    """日報を読めるのは SJ と職員だけ。役割のないアカウント（管理用など）には見せない。"""
    return bool(report_roles(user) & TEAM_ROLES)


def reports_visible_to(user):
    queryset = DailyReport.objects.select_related("author")
    if can_read_reports(user):
        return queryset
    return queryset.none()


def report_history_visible_to(user):
    roles = report_roles(user)
    queryset = reports_visible_to(user)
    if RoleGrant.Role.STAFF in roles:
        return queryset
    if RoleGrant.Role.SJ in roles:
        return queryset.filter(author=user)
    return queryset.none()


def home_report_context(user):
    roles = report_roles(user)
    handovers = reports_visible_to(user).exclude(handover="")[:5]
    return {
        "show_reports": bool(roles & TEAM_ROLES),
        "can_write_report": RoleGrant.Role.SJ in roles,
        "recent_handovers": handovers,
    }
