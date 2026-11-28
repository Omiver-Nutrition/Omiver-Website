"""Django model signals for core security notifications."""

import logging

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from django.utils import timezone

logger = logging.getLogger(__name__)
User = get_user_model()


@receiver(pre_save, sender=User, dispatch_uid="core_track_user_password_change")
def track_user_password_change(sender, instance, raw=False, update_fields=None, **kwargs):
    instance._password_changed = False
    if raw or instance.pk is None:
        return
    if update_fields is not None and "password" not in update_fields:
        return
    prev_hash = (
        User.objects.filter(pk=instance.pk).values_list("password", flat=True).first()
    )
    instance._password_changed = prev_hash is not None and prev_hash != instance.password


def _dispatch_password_changed(user_id, changed_at):
    from core.notifications import notify_password_changed

    try:
        user = User.objects.filter(pk=user_id, is_active=True).first()
        if user is None:
            return
        notify_password_changed(user, changed_at=changed_at)
    except Exception:
        logger.exception("Password-change post-commit notification dispatch failed for user %s", user_id)


@receiver(post_save, sender=User, dispatch_uid="core_dispatch_user_password_change")
def dispatch_user_password_change(sender, instance, created=False, raw=False, **kwargs):
    changed = bool(getattr(instance, "_password_changed", False))
    instance._password_changed = False
    if raw or created or not changed:
        return
    user_id = instance.pk
    changed_at = timezone.now()
    transaction.on_commit(lambda: _dispatch_password_changed(user_id, changed_at))
