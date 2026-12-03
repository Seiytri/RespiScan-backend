from secrets import token_urlsafe

from django.contrib.auth import authenticate, get_user_model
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

class EmployeePasswordTests(APITestCase):
    def setUp(self):
        admin = get_user_model().objects.create_user(username='administrator', role='admin')
        self.client.force_authenticate(admin)

    def test_creation_requires_password(self):
        response = self.client.post(reverse('employee-list'), {'username': 'employee'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('password', response.data)

    def test_creation_validates_password_with_account_attributes(self):
        for value in ('1234', 'distinctiveemployee'):
            with self.subTest(value=value):
                response = self.client.post(reverse('employee-list'), {
                    'username': 'distinctiveemployee', 'password': value,
                }, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn('password', response.data)

    def test_valid_password_authenticates_across_admin_edits(self):
        original = token_urlsafe(24)
        response = self.client.post(reverse('employee-list'), {
            'username': 'employee', 'password': original,
        }, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertNotIn('password', response.data)
        detail = reverse('employee-detail', args=[response.data['id']])

        response = self.client.patch(detail, {'department': 'Radiology'}, format='json')
        self.assertEqual(response.status_code, 200)
        response = self.client.patch(detail, {'password': 'employee'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('password', response.data)
        self.assertIsNotNone(authenticate(username='employee', password=original))

        replacement = token_urlsafe(24)
        response = self.client.patch(detail, {'password': replacement}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('password', response.data)
        self.assertIsNotNone(authenticate(username='employee', password=replacement))
        self.assertIsNone(authenticate(username='employee', password=original))
