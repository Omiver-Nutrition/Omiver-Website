"""In-app notifications. Email is separate opt-in via Django SMTP."""

import logging
from datetime import timezone as dt_timezone

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from core.models import Client, Notification

logger = logging.getLogger(__name__)


def _send_email(to_email, title, body):
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", None) or getattr(settings, "EMAIL_HOST_USER", None) or "noreply@omiver.me"
    return send_mail(title, body, from_email, [to_email], fail_silently=False)


def notify_clients(clients, title, body, kind="general", created_by=None, send_email=False, report_url=None):
    """Create one Notification per recipient. Optionally email each recipient too."""
    title = (title or "").strip()
    body = (body or "").strip()
    if not title or not body:
        raise ValueError("title and body are required")
    clients = list(clients)
    objs = [
        Notification(recipient=client, title=title, body=body, kind=kind, created_by=created_by)
        for client in clients
    ]
    if not objs:
        return 0
    Notification.objects.bulk_create(objs)
    if send_email:
        for client in clients:
            if client.email:
                try:
                    text = body if not report_url else f"{body}\n\n{report_url}"
                    _send_email(client.email, title, text)
                except Exception as exc:
                    logger.warning("Notification email to %s failed: %s", client.email, exc)
    return len(objs)



def _resolve_password_alert_email(user, client=None):
    user_email = (getattr(user, "email", None) or "").strip()
    if user_email:
        return user_email
    client_email = (getattr(client, "email", None) or "").strip() if client is not None else ""
    if client_email:
        return client_email
    username = (getattr(user, "username", None) or "").strip()
    if "@" in username:
        return username
    return ""


def notify_password_changed(user, changed_at=None):
    """Send a security email and create an in-app Notification after a password change."""
    timestamp = changed_at or timezone.now()
    if timezone.is_aware(timestamp):
        utc_ts = timestamp.astimezone(dt_timezone.utc)
    else:
        utc_ts = timestamp.replace(tzinfo=dt_timezone.utc)
    formatted_time = utc_ts.strftime("%Y-%m-%d %H:%M UTC")

    frontend_base = (
        getattr(settings, "FRONTEND_URL", None) or "https://www.omiver.me/app"
    ).rstrip("/")
    recovery_url = f"{frontend_base}/forgot-password"

    subject = "Your Omiver password was changed"
    in_app_body = (
        f"Your Omiver account password was changed on {formatted_time}. "
        "If you did not make this change or want to choose a different password, "
        "update it immediately under Profile -> Settings -> Change Password or reset your password."
    )
    email_body = (
        "Hi,\n\n"
        f"Your Omiver account password was changed on {formatted_time}.\n\n"
        "If you made this change and want to keep your new password, no further action is needed.\n\n"
        "If you did not make this change — or if you would like to take further action and choose a new password — "
        "please reset your password immediately using the link below:\n\n"
        f"{recovery_url}\n\n"
        "If you are currently signed in to the Omiver app, you can also update your password anytime under "
        "Profile -> Settings -> Change Password.\n"
    )

    try:
        client = Client.objects.filter(user=user).first()
    except Exception as exc:
        logger.warning("Client lookup failed during password-change notification for user %s: %s", user.pk, exc)
        client = None
    notified_in_app = False
    if client is not None:
        try:
            notify_clients([client], subject, in_app_body, kind="system", send_email=False)
            notified_in_app = True
        except Exception as exc:
            logger.warning("In-app password-change notification failed for user %s: %s", user.pk, exc)

    emailed = False
    recipient_email = _resolve_password_alert_email(user, client=client)
    if recipient_email:
        try:
            _send_email(recipient_email, subject, email_body)
            emailed = True
        except Exception as exc:
            logger.warning("Password-change alert email to %s failed: %s", recipient_email, exc)

    return {"notified_in_app": notified_in_app, "emailed": emailed}
