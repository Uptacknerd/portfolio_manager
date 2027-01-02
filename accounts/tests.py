from django.contrib.auth import get_user_model
from django.test import TestCase, modify_settings, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.middleware import SESSION_LAST_ACTIVITY_KEY
from accounts.setup_state import is_setup_needed


@modify_settings(MIDDLEWARE={"remove": "accounts.middleware.SetupWizardMiddleware"})
class AuthenticationViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="portfolio-user",
            password="secure-test-password",
        )

    def test_login_page_uses_custom_template(self):
        response = self.client.get(reverse("login"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/login.html")
        self.assertContains(response, "Connexion")
        self.assertIn("form", response.context)

    def test_valid_credentials_log_in_and_redirect_to_configured_destination(self):
        response = self.client.post(
            reverse("login"),
            {"username": "portfolio-user", "password": "secure-test-password"},
        )

        self.assertRedirects(
            response,
            reverse("trading_accounts:account_list"),
            fetch_redirect_response=False,
        )
        self.assertEqual(
            int(self.client.session["_auth_user_id"]),
            self.user.pk,
        )

    def test_invalid_credentials_keep_user_logged_out(self):
        response = self.client.post(
            reverse("login"),
            {"username": "portfolio-user", "password": "incorrect-password"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].non_field_errors())
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_authenticated_user_is_redirected_away_from_login(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("login"))

        self.assertRedirects(
            response,
            reverse("trading_accounts:account_list"),
            fetch_redirect_response=False,
        )

    def test_external_next_url_is_not_used_after_login(self):
        response = self.client.post(
            f"{reverse('login')}?next=https://example.invalid/",
            {"username": "portfolio-user", "password": "secure-test-password"},
        )

        self.assertRedirects(
            response,
            reverse("trading_accounts:account_list"),
            fetch_redirect_response=False,
        )

    def test_authenticated_non_staff_user_leaving_admin_login_is_redirected_to_accounts(self):
        self.client.force_login(self.user)

        response = self.client.get("/admin/login/?next=/admin/")

        self.assertRedirects(
            response,
            reverse("trading_accounts:account_list"),
            fetch_redirect_response=False,
        )

    def test_dashboard_requires_authentication(self):
        response = self.client.get(reverse("dashboard"))

        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('dashboard')}",
        )

    def test_dashboard_displays_authenticated_username(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/dashboard.html")
        self.assertContains(response, "Bienvenue, portfolio-user!")

    def test_dashboard_hides_admin_link_for_non_staff_user(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse("admin:index"))
        self.assertNotContains(response, "Admin Django")

    def test_dashboard_shows_admin_link_for_staff_user(self):
        staff_user = get_user_model().objects.create_user(
            username="staff-user",
            password="secure-staff-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("admin:index"))
        self.assertContains(response, "Admin Django")

    def test_logout_clears_session_and_redirects_to_login(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse("logout"))

        self.assertRedirects(response, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    @override_settings(SESSION_INACTIVITY_TIMEOUT_SECONDS=120)
    def test_inactive_authenticated_session_is_expired(self):
        self.client.force_login(self.user)
        session = self.client.session
        session[SESSION_LAST_ACTIVITY_KEY] = (
            timezone.now().timestamp() - 121
        )
        session.save()

        response = self.client.get(reverse("dashboard"))

        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('dashboard')}",
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    @override_settings(SESSION_INACTIVITY_TIMEOUT_SECONDS=120)
    def test_active_authenticated_session_refreshes_last_activity(self):
        self.client.force_login(self.user)
        session = self.client.session
        previous_activity = timezone.now().timestamp() - 10
        session[SESSION_LAST_ACTIVITY_KEY] = previous_activity
        session.save()

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertGreater(
            float(self.client.session[SESSION_LAST_ACTIVITY_KEY]),
            previous_activity,
        )

    @override_settings(SESSION_INACTIVITY_TIMEOUT_SECONDS=120)
    def test_invalid_last_activity_expires_session(self):
        for invalid_activity in (float("nan"), float("inf"), -1):
            with self.subTest(invalid_activity=invalid_activity):
                self.client.force_login(self.user)
                session = self.client.session
                session[SESSION_LAST_ACTIVITY_KEY] = invalid_activity
                session.save()

                response = self.client.get(reverse("dashboard"))

                self.assertRedirects(
                    response,
                    f"{reverse('login')}?next={reverse('dashboard')}",
                )
                self.assertNotIn("_auth_user_id", self.client.session)

    def test_root_redirects_to_login(self):
        response = self.client.get("/")

        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)


@modify_settings(MIDDLEWARE={"remove": "accounts.middleware.SetupWizardMiddleware"})
class AdminUserListTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superuser = get_user_model().objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="secure-admin-password",
        )

    def test_admin_user_changelist_renders(self):
        self.client.force_login(self.superuser)

        response = self.client.get(reverse("admin:auth_user_changelist"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Utilisateur")

    def test_staff_user_keeps_access_to_admin_login_destination(self):
        self.client.force_login(self.superuser)

        response = self.client.get("/admin/login/?next=/admin/")

        self.assertRedirects(
            response,
            reverse("admin:index"),
            fetch_redirect_response=False,
        )

    @override_settings(SESSION_INACTIVITY_TIMEOUT_SECONDS=1200)
    def test_session_settings_are_displayed_read_only_in_admin(self):
        self.client.force_login(self.superuser)

        response = self.client.get(
            reverse("admin:accounts_sessionsettings_changelist")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "20 minutes")
        self.assertContains(response, "1200")
        self.assertNotContains(response, 'name="session_timeout_seconds"')


class SetupWizardTests(TestCase):
    """Le tunnel de configuration s'impose tant qu'aucun superutilisateur n'existe."""

    def test_setup_not_needed_once_superuser_exists(self):
        get_user_model().objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="secure-admin-password",
        )
        self.assertFalse(is_setup_needed())

    def test_setup_needed_without_superuser(self):
        get_user_model().objects.create_user(
            username="regular", password="secure-test-password"
        )
        self.assertTrue(is_setup_needed())

    def test_middleware_redirects_to_wizard_before_setup(self):
        response = self.client.get(reverse("login"))
        self.assertRedirects(response, reverse("setup_wizard"))

    def test_middleware_redirects_admin_and_root_before_setup(self):
        for path in ("/admin/", "/"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertRedirects(response, reverse("setup_wizard"))

    def test_wizard_step_one_offers_migration(self):
        response = self.client.get(reverse("setup_wizard"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/setup_wizard.html")
        self.assertEqual(response.context["step"], 1)

    def test_wizard_runs_migrations_and_advances_to_admin_step(self):
        response = self.client.post(
            reverse("setup_wizard"), {"action": "migrate"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["step"], 2)

    def test_wizard_creates_admin_and_shows_platforms(self):
        self.client.post(reverse("setup_wizard"), {"action": "migrate"})
        response = self.client.post(
            reverse("setup_wizard"),
            {
                "action": "create_admin",
                "username": "first-admin",
                "email": "admin@example.com",
                "password": "secure-wizard-password",
                "password_confirm": "secure-wizard-password",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["step"], 3)
        admin_user = get_user_model().objects.get(username="first-admin")
        self.assertTrue(admin_user.is_superuser)
        self.assertTrue(
            any(p["code"] == "DEGIRO" for p in response.context["platforms"])
        )

    def test_wizard_rejects_mismatched_passwords(self):
        self.client.post(reverse("setup_wizard"), {"action": "migrate"})
        response = self.client.post(
            reverse("setup_wizard"),
            {
                "action": "create_admin",
                "username": "first-admin",
                "password": "secure-wizard-password",
                "password_confirm": "different-password",
            },
        )
        self.assertEqual(response.context["step"], 2)
        self.assertIn("ne correspondent pas", response.context["status"]["error"])
        self.assertFalse(
            get_user_model().objects.filter(username="first-admin").exists()
        )

    def test_finish_redirects_to_login_and_unlocks_application(self):
        self.client.post(reverse("setup_wizard"), {"action": "migrate"})
        self.client.post(
            reverse("setup_wizard"),
            {
                "action": "create_admin",
                "username": "first-admin",
                "password": "secure-wizard-password",
                "password_confirm": "secure-wizard-password",
            },
        )
        response = self.client.post(reverse("setup_wizard"), {"action": "finish"})
        self.assertRedirects(response, reverse("login"))
        self.assertFalse(is_setup_needed())
        # L'application est de nouveau accessible sans redirection.
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)

    def test_wizard_redirects_to_app_once_setup_is_done(self):
        get_user_model().objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="secure-admin-password",
        )
        response = self.client.get(reverse("setup_wizard"))
        self.assertRedirects(
            response,
            reverse("trading_accounts:account_list"),
            fetch_redirect_response=False,
        )
