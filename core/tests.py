from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase


class SystemSettingsPermissionTests(APITestCase):
    def test_application_admin_without_staff_flag_can_update_and_read_settings(self):
        admin = get_user_model().objects.create_user(
            username="settings-admin", role="admin", is_staff=False
        )
        self.client.force_authenticate(admin)
        url = reverse("system-settings")

        updated = self.client.patch(url, {"data_retention_period": 45}, format="json")
        self.assertEqual(updated.status_code, status.HTTP_200_OK)

        retrieved = self.client.get(url)
        self.assertEqual(retrieved.status_code, status.HTTP_200_OK)
        self.assertEqual(retrieved.data["data_retention_period"], 45)

    def test_django_staff_flag_does_not_grant_system_settings_access(self):
        employee = get_user_model().objects.create_user(
            username="settings-employee", role="staff", is_staff=True
        )
        self.client.force_authenticate(employee)
        url = reverse("system-settings")

        self.assertEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)
        updated = self.client.patch(url, {"data_retention_period": 45}, format="json")
        self.assertEqual(updated.status_code, status.HTTP_403_FORBIDDEN)
