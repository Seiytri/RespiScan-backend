from celery import shared_task
import logging
import uuid
import requests

from django.db import transaction
from diagnostics.models import Scan, Diagnosis, PendingScanFileDeletion
from patients.models import Patient
from inference.service import run_inference
from storage.service import delete_file, upload_file, get_signed_url


@shared_task
def cleanup_scan_files(paths=None):
    pending = PendingScanFileDeletion.objects.order_by("pk")
    if paths is not None:
        pending = pending.filter(path__in=paths)
    for entry in pending.iterator():
        try:
            delete_file("respiscan-scans", entry.path, raise_on_error=True)
        except Exception:
            logging.getLogger(__name__).warning("Storage cleanup deferred for entry %s", entry.pk)
            continue
        PendingScanFileDeletion.objects.filter(pk=entry.pk).delete()


@shared_task
def process_scan_task(scan_id: int):
    """
    Asynchronous task to process an uploaded scan.
    
    1. Downloads the image from Supabase.
    2. Runs inference.
    3. Uploads the Grad-CAM heatmap back to Supabase.
    4. Updates the Diagnosis model.
    """
    try:
        scan = Scan.objects.for_active_patients().get(id=scan_id, diagnosis__isnull=False)
    except Scan.DoesNotExist:
        return

    # 1. Download the original image from Supabase (using a signed URL to fetch it securely)
    try:
        signed_url = get_signed_url(bucket="respiscan-scans", path=scan.image_path)
        if not signed_url:
            raise ValueError("Image unavailable")
        response = requests.get(signed_url, timeout=30)
        response.raise_for_status()
        image_bytes = response.content
        result = run_inference(image_bytes)
    except Exception:
        result = None

    # Deactivation and scan deletion can happen while inference is running.
    with transaction.atomic():
        patient = Patient.objects.select_for_update().filter(pk=scan.patient_id, is_active=True).first()
        if patient is None:
            return
        diagnosis = Diagnosis.objects.filter(scan_id=scan_id).first()
        if diagnosis is None or diagnosis.detection_result != "Pending":
            return
        predictions = {"Normal": "Negative", "Pneumonia-Bacterial": "Positive"}
        label = result.get("prediction") if isinstance(result, dict) else None
        if not isinstance(label, str) or label not in predictions:
            diagnosis.detection_result = "Failed"
            diagnosis.save(update_fields=["detection_result", "updated_at"])
            return

        # 3. Upload Grad-CAM heatmap if present
        gradcam_path = ""
        if result.get("gradcam_image"):
            heatmap_bytes = result["gradcam_image"]
            # Generate a unique path for the heatmap
            gradcam_path = f"{scan.image_path}_heatmap_{uuid.uuid4().hex}.png"
            try:
                upload_file(
                    bucket="respiscan-scans",
                    path=gradcam_path,
                    file_data=heatmap_bytes,
                    content_type="image/png"
                )
            except Exception:
                diagnosis.detection_result = "Failed"
                diagnosis.save(update_fields=["detection_result", "updated_at"])
                return


        # 4. Update Diagnosis
        diagnosis.detection_result = predictions[label]
        diagnosis.model_confidence = result.get("confidence", 0.0)
        diagnosis.gradcam_image_path = gradcam_path
        diagnosis.save(update_fields=["detection_result", "model_confidence", "gradcam_image_path", "updated_at"])

        patient.refresh_scan_summary()
