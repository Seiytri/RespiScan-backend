from django.contrib import admin
from django.urls import path, include
from audit.views import AuditExportView

api_urlpatterns = [
    path('audit/export/', AuditExportView.as_view(), name='audit-export'),
    path('auth/', include('accounts.urls')),
    path('patients/', include('patients.urls')),
    path('diagnostics/', include('diagnostics.urls')),
    path('analytics/', include('core.urls')),
    path('reports/', include('reports.urls')),
    path('notifications/', include('notifications.urls')),
]

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include(api_urlpatterns)),
]

