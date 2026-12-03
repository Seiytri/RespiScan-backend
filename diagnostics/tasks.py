from celery import shared_task
import uuid
import requests

from django.db import transaction
from diagnostics.models import Scan, Diagnosis
from patients.models import Patient
from inference.service import run_inference
from storage.service import upload_file, get_signed_url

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
        scan = Scan.objects.get(id=scan_id, patient__is_active=True, diagnosis__isnull=False)
    except Scan.DoesNotExist:
        return

    # 1. Download the original image from Supabase (using a signed URL to fetch it securely)
    signed_url = get_signed_url(bucket="respiscan-scans", path=scan.image_path)
    if not signed_url:
        return
        
    response = requests.get(signed_url, timeout=30)
    response.raise_for_status()
    image_bytes = response.content

    # 2. Run inference
    try:
        result = run_inference(image_bytes)
    except Exception:
        result = None

    # Deactivation and scan deletion can happen while inference is running.
    with transaction.atomic():
        patient = Patient.objects.select_for_update().filter(pk=scan.patient_id, is_active=True).first()
        if patient is None:
            return
        diagnosis = Diagnosis.objects.filter(scan_id=scan_id).first()
        if diagnosis is None:
            return
        if result is None:
            diagnosis.detection_result = "Failed"
            diagnosis.save(update_fields=["detection_result", "updated_at"])
            return

        # 3. Upload Grad-CAM heatmap if present
        gradcam_path = ""
        if result.get("gradcam_image"):
            heatmap_bytes = result["gradcam_image"]
            # Generate a unique path for the heatmap
            gradcam_path = f"{scan.image_path}_heatmap_{uuid.uuid4().hex}.png"
            upload_file(
                bucket="respiscan-scans",
                path=gradcam_path,
                file_data=heatmap_bytes,
                content_type="image/png"
            )

        # 4. Update Diagnosis
        raw_prediction = result.get("prediction", "Pending")
        if raw_prediction == "Normal":
            mapped_result = "Negative"
        elif raw_prediction == "Pending":
            mapped_result = "Pending"
        else:
            mapped_result = "Positive"

        diagnosis.detection_result = mapped_result
        diagnosis.model_confidence = result.get("confidence", 0.0)
        diagnosis.gradcam_image_path = gradcam_path
        diagnosis.save(update_fields=["detection_result", "model_confidence", "gradcam_image_path", "updated_at"])

        # Update patient latest scan info only if this scan is newer or equal (avoid out-of-order race conditions)
        if patient.last_scan_date is None or scan.upload_timestamp >= patient.last_scan_date:
            patient.last_scan_date = scan.upload_timestamp
            if mapped_result in ['Positive', 'Negative']:
                patient.status = mapped_result
            patient.save(update_fields=['last_scan_date', 'status', 'updated_at'])
