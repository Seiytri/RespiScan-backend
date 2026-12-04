from datetime import date, timedelta
from django.http import HttpResponse
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from .models import Report
from .serializers import ReportSerializer
from .services import generate_analytics_pdf


class ReportListView(APIView):
    """List all previously generated reports."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        reports = (Report.objects.defer('original_pdf').select_related('generated_by')
                   .annotate(original_available=Q(original_pdf__isnull=False)).order_by('-generated_at')[:50])
        serializer = ReportSerializer(reports, many=True)
        return Response(serializer.data)


class ReportGenerateView(APIView):
    """
    Generate an analytics PDF report for a date range.
    POST body (optional):
      - date_range_start: YYYY-MM-DD (defaults to 30 days ago)
      - date_range_end:   YYYY-MM-DD (defaults to today)
    Returns the PDF as a downloadable file and saves a Report record.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        today = date.today()
        start_str = request.data.get('date_range_start')
        end_str = request.data.get('date_range_end')

        try:
            start_date = date.fromisoformat(start_str) if start_str else today - timedelta(days=30)
            end_date = date.fromisoformat(end_str) if end_str else today
        except (TypeError, ValueError):
            return Response(
                {"error": "Invalid date format. Use YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if end_date < start_date:
            return Response({"error": "End date must be on or after start date."}, status=400)
        config = request.data.get('config', {'demo': True, 'trends': True, 'ai': True})
        if (not isinstance(config, dict) or set(config) - {'demo', 'trends', 'ai'}
                or any(type(value) is not bool for value in config.values())):
            return Response({"error": "Invalid report sections."}, status=400)
        pdf_bytes = generate_analytics_pdf(start_date, end_date, config)

        # Save a Report record in the database
        title = f"Analytics Report — {start_date.strftime('%b %d')} to {end_date.strftime('%b %d, %Y')}"
        report = Report.objects.create(
            title=title,
            report_type='analytics',
            date_range_start=start_date,
            date_range_end=end_date,
            generated_by=request.user,
            original_pdf=pdf_bytes,
        )

        # Return the PDF as a downloadable response
        return pdf_response(report)


def pdf_response(report):
    response = HttpResponse(bytes(report.original_pdf), content_type='application/pdf')
    name = f'respiscan_analytics_{report.date_range_start}_{report.date_range_end}.pdf'
    response['Content-Disposition'] = f'attachment; filename="{name}"'
    response['Cache-Control'] = 'private, no-store'
    return response


class ReportDownloadView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        report = get_object_or_404(Report, pk=pk)
        if report.original_pdf is None:
            return Response({"error": "Original unavailable"}, status=404)
        return pdf_response(report)
