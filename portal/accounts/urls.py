from django.contrib.auth.views import LogoutView
from django.urls import path

from . import management_views, update_views
from .views import PortalLoginView, PortalPasswordChangeView

app_name = "accounts"

urlpatterns = [
    path("login/", PortalLoginView.as_view(), name="login"),
    path("password/change/", PortalPasswordChangeView.as_view(), name="password_change"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("manage/", management_views.member_list, name="member_list"),
    # SJアカウント
    path("manage/create/", management_views.member_create, name="member_create"),
    path("manage/<uuid:member_id>/reissue/", management_views.member_reissue, name="member_reissue"),
    path("manage/<uuid:member_id>/suspend/", management_views.member_suspend, name="member_suspend"),
    # 職員アカウント
    path("manage/staff/create/", management_views.staff_create, name="staff_create"),
    path("manage/staff/<uuid:account_id>/reissue/", management_views.staff_reissue, name="staff_reissue"),
    path("manage/staff/<uuid:account_id>/suspend/", management_views.staff_suspend, name="staff_suspend"),
    # 共通（kind は member か staff）
    path("manage/<str:kind>/<uuid:account_id>/edit/", management_views.account_edit, name="account_edit"),
    path("manage/<str:kind>/<uuid:account_id>/reactivate/", management_views.account_reactivate, name="account_reactivate"),
    path("manage/<str:kind>/<uuid:account_id>/unlock/", management_views.account_unlock, name="account_unlock"),
    # ポータル本体の更新（職員だけ）
    path("manage/update/", update_views.portal_update, name="portal_update"),
    path("manage/update/status/", update_views.portal_update_status, name="portal_update_status"),
]
