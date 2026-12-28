"""reconapp 路由（TASK §3.5 端点契约）。"""
from django.urls import path

from . import views

urlpatterns = [
    path("healthz", views.HealthzApi.as_view()),
    path("bills/apply", views.BillApplyApi.as_view()),
    path("bills/<str:task_id>", views.BillDetailApi.as_view()),
    path("bills/<str:task_id>/import", views.BillImportApi.as_view()),
    path("bills/<str:task_id>/sync", views.BillSyncApi.as_view()),
    path("discrepancies", views.DiscrepancyListApi.as_view()),
    path("discrepancies/export.csv", views.DiscrepancyExportApi.as_view()),
    path("jobs/dead", views.DeadJobListApi.as_view()),
    path("jobs/<int:job_id>/requeue", views.DeadJobRequeueApi.as_view()),
    path("__diag/mem", views.DiagMemApi.as_view()),
]
