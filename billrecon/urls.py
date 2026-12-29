"""billrecon 路由根：/api/* 进 reconapp，/api/healthz 与 __diag 亦在 reconapp.urls。"""
from django.urls import include, path

urlpatterns = [
    path("api/", include("reconapp.urls")),
]
