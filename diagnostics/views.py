from django.db import transaction
from rest_framework.generics import get_object_or_404
from rest_framework import views, status
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, BasePermission
from rest_framework.parsers import MultiPartParser
import uuid

from patients.models import Patient
from .models import Scan, Diagnosis, PendingScanFileDeletion
from storage.service import upload_file
from .tasks import cleanup_scan_files, process_scan_task
from audit.service import log_action

class CanRunDiagnosis(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == 'radiologist' and not request.user.is_admin


def queue_diagnosis(scan_id):
    try:
        process_scan_task.delay(scan_id)
        return True
    except Exception:
        Diagnosis.objects.filter(scan_id=scan_id, detection_result="Pending").update(detection_result="Failed")
        return False


class RetryDiagnosisView(views.APIView):
    permission_classes = [CanRunDiagnosis]

    def post(self, request, scan_id):
        with transaction.atomic():
            diagnosis = get_object_or_404(
                Diagnosis.objects.select_related("scan__patient").select_for_update(),
                scan_id=scan_id, scan__patient__is_active=True,
            )
            if diagnosis.detection_result != "Failed":
                return Response({"detail": "Only failed diagnoses can be retried."}, status=409)
            diagnosis.detection_result = "Pending"
            diagnosis.save(update_fields=["detection_result", "updated_at"])
        if not queue_diagnosis(scan_id):
            return Response({"detail": "Unable to schedule diagnosis."}, status=503)
        return Response({"scan_id": scan_id}, status=202)


class ScanUploadView(views.APIView):
    """
    Handles chest X-ray uploads.
    Saves the file to Supabase, creates the database records,
    and dispatches a Celery task to run the inference model asynchronously.
    """
    permission_classes = [CanRunDiagnosis]
    parser_classes = [MultiPartParser]

    def post(self, request):
        file_obj = request.FILES.get('file')
        if not file_obj:
            return Response({"error": "No file provided"}, status=status.HTTP_400_BAD_REQUEST)

        patient_id = request.data.get('patient_id')
        if not patient_id:
            return Response({"error": "patient_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            patient = get_object_or_404(Patient.objects.select_for_update(), pk=patient_id, is_active=True)
            # Generate a unique path for Supabase
            ext = file_obj.name.split('.')[-1]
            unique_filename = f"{uuid.uuid4().hex}.{ext}"
            storage_path = f"scans/{patient.pk}/{unique_filename}"

            # 1. Upload original file to Supabase
            upload_file(
                bucket="respiscan-scans",
                path=storage_path,
                file_data=file_obj.read(),
                content_type=file_obj.content_type
            )

            # 2. Create Database Records
            scan = Scan.objects.create(
                patient=patient,
                uploaded_by=request.user,
                image_path=storage_path,
                original_filename=file_obj.name,
                file_type=file_obj.content_type,
                file_size=file_obj.size
            )

            Diagnosis.objects.create(
                scan=scan,
                detection_result='Pending',
                created_by=request.user
            )

            patient.refresh_scan_summary()

            # Log the sensitive action
            log_action(
                user=request.user,
                action="scan_uploaded",
                target_object=f"Scan:{scan.id}",
                metadata={"patient_id": patient_id}
            )

        # 3. Trigger Async Celery Task
        if not queue_diagnosis(scan.id):
            return Response({
                "scan_id": scan.id,
                "status": "Failed",
                "message": "Scan saved. Diagnosis could not be scheduled. Retry this scan.",
            }, status=status.HTTP_201_CREATED)

        return Response({
            "message": "Scan uploaded successfully. Inference is running in the background.",
            "scan_id": scan.id
        }, status=status.HTTP_202_ACCEPTED)

from storage.service import get_signed_url

class ScanResultView(views.APIView):
    """
    Fetches the status and results of a scan diagnosis.
    Returns signed URLs for the images if they exist.
    """
    permission_classes = [IsAuthenticated]

    def delete(self, request, scan_id):
        if not request.user.is_admin:
            return Response(status=status.HTTP_403_FORBIDDEN)
        with transaction.atomic():
            patient = get_object_or_404(
                Patient.objects.select_for_update(of=("self",)), scans__pk=scan_id, is_active=True
            )
            scan = get_object_or_404(patient.scans, pk=scan_id)
            diagnosis = getattr(scan, "diagnosis", None)
            paths = [path for path in (scan.image_path, getattr(diagnosis, "gradcam_image_path", "")) if path]
            if paths:
                PendingScanFileDeletion.objects.bulk_create(
                    [PendingScanFileDeletion(path=path) for path in paths], ignore_conflicts=True
                )
                transaction.on_commit(lambda: cleanup_scan_files.delay(paths), robust=True)
            scan.delete()
            patient.refresh_scan_summary()
            log_action(user=request.user, action="scan_deleted", target_object=f"Scan:{scan_id}")
        return Response(status=status.HTTP_204_NO_CONTENT)

    def patch(self, request, scan_id):
        if request.user.role != "radiologist" and not request.user.is_admin:
            return Response(status=status.HTTP_403_FORBIDDEN)
        notes = request.data.get("radiologist_notes")
        if not isinstance(notes, str):
            return Response({"detail": "Radiologist notes must be text."}, status=400)
        with transaction.atomic():
            diagnosis = get_object_or_404(
                Diagnosis.objects.select_related("scan__patient").select_for_update(of=("scan__patient",)),
                scan_id=scan_id,
                scan__patient__is_active=True,
            )
            diagnosis.radiologist_notes = notes
            diagnosis.save(update_fields=["radiologist_notes", "updated_at"])
        return Response({"radiologist_notes": notes})

    def get(self, request, scan_id):
        try:
            scan = Scan.objects.for_active_patients().get(id=scan_id)
            diagnosis = scan.diagnosis
        except (Scan.DoesNotExist, Diagnosis.DoesNotExist):
            return Response({"error": "Scan not found"}, status=status.HTTP_404_NOT_FOUND)

        # Get signed urls for frontend display
        original_url = get_signed_url("respiscan-scans", scan.image_path) if scan.image_path else None
        heatmap_url = get_signed_url("respiscan-scans", diagnosis.gradcam_image_path) if diagnosis.gradcam_image_path else None

        return Response({
            "scan_id": scan.id,
            "status": diagnosis.detection_result,
            "confidence": diagnosis.model_confidence,
            "original_image_url": original_url,
            "heatmap_image_url": heatmap_url,
            "radiologist_notes": diagnosis.radiologist_notes
        })

from django.http import HttpResponse
from reports.services import generate_clinical_pdf

class ScanExportView(views.APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, scan_id):
        try:
            pdf_bytes = generate_clinical_pdf(scan_id)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

        response = HttpResponse(pdf_bytes, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="scan_{scan_id}_report.pdf"'
        return response

from rest_framework import generics
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters
from .serializers import ScanSerializer
from patients.views import StandardResultsSetPagination

class ScanDetailView(generics.RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    queryset = Scan.objects.for_active_patients().select_related("patient", "diagnosis")
    serializer_class = ScanSerializer


class ScanListView(generics.ListAPIView):
    """
    Lists all past scans, searchable by patient name, filterable.
    """
    permission_classes = [IsAuthenticated]
    queryset = Scan.objects.for_active_patients().order_by('-upload_timestamp')
    serializer_class = ScanSerializer
    pagination_class = StandardResultsSetPagination
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]

    # Filter by exact fields
    filterset_fields = ['patient__id', 'diagnosis__detection_result', 'uploaded_by']

    # Search by partial match
    search_fields = ['patient__name', 'patient__patient_id']

    # Allow ordering
    ordering_fields = ['upload_timestamp', 'diagnosis__model_confidence']


from django.http import HttpResponseRedirect, Http404

class ScanImageView(views.APIView):
    """
    Direct asynchronous image proxy/redirect for a scan's original image.
    Redirects to Supabase signed URL and caches for high performance.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, scan_id):
        try:
            scan = Scan.objects.for_active_patients().get(id=scan_id)
        except Scan.DoesNotExist:
            raise Http404("Scan not found")
        if not scan.image_path:
            raise Http404("Image path not found")
        url = get_signed_url("respiscan-scans", scan.image_path, expires_in=7200)
        if not url:
            raise Http404("Image could not be retrieved")
        response = HttpResponseRedirect(url)
        response['Cache-Control'] = 'private, no-store'
        return response


class ScanHeatmapView(views.APIView):
    """
    Direct asynchronous image proxy/redirect for a scan's Grad-CAM heatmap.
    Redirects to Supabase signed URL and caches for high performance.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, scan_id):
        try:
            diagnosis = Diagnosis.objects.get(scan_id=scan_id, scan__patient__is_active=True)
        except Diagnosis.DoesNotExist:
            raise Http404("Diagnosis not found")
        if not diagnosis.gradcam_image_path:
            raise Http404("Heatmap image not found")
        url = get_signed_url("respiscan-scans", diagnosis.gradcam_image_path, expires_in=7200)
        if not url:
            raise Http404("Heatmap could not be retrieved")
        response = HttpResponseRedirect(url)
        response['Cache-Control'] = 'private, no-store'
        return response
