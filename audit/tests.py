import csv
import io
from datetime import datetime, timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import AuditLog


class AuditExportTests(TestCase):
    def test_only_admin_can_export(self):
        url = reverse('audit-export')
        self.assertIn(self.client.get(url).status_code, [401, 403])
        for role in ('staff', 'radiologist'):
            self.client.force_login(get_user_model().objects.create_user(username=role, role=role))
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_range_csv_escaping_and_columns(self):
        user = get_user_model().objects.create_user(username="admin", role="admin")
        self.client.force_login(user)
        entry = AuditLog.objects.create(user=user, action='edit,"record"', target_object='Scan:1\n2',
                                        metadata={'secret': 'omit me'})
        timestamp = datetime(2026, 7, 2, 23, 59, 59, tzinfo=timezone.utc)
        AuditLog.objects.filter(pk=entry.pk).update(timestamp=timestamp)
        for day in [1, 3]:
            outside = AuditLog.objects.create(action="outside")
            AuditLog.objects.filter(pk=outside.pk).update(timestamp=timestamp.replace(day=day))
        url = reverse('audit-export')
        response = self.client.get(url, {'start': '2026-07-02', 'end': '2026-07-02'})
        self.assertEqual(response.status_code, 200)
        rows = list(csv.reader(io.StringIO(response.content.decode())))
        self.assertEqual(rows, [
            ['Timestamp', 'Acting user', 'Action', 'Target identifier'],
            [timestamp.isoformat(), 'admin', 'edit,"record"', 'Scan:1\n2'],
        ])
        self.assertEqual(self.client.get(url, {'start': 'invalid'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'start': '2026-07-02', 'end': '2026-07-01'}).status_code, 400)
        with patch('audit.views.timezone.localdate', return_value=timestamp.date().replace(month=8, day=1)):
            default_csv = self.client.get(url).content.decode()
        self.assertNotIn('edit,', default_csv)
        self.assertEqual(default_csv.count('outside'), 1)
