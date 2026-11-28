import re
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.db import transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from rest_framework.test import APIClient

from core.models import Client, Notification


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    FRONTEND_URL="https://www.omiver.me/app",
)
class PasswordChangeSignalTests(TestCase):
    def setUp(self):
        self.public_client = APIClient()

    def test_creating_user_does_not_notify(self):
        with self.captureOnCommitCallbacks(execute=True):
            user = User.objects.create_user(
                username="new-user@example.com",
                email="new-user@example.com",
                password="OmiverSecure2026!",
            )
            Client.objects.create(user=user, email="new-user@example.com")

        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Notification.objects.count(), 0)

    def test_updating_last_login_does_not_notify(self):
        user = User.objects.create_user(
            username="last-login@example.com",
            email="last-login@example.com",
            password="OmiverSecure2026!",
        )
        Client.objects.create(user=user, email="last-login@example.com")
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            with self.assertNumQueries(1):
                user.last_login = timezone.now()
                user.save(update_fields=["last_login"])

        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Notification.objects.count(), 0)

    def test_password_change_sends_email_and_creates_system_notification(self):
        user = User.objects.create_user(
            username="alert-user@example.com",
            email="alert-user@example.com",
            password="OmiverSecure2026!",
        )
        client = Client.objects.create(user=user, email="alert-user@example.com")
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            user.set_password("NewOmiverSecure2026!")
            user.save(update_fields=["password"])

        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ["alert-user@example.com"])
        self.assertEqual(sent.subject, "Your Omiver password was changed")
        self.assertIn("UTC", sent.body)
        self.assertIn("https://www.omiver.me/app/forgot-password", sent.body)
        self.assertIn("Change Password", sent.body)

        notes = list(Notification.objects.filter(recipient=client))
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0].kind, "system")
        self.assertEqual(notes[0].title, "Your Omiver password was changed")
        self.assertIn("Change Password", notes[0].body)

    def test_email_resolution_falls_back_to_client_then_username(self):
        user_with_client = User.objects.create_user(
            username="client-fallback-user",
            email="",
            password="OmiverSecure2026!",
        )
        Client.objects.create(user=user_with_client, email="client-only@example.com")

        user_with_username_email = User.objects.create_user(
            username="username-only@example.com",
            email="",
            password="OmiverSecure2026!",
        )
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            user_with_client.set_password("NewOmiverSecure2026!")
            user_with_client.save(update_fields=["password"])
            user_with_username_email.set_password("NewOmiverSecure2026!")
            user_with_username_email.save(update_fields=["password"])

        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[0].to, ["client-only@example.com"])
        self.assertEqual(mail.outbox[1].to, ["username-only@example.com"])

    def test_user_without_email_does_not_crash(self):
        user = User.objects.create_user(
            username="noemailuser",
            email="",
            password="OmiverSecure2026!",
        )
        client = Client.objects.create(user=user, email="")
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            user.set_password("NewOmiverSecure2026!")
            user.save(update_fields=["password"])

        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Notification.objects.filter(recipient=client, kind="system").count(), 1)

    def test_subsequent_non_password_save_does_not_retrigger(self):
        user = User.objects.create_user(
            username="double-save@example.com",
            email="double-save@example.com",
            password="OmiverSecure2026!",
        )
        client = Client.objects.create(user=user, email="double-save@example.com")
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            user.set_password("NewOmiverSecure2026!")
            user.save()
            user.first_name = "Updated"
            user.save()

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(Notification.objects.filter(recipient=client).count(), 1)

    def test_smtp_failure_fails_open(self):
        user = User.objects.create_user(
            username="smtp-fail@example.com",
            email="smtp-fail@example.com",
            password="OmiverSecure2026!",
        )
        client = Client.objects.create(user=user, email="smtp-fail@example.com")

        with patch("core.notifications._send_email", side_effect=RuntimeError("SMTP down")):
            with self.captureOnCommitCallbacks(execute=True):
                user.set_password("NewOmiverSecure2026!")
                user.save(update_fields=["password"])

        user.refresh_from_db()
        self.assertTrue(user.check_password("NewOmiverSecure2026!"))
        self.assertEqual(Notification.objects.filter(recipient=client, kind="system").count(), 1)

    def test_password_reset_confirm_triggers_notification(self):
        user = User.objects.create_user(
            username="reset-notify@example.com",
            email="reset-notify@example.com",
            password="OmiverSecure2026!",
        )
        Client.objects.create(user=user, email="reset-notify@example.com")
        mail.outbox.clear()

        payload = {
            "uid": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": default_token_generator.make_token(user),
            "new_password": "NewOmiverSecure2026!",
        }
        with self.captureOnCommitCallbacks(execute=True):
            res = self.public_client.post(reverse("password_reset_confirm"), payload, format="json")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, "Your Omiver password was changed")

    def test_reset_with_temp_password_triggers_notification(self):
        user = User.objects.create_user(
            username="temp-notify@example.com",
            email="temp-notify@example.com",
            password="OmiverSecure2026!",
        )
        client = Client.objects.create(user=user, email="temp-notify@example.com")
        mail.outbox.clear()

        self.public_client.post(
            reverse("send_temporary_password"),
            {"email": "temp-notify@example.com"},
            format="json",
        )
        temp_pw = re.search(r"Your temporary password is:\s*(\S+)", mail.outbox[-1].body).group(1)
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            res = self.public_client.post(
                reverse("reset_password_with_temp_password"),
                {
                    "email": "temp-notify@example.com",
                    "temporary_password": temp_pw,
                    "new_password": "NewOmiverSecure2026!",
                },
                format="json",
            )

        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, "Your Omiver password was changed")
        self.assertEqual(Notification.objects.filter(recipient=client, kind="system").count(), 1)

    def test_temp_password_login_promotion_triggers_notification(self):
        user = User.objects.create_user(
            username="temp-login-notify@example.com",
            email="temp-login-notify@example.com",
            password="OmiverSecure2026!",
        )
        client = Client.objects.create(
            user=user,
            email="temp-login-notify@example.com",
            first_name="Temp",
            last_name="Notify",
        )
        mail.outbox.clear()

        self.public_client.post(
            reverse("send_temporary_password"),
            {"email": "temp-login-notify@example.com"},
            format="json",
        )
        temp_pw = re.search(r"Your temporary password is:\s*(\S+)", mail.outbox[-1].body).group(1)
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            res = self.public_client.post(
                reverse("login"),
                {"username": "temp-login-notify@example.com", "password": temp_pw},
                format="json",
            )

        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, "Your Omiver password was changed")
        self.assertEqual(Notification.objects.filter(recipient=client, kind="system").count(), 1)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    FRONTEND_URL="https://www.omiver.me/app",
)
class PasswordChangeRollbackTests(TransactionTestCase):
    def test_rolled_back_password_change_sends_no_notification(self):
        user = User.objects.create_user(
            username="rollback@example.com",
            email="rollback@example.com",
            password="OmiverSecure2026!",
        )
        client = Client.objects.create(user=user, email="rollback@example.com")
        mail.outbox.clear()

        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                user.set_password("NewOmiverSecure2026!")
                user.save(update_fields=["password"])
                raise RuntimeError("force rollback")

        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Notification.objects.filter(recipient=client).count(), 0)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    FRONTEND_URL="https://www.omiver.me/app",
)
class ChangePasswordEndpointTests(TestCase):
    def setUp(self):
        from datetime import timedelta
        from django.contrib.auth.hashers import make_password
        from rest_framework.authtoken.models import Token
        from core.models import TemporaryPassword

        self.user = User.objects.create_user(
            username="changer@example.com",
            email="changer@example.com",
            password="OmiverSecure2026!",
        )
        self.client_profile = Client.objects.create(
            user=self.user,
            email="changer@example.com",
            first_name="Change",
            last_name="Tester",
        )
        self.token = Token.objects.create(user=self.user)
        TemporaryPassword.objects.create(
            user=self.user,
            password_hash=make_password("TempPass99AA"),
            expires_at=timezone.now() + timedelta(minutes=30),
        )
        self.auth_client = APIClient()
        self.auth_client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        self.anon_client = APIClient()
        mail.outbox.clear()

    def test_unauthenticated_request_rejected(self):
        res = self.anon_client.post(
            reverse("change_password"),
            {"current_password": "OmiverSecure2026!", "new_password": "BrandNewSecure2026!"},
            format="json",
        )
        self.assertIn(res.status_code, (401, 403))
        self.assertEqual(len(mail.outbox), 0)

    def test_missing_fields_returns_400(self):
        res = self.auth_client.post(reverse("change_password"), {"current_password": "OmiverSecure2026!"}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("message", res.data)

    def test_wrong_current_password_returns_400_and_does_not_notify(self):
        with self.captureOnCommitCallbacks(execute=True):
            res = self.auth_client.post(
                reverse("change_password"),
                {"current_password": "WrongPassword123!", "new_password": "BrandNewSecure2026!"},
                format="json",
            )
        self.assertEqual(res.status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OmiverSecure2026!"))
        self.assertEqual(len(mail.outbox), 0)

    def test_same_new_password_returns_400(self):
        with self.captureOnCommitCallbacks(execute=True):
            res = self.auth_client.post(
                reverse("change_password"),
                {"current_password": "OmiverSecure2026!", "new_password": "OmiverSecure2026!"},
                format="json",
            )
        self.assertEqual(res.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    def test_weak_new_password_returns_400(self):
        with self.captureOnCommitCallbacks(execute=True):
            res = self.auth_client.post(
                reverse("change_password"),
                {"current_password": "OmiverSecure2026!", "new_password": "short"},
                format="json",
            )
        self.assertEqual(res.status_code, 400)
        self.assertIn("password", res.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OmiverSecure2026!"))
        self.assertEqual(len(mail.outbox), 0)

    def test_change_password_rotates_token_and_preserves_session(self):
        from core.models import TemporaryPassword

        old_token_key = self.token.key
        # Also test session continuity alongside token auth
        session_client = APIClient()
        self.assertTrue(session_client.login(username="changer@example.com", password="OmiverSecure2026!"))
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            res = session_client.post(
                reverse("change_password"),
                {"current_password": "OmiverSecure2026!", "new_password": "BrandNewSecure2026!"},
                format="json",
            )

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["message"], "Password changed successfully")
        self.assertEqual(res.data["token_type"], "Token")
        new_token_key = res.data["token"]
        self.assertTrue(new_token_key)
        self.assertNotEqual(new_token_key, old_token_key)

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("BrandNewSecure2026!"))
        self.assertFalse(TemporaryPassword.objects.filter(user=self.user).exists())

        # Old token is revoked; new token works; active session stays authenticated.
        old_check = self.auth_client.get(reverse("verify_token"))
        self.assertEqual(old_check.status_code, 401)

        new_token_client = APIClient()
        new_token_client.credentials(HTTP_AUTHORIZATION=f"Token {new_token_key}")
        new_check = new_token_client.get(reverse("verify_token"))
        self.assertEqual(new_check.status_code, 200)

        session_check = session_client.get(reverse("verify_token"))
        self.assertEqual(session_check.status_code, 200)

        # Security alert email and in-app notification were emitted.
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["changer@example.com"])
        self.assertEqual(mail.outbox[0].subject, "Your Omiver password was changed")
        self.assertEqual(
            Notification.objects.filter(recipient=self.client_profile, kind="system").count(),
            1,
        )


    def test_post_commit_lookup_failure_fails_open(self):
        user = User.objects.create_user(
            username="db-blip@example.com",
            email="db-blip@example.com",
            password="OmiverSecure2026!",
        )

        with patch("core.notifications.Client.objects.filter", side_effect=RuntimeError("DB blip")):
            with self.captureOnCommitCallbacks(execute=True):
                user.set_password("NewOmiverSecure2026!")
                user.save(update_fields=["password"])

        user.refresh_from_db()
        self.assertTrue(user.check_password("NewOmiverSecure2026!"))
