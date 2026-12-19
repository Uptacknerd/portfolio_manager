from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from setup_admin import setup_admin
from setup_platforms import SupportedPlatform


class SetupAdminTests(TestCase):
    def test_setup_admin_creates_superuser_once(self):
        with patch("builtins.print"):
            setup_admin()
            setup_admin()

        User = get_user_model()
        self.assertEqual(User.objects.filter(username="admin").count(), 1)
        admin_user = User.objects.get(username="admin")
        self.assertTrue(admin_user.is_superuser)
        self.assertTrue(admin_user.check_password("admin"))

    def test_setup_admin_does_not_replace_existing_user(self):
        User = get_user_model()
        existing_user = User.objects.create_user(
            username="admin",
            password="existing-password",
        )

        with patch("builtins.print"):
            setup_admin()

        existing_user.refresh_from_db()
        self.assertFalse(existing_user.is_superuser)
        self.assertTrue(existing_user.check_password("existing-password"))


class SupportedPlatformTests(TestCase):
    @patch("setup_platforms.importlib.util.find_spec")
    def test_available_returns_only_platforms_with_installed_connectors(self, find_spec):
        find_spec.side_effect = lambda module: object() if module == "degiro_api" else None

        self.assertEqual(
            SupportedPlatform.available(),
            (SupportedPlatform.DEGIRO,),
        )
        self.assertEqual(
            find_spec.call_args_list[0].args[0],
            "degiro_api",
        )
        self.assertEqual(
            find_spec.call_args_list[1].args[0],
            "boursedirect_api",
        )
        self.assertEqual(
            find_spec.call_args_list[2].args[0],
            "etoro_api",
        )

    @patch("setup_platforms.importlib.util.find_spec", side_effect=ImportError)
    def test_missing_importable_package_is_treated_as_unavailable(self, find_spec):
        self.assertFalse(SupportedPlatform.DEGIRO.is_available)

    def test_codes_and_display_names_are_stable(self):
        self.assertEqual(SupportedPlatform.DEGIRO.code, "DEGIRO")
        self.assertEqual(SupportedPlatform.DEGIRO.display_name, "Degiro")
        self.assertEqual(SupportedPlatform.BOURSE_DIRECT.code, "BOURSE_DIRECT")
        self.assertEqual(
            SupportedPlatform.BOURSE_DIRECT.display_name,
            "Bourse Direct",
        )
        self.assertEqual(SupportedPlatform.ETORO.code, "ETORO")
        self.assertEqual(SupportedPlatform.ETORO.display_name, "eToro")
        self.assertEqual(SupportedPlatform.ETORO.api_module, "etoro_api")
