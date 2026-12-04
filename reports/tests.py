from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from diagnostics.models import Diagnosis, Scan
from patients.models import Patient
from reports.models import Report


class AnalyticsReportTests(TestCase):
    @patch("reportlab.rl_config.pageCompression", 0)
    def test_each_selected_section_and_historical_bytes(self):
        self.client.force_login(get_user_model().objects.create_user(username="reader"))
        patient = Patient.objects.create(patient_id="EXPORT", name="Example", age=42, gender="Female")
        scan = Scan.objects.create(patient=patient, file_size=10)
        diagnosis = Diagnosis.objects.create(scan=scan, detection_result="Positive", model_confidence=0.875)
        labels = {'demo': b'Demographics', 'trends': b'Monthly Trends', 'ai': b'AI Confidence Scores'}
        values = {'demo': b'Female: 1', 'trends': b'scans: 1', 'ai': b'87.5%'}
        for section in labels:
            with self.subTest(section=section):
                response = self.client.post(reverse("report-generate"), {"config": {section: True}},
                                            content_type="application/json")
                self.assertEqual(response.status_code, 200)
                self.assertIn(values[section], response.content)
                for key, label in labels.items():
                    self.assertEqual(label in response.content, key == section)
        report = Report.objects.latest('pk')
        diagnosis.model_confidence = 0.1
        diagnosis.save()
        url = reverse('report-download', args=[report.pk])
        self.assertEqual(self.client.get(url).content, response.content)
        listed = self.client.get(reverse('report-list')).json()[0]
        self.assertTrue(listed['original_available'])
        self.assertNotIn('original_pdf', listed)
        self.client.logout()
        self.assertIn(self.client.get(url).status_code, [401, 403])

    def test_legacy_original_is_unavailable(self):
        self.client.force_login(get_user_model().objects.create_user(username="reader"))
        report = Report.objects.create(title="Legacy", report_type="analytics", file_path="reports/example.pdf")
        self.assertFalse(self.client.get(reverse('report-list')).json()[0]['original_available'])
        self.assertEqual(self.client.get(reverse('report-download', args=[report.pk])).status_code, 404)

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
