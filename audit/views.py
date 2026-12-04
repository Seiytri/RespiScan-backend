import csv
from datetime import date, timedelta

from django.http import HttpResponse
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAccountAdmin
from .models import AuditLog

class AuditExportView(APIView):
    permission_classes = [IsAccountAdmin]

    def get(self, request):
        today = timezone.localdate()
        try:
            start = date.fromisoformat(request.query_params.get('start', (today - timedelta(days=29)).isoformat()))
            end = date.fromisoformat(request.query_params.get('end', today.isoformat()))
        except ValueError:
            return Response({'error': 'Enter valid start and end dates.'}, status=400)
        if start > end:
            return Response({'error': 'End date must be on or after start date.'}, status=400)

        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="audit_{start}_{end}.csv"'
        response['Cache-Control'] = 'private, no-store'
        writer = csv.writer(response)
        writer.writerow(['Timestamp', 'Acting user', 'Action', 'Target identifier'])
        entries = (AuditLog.objects.filter(timestamp__date__range=(start, end))
                   .order_by('timestamp', 'pk').values_list('timestamp', 'user__username', 'action', 'target_object'))
        for timestamp, username, action, target in entries.iterator():
            values = (timestamp.isoformat(), username or 'System', action, target)
            writer.writerow(["'" + value if value.lstrip().startswith(('=', '+', '-', '@'))
                             or value.startswith(('\t', '\r', '\n')) else value for value in values])
        return response
