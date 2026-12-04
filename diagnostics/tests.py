from django.test import TestCase, override_settings
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from unittest.mock import patch, MagicMock

from patients.models import Patient
from .models import Scan, Diagnosis, PendingScanFileDeletion
from .tasks import cleanup_scan_files, process_scan_task

User = get_user_model()

class ScanUploadTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='testuser', 
            password='testpassword', role='radiologist'
        )
        self.patient = Patient.objects.create(
            patient_id='P123',
            name='John Doe',
            age=30,
            gender='Male'
        )
        self.client.login(username='testuser', password='testpassword')
        self.url = reverse('scan-upload') if hasattr(reverse, 'scan-upload') else '/api/diagnostics/upload/' # Fallback if name is not scan-upload

    @patch('diagnostics.views.process_scan_task.delay')
    @patch('diagnostics.views.upload_file')
    def test_scan_upload_endpoint(self, mock_upload_file, mock_task_delay):
        # 1. Test the Upload Endpoint
        image_content = b"fake_image_data"
        file = SimpleUploadedFile("test_scan.png", image_content, content_type="image/png")
        
        response = self.client.post(
            self.url,
            {'file': file, 'patient_id': self.patient.id},
            format='multipart'
        )
        
        self.assertEqual(response.status_code, 202)
        self.assertIn('scan_id', response.data)
        
        scan_id = response.data['scan_id']
        scan = Scan.objects.get(id=scan_id)
        
        # Verify db records
        self.assertEqual(scan.original_filename, "test_scan.png")
        self.assertTrue(hasattr(scan, 'diagnosis'))
        self.assertEqual(scan.diagnosis.detection_result, 'Pending')
        
        # Verify mocks
        mock_upload_file.assert_called_once()
        mock_task_delay.assert_called_once_with(scan_id)

    @patch("diagnostics.views.process_scan_task.delay", side_effect=RuntimeError("broker unavailable"))
    @patch("diagnostics.views.upload_file")
    def test_broker_failure_returns_saved_scan_for_retry(self, upload, dispatch):
        file = SimpleUploadedFile("test.png", b"image", content_type="image/png")
        response = self.client.post(self.url, {"file": file, "patient_id": self.patient.pk})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["status"], "Failed")
        scan = Scan.objects.get(pk=response.data["scan_id"])
        self.assertEqual(scan.diagnosis.detection_result, "Failed")
        with patch("diagnostics.views.process_scan_task.delay"):
            self.assertEqual(self.client.post(reverse("scan-retry", args=[scan.pk])).status_code, 202)
        self.assertEqual(self.patient.scans.count(), 1)

    @patch('diagnostics.tasks.get_signed_url')
    @patch('diagnostics.tasks.requests.get')
    @patch('diagnostics.tasks.run_inference')
    @patch('diagnostics.tasks.upload_file')
    def test_process_scan_task(self, mock_upload_file, mock_run_inference, mock_requests_get, mock_get_signed_url):
        # Setup mock db state
        scan = Scan.objects.create(
            patient=self.patient,
            uploaded_by=self.user,
            image_path='scans/1/fake.png',
            original_filename='fake.png',
            file_type='image/png',
            file_size=123
        )
        Diagnosis.objects.create(scan=scan, detection_result='Pending', created_by=self.user)

        # Setup mock returns
        mock_get_signed_url.return_value = "http://fake-signed-url.com/fake.png"
        
        mock_response = MagicMock()
        mock_response.content = b"downloaded_image_bytes"
        mock_response.raise_for_status = MagicMock()
        mock_requests_get.return_value = mock_response

        mock_run_inference.return_value = {
            "prediction": "Pneumonia-Bacterial",
            "confidence": 0.95,
            "gradcam_image": b"fake_heatmap_bytes"
        }

        # 2. Test the Task
        process_scan_task(scan.id)
        
        # Refresh from db
        scan.refresh_from_db()
        diagnosis = scan.diagnosis
        
        self.assertEqual(diagnosis.detection_result, 'Positive')
        self.assertEqual(diagnosis.model_confidence, 0.95)
        self.assertTrue(diagnosis.gradcam_image_path.startswith(scan.image_path + '_heatmap_'))
        
        mock_get_signed_url.assert_called_once_with(bucket="respiscan-scans", path=scan.image_path)
        mock_requests_get.assert_called_once_with("http://fake-signed-url.com/fake.png", timeout=30)
        mock_run_inference.assert_called_once_with(b"downloaded_image_bytes")
        mock_upload_file.assert_called_once()
        
        # Verify heatmap upload args
        args, kwargs = mock_upload_file.call_args
        self.assertEqual(kwargs['bucket'], "respiscan-scans")
        self.assertEqual(kwargs['file_data'], b"fake_heatmap_bytes")
        self.assertEqual(kwargs['content_type'], "image/png")

    @patch('diagnostics.views.get_signed_url')
    def test_scan_result_endpoint(self, mock_get_signed_url):
        # Setup mock db state
        scan = Scan.objects.create(
            patient=self.patient,
            uploaded_by=self.user,
            image_path='scans/1/fake.png',
            original_filename='fake.png',
            file_type='image/png',
            file_size=123
        )
        Diagnosis.objects.create(
            scan=scan, 
            detection_result='Positive', 
            model_confidence=0.98,
            gradcam_image_path='scans/1/fake_heatmap.png',
            created_by=self.user
        )

        mock_get_signed_url.side_effect = [
            "http://fake-signed-url.com/fake.png",
            "http://fake-signed-url.com/fake_heatmap.png"
        ]

        url = reverse('scan-result', kwargs={'scan_id': scan.id}) if hasattr(reverse, 'scan-result') else f'/api/diagnostics/{scan.id}/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['scan_id'], scan.id)
        self.assertEqual(response.data['status'], 'Positive')
        self.assertEqual(response.data['confidence'], 0.98)
        self.assertEqual(response.data['original_image_url'], "http://fake-signed-url.com/fake.png")
        self.assertEqual(response.data['heatmap_image_url'], "http://fake-signed-url.com/fake_heatmap.png")
        
        # Verify get_signed_url was called correctly
        self.assertEqual(mock_get_signed_url.call_count, 2)
        mock_get_signed_url.assert_any_call("respiscan-scans", scan.image_path)
        mock_get_signed_url.assert_any_call("respiscan-scans", 'scans/1/fake_heatmap.png')



class PatientScanAccessTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="reader", role="radiologist")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(patient_id="P100", name="Patient", age=30, gender="Female")
        self.scan = Scan.objects.create(patient=self.patient, file_size=10, image_path="scan.png")
        self.diagnosis = Diagnosis.objects.create(scan=self.scan, gradcam_image_path="heatmap.png")

    def deactivate(self):
        Patient.objects.filter(pk=self.patient.pk).update(is_active=False)

    def test_selected_scan_detail_for_each_role(self):
        self.diagnosis.detection_result = "Positive"
        self.diagnosis.radiologist_notes = "Saved clinical notes"
        self.diagnosis.save()
        newer = Scan.objects.create(patient=self.patient, file_size=1)
        url = reverse("scan-detail", args=[self.scan.pk])
        for role in ["admin", "staff", "radiologist"]:
            with self.subTest(role=role):
                self.user.role = role
                self.user.save()
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                record = response.data
                self.assertEqual(record["id"], self.scan.pk)
                self.assertEqual(record["patient_id_code"], self.patient.patient_id)
                self.assertEqual(record["patient_name"], self.patient.name)
                self.assertEqual(record["original_image_url"], reverse("scan-image", args=[self.scan.pk]))
                self.assertEqual(record["diagnosis"]["heatmap_image_url"], reverse("scan-heatmap", args=[self.scan.pk]))
                self.assertEqual(record["diagnosis"]["detection_result"], "Positive")
                self.assertEqual(record["diagnosis"]["radiologist_notes"], "Saved clinical notes")
        self.assertIsNone(self.client.get(reverse("scan-detail", args=[newer.pk])).data["diagnosis"])
        self.client.logout()
        self.assertIn(self.client.get(url).status_code, [401, 403])

    @patch("diagnostics.views.get_signed_url", return_value="https://example.invalid/image")
    def test_patient_deactivation_removes_scan_from_read_endpoints(self, sign):
        endpoints = [
            (reverse("scan-detail", args=[self.scan.pk]), 200),
            (reverse("scan-result", args=[self.scan.pk]), 200),
            (reverse("scan-export", args=[self.scan.pk]), 200),
            (reverse("scan-image", args=[self.scan.pk]), 302),
            (reverse("scan-heatmap", args=[self.scan.pk]), 302),
            (reverse("patient-export", args=[self.patient.pk]), 200),
            (reverse("patient-history", args=[self.patient.pk]), 200),
        ]
        listing = reverse("scan-list")
        self.assertEqual(self.client.get(listing).data["count"], 1)
        for url, active_status in endpoints:
            with self.subTest(active_url=url):
                self.assertEqual(self.client.get(url).status_code, active_status)
        self.deactivate()
        sign.reset_mock()
        for url, _ in endpoints:
            with self.subTest(inactive_url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(listing).data["count"], 0)
        sign.assert_not_called()

    @patch("diagnostics.views.process_scan_task.delay")
    @patch("diagnostics.views.upload_file")
    def test_upload_requires_an_active_patient_before_storing_or_queuing(self, upload, queue):
        self.deactivate()
        for patient_id in [self.patient.pk, self.patient.pk + 1, "invalid"]:
            with self.subTest(patient_id=patient_id):
                file = SimpleUploadedFile("scan.png", b"image", content_type="image/png")
                response = self.client.post(reverse("scan-upload"), {"file": file, "patient_id": patient_id})
                self.assertEqual(response.status_code, 404)
        upload.assert_not_called()
        queue.assert_not_called()
        self.assertEqual(Scan.objects.count(), 1)

    def test_notes_and_deletion_require_an_active_patient(self):
        url = reverse("scan-result", args=[self.scan.pk])

        def patch_notes(value):
            return self.client.patch(url, {"radiologist_notes": value}, content_type="application/json")

        self.assertEqual(patch_notes("preserved").status_code, 200)
        self.deactivate()
        self.assertEqual(patch_notes("replacement").status_code, 404)
        self.client.force_login(User.objects.create_user(username="admin", role="admin"))
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.diagnosis.refresh_from_db()
        self.assertEqual(self.diagnosis.radiologist_notes, "preserved")
        Patient.objects.filter(pk=self.patient.pk).update(is_active=True)
        self.assertEqual(self.client.delete(url).status_code, 204)

    @patch("diagnostics.tasks.get_signed_url", return_value=None)
    def test_queued_work_for_a_deactivated_patient_skips_image_download(self, sign):
        self.deactivate()
        process_scan_task(self.scan.pk)
        sign.assert_not_called()

    @patch("diagnostics.tasks.get_signed_url", return_value="https://example.invalid/image")
    @patch("diagnostics.tasks.requests.get")
    @patch("diagnostics.tasks.upload_file")
    def test_deactivation_during_inference_preserves_existing_records(self, upload, fetch, sign):
        for failed in [False, True]:
            with self.subTest(inference_failed=failed):
                Patient.objects.filter(pk=self.patient.pk).update(is_active=True)

                def finish_inference(image):
                    self.deactivate()
                    if failed:
                        raise RuntimeError("inference service unavailable")
                    return {"prediction": "Normal", "confidence": 0.9, "gradcam_image": b"heatmap"}

                with patch("diagnostics.tasks.run_inference", side_effect=finish_inference):
                    process_scan_task(self.scan.pk)
                upload.assert_not_called()
                self.diagnosis.refresh_from_db()
                self.assertEqual(self.diagnosis.detection_result, "Pending")
                self.assertEqual(self.diagnosis.gradcam_image_path, "heatmap.png")
                self.patient.refresh_from_db()
                self.assertIsNone(self.patient.last_scan_date)

    @patch("diagnostics.views.process_scan_task.delay")
    def test_retry_requires_failed_scan_and_radiologist(self, dispatch):
        self.diagnosis.detection_result = "Failed"
        self.diagnosis.save()
        url = reverse("scan-retry", args=[self.scan.pk])
        for role in ["staff", "admin"]:
            self.user.role = role
            self.user.save()
            self.assertEqual(self.client.post(url).status_code, 403)
        self.user.role = "radiologist"
        self.user.save()
        self.assertEqual(self.client.post(url).status_code, 202)
        self.assertEqual(self.client.post(url).status_code, 409)
        dispatch.assert_called_once_with(self.scan.pk)
        self.diagnosis.refresh_from_db()
        self.assertEqual(self.diagnosis.detection_result, "Pending")
        self.assertEqual(self.patient.scans.count(), 1)

    def test_summary_uses_newest_scan_and_newest_definitive_result(self):
        newer = Scan.objects.create(patient=self.patient, file_size=1)
        Diagnosis.objects.create(scan=newer, detection_result="Failed")
        self.diagnosis.detection_result = "Positive"
        self.diagnosis.save()
        self.patient.refresh_scan_summary()
        self.assertEqual(self.patient.status, "Positive")
        self.assertEqual(self.patient.last_scan_date, newer.upload_timestamp)
        self.user.role = "admin"
        self.user.save()
        for scan, date, result in [(newer, self.scan.upload_timestamp, "Positive"), (self.scan, None, "Pending")]:
            self.assertEqual(self.client.delete(reverse("scan-result", args=[scan.pk])).status_code, 204)
            self.patient.refresh_from_db()
            self.assertEqual((self.patient.last_scan_date, self.patient.status), (date, result))

    @patch("diagnostics.tasks.upload_file")
    @patch("diagnostics.tasks.run_inference")
    @patch("diagnostics.tasks.requests.get")
    @patch("diagnostics.tasks.get_signed_url", return_value="https://example.invalid/image")
    def test_only_model_labels_produce_findings(self, sign, fetch, infer, upload):
        for label, expected in [(None, "Failed"), ("Unknown", "Failed"), ("Pending", "Failed"), ("Normal", "Negative")]:
            with self.subTest(label=label):
                Diagnosis.objects.filter(pk=self.diagnosis.pk).update(detection_result="Pending")
                infer.return_value = {"prediction": label} if label else {}
                process_scan_task(self.scan.pk)
                self.diagnosis.refresh_from_db()
                self.assertEqual(self.diagnosis.detection_result, expected)
        upload.assert_not_called()

    @patch("diagnostics.views.cleanup_scan_files.delay")
    @patch("diagnostics.tasks.delete_file")
    def test_deleted_scan_files_survive_storage_failure_for_retry(self, remove, dispatch):
        self.user.role = "admin"
        self.user.save()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.delete(reverse("scan-result", args=[self.scan.pk]))
            dispatch.assert_not_called()
        self.assertEqual(response.status_code, 204)
        dispatch.assert_called_once_with(["scan.png", "heatmap.png"])
        remove.side_effect = [RuntimeError("storage unavailable"), None]
        cleanup_scan_files()
        self.assertEqual(list(PendingScanFileDeletion.objects.values_list("path", flat=True)), ["scan.png"])
        remove.side_effect = None
        cleanup_scan_files()
        remove.assert_called_with("respiscan-scans", "scan.png", raise_on_error=True)
        self.assertFalse(PendingScanFileDeletion.objects.exists())
