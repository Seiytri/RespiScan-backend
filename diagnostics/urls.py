from django.urls import path
from .views import (
    RetryDiagnosisView,
    ScanUploadView, 
    ScanResultView, 
    ScanExportView, 
    ScanListView,
    ScanDetailView,
    ScanImageView,
    ScanHeatmapView,
)

urlpatterns = [
    path('scans/', ScanListView.as_view(), name='scan-list'),
    path('scans/<int:pk>/', ScanDetailView.as_view(), name='scan-detail'),
    path('scans/<int:scan_id>/image/', ScanImageView.as_view(), name='scan-image'),
    path('scans/<int:scan_id>/heatmap/', ScanHeatmapView.as_view(), name='scan-heatmap'),
    path('<int:scan_id>/retry/', RetryDiagnosisView.as_view(), name='scan-retry'),
    path('upload/', ScanUploadView.as_view(), name='scan-upload'),
    path('<int:scan_id>/', ScanResultView.as_view(), name='scan-result'),
    path('<int:scan_id>/export/', ScanExportView.as_view(), name='scan-export'),
]
