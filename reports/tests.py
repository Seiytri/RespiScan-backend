from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from diagnostics.models import Diagnosis, Scan
from patients.models import Patient


class AnalyticsReportTests(TestCase):
    @patch("reportlab.rl_config.pageCompression", 0)
    def test_report_counts_only_active_patients_scans_and_diagnoses(self):
        self.client.force_login(get_user_model().objects.create_user(username="analyst"))
        for identifier, active, results in [
            ("P1", True, ["Negative"]),
            ("P2", False, ["Negative", "Positive", "Pending"]),
        ]:
            patient = Patient.objects.create(
                patient_id=identifier, name=identifier, age=30, gender="Female", is_active=active
            )
            for result in results:
                scan = Scan.objects.create(patient=patient, file_size=10)
                Diagnosis.objects.create(scan=scan, detection_result=result)

        response = self.client.post(reverse("report-generate"), {})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        # Uncompressed PDF text contains the label followed by its displayed value.
        for label, count in [
            ("CXR Scans Processed", 1),
            ("Positive Detections", 0),
            ("Negative Results", 1),
            ("Pending Diagnoses", 0),
        ]:
            with self.subTest(label=label):
                self.assertRegex(response.content, rf"\({label}:\)[^()]*\({count}\)".encode())
