SESSION_VERSION_KEY = "sj_account_session_version"


def remember_session_version(sender, request, user, **kwargs):
    request.session[SESSION_VERSION_KEY] = user.session_version
