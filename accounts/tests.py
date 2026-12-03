from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase


class AccountRoleTests(APITestCase):
    def test_only_admin_can_list_accounts_even_with_django_staff_flag(self):
        for role, expected in [("admin", 200), ("radiologist", 403), ("staff", 403)]:
            with self.subTest(role=role):
                user = get_user_model().objects.create_user(username=role, role=role, is_staff=True)
                self.client.force_authenticate(user)
                response = self.client.get(reverse("employee-list"))
                self.assertEqual(response.status_code, expected)

    def test_admin_can_promote_default_staff_account(self):
        users = get_user_model().objects
        target = users.create_user(username="new")
        self.assertEqual(target.role, "staff")
        self.client.force_authenticate(users.create_user(username="admin", role="admin"))
        response = self.client.patch(reverse("employee-detail", args=[target.pk]),
                                     {"role": "radiologist"}, format="json")
        self.assertEqual(response.status_code, 200)
        target.refresh_from_db()
        self.assertEqual(target.role, "radiologist")
