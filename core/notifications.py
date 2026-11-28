"""In-app notifications. Email is separate opt-in via Django SMTP."""

import logging

from django.conf import settings
from django.core.mail import send_mail

from core.models import Notification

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
