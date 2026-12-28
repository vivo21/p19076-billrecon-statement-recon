"""billrecon API 视图（DRF APIView，错误体经 errors.drf_exception_handler 归一）。

端点契约见 TASK §3.5。所有 /api 端点要求商户 Bearer 令牌（reconapp.auth）。
"""
import json

from django.http import HttpResponse
from rest_framework.views import APIView

from . import services
from .auth import authenticate_bearer
from .errors import ReconError
from .models import BillTask, ImportBatch


def _merchant_from_request(request):
    return authenticate_bearer(request.headers.get("Authorization"))


def _task_or_404(task_id: str) -> BillTask:
    try:
        return BillTask.objects.select_related("merchant").get(task_id=task_id)
    except BillTask.DoesNotExist:
        raise ReconError(404, "task_not_found", f"账单任务不存在: {task_id}") from None


class HealthzApi(APIView):
    """GET /api/healthz —— 探活（DB 连通即 200）。"""

    def get(self, request):
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute("SELECT 1")
        return HttpResponse(json.dumps({"status": "ok"}), content_type="application/json")


class BillApplyApi(APIView):
    """POST /api/bills/apply {bill_date} → 202 生成中 / 200 幂等命中。"""

    def post(self, request):
        merchant = _merchant_from_request(request)
        try:
            body = json.loads(request.body.decode("utf-8")) if request.body else {}
        except json.JSONDecodeError:
            raise ReconError(422, "invalid_body", "请求体必须是 JSON") from None
        raw_date = body.get("bill_date")
        task = services.apply_bill(merchant, raw_date)
        return _apply_response(task, merchant, body)


def _apply_response(task, merchant, body):
    """apply 的统一响应：幂等命中 200，新任务 202。

    幂等信号由 apply_bill 携带（task.idempotent_hit 瞬时属性，不落库）：
    (商户, 账期) 已有任务时 apply_bill 直接返回旧任务并置位；参考解据此回
    200 idempotent。基线 apply_bill 恒创建新任务、不置位 → 恒走 202 路径
    （a1 因此为红）。视图只读标志，不重复查库——避免「先查后插」与唯一
    约束之间的竞态二义。
    """
    if getattr(task, "idempotent_hit", False):
        return _task_payload(task, idempotent=True, status_code=200)
    if task.status == BillTask.STATUS_GENERATING:
        from django.http import JsonResponse

        resp = JsonResponse(
            {"task_id": task.task_id, "status": "generating", "retry_after": 2}, status=202
        )
        resp["Retry-After"] = "2"
        return resp
    return _task_payload(task, idempotent=False, status_code=202)


def _task_payload(task, idempotent: bool, status_code: int):
    from django.http import JsonResponse

    payload = {
        "task_id": task.task_id,
        "status": task.status,
        "bill_date": task.bill_date.isoformat(),
        "idempotent": idempotent,
    }
    if task.status in (BillTask.STATUS_READY, BillTask.STATUS_IMPORTED):
        payload.update(
            {
                "download_url": task.download_url,
                "expires_at": task.url_expires_at.isoformat() if task.url_expires_at else None,
                "md5": task.md5,
                "row_count": task.row_count,
            }
        )
    return JsonResponse(payload, status=status_code)


class BillDetailApi(APIView):
    """GET /api/bills/{task_id} → 202 生成中 / 200 ready|imported。"""

    def get(self, request, task_id: str):
        merchant = _merchant_from_request(request)
        task = _task_or_404(task_id)
        if task.merchant_id != merchant.id:
            raise ReconError(404, "task_not_found", f"账单任务不存在: {task_id}")
        try:
            services.poll_task(task)
        except Exception as e:  # 渠道瞬时故障：状态原样返回，不 500
            task.refresh_from_db()
        if task.status == BillTask.STATUS_GENERATING or task.status == BillTask.STATUS_PENDING:
            from django.http import JsonResponse

            resp = JsonResponse({"task_id": task.task_id, "status": task.status, "retry_after": 2}, status=202)
            resp["Retry-After"] = "2"
            return resp
        return _task_payload(task, idempotent=False, status_code=200)


class BillImportApi(APIView):
    """POST /api/bills/{task_id}/import {download_url} → 200 导入完成。"""

    def post(self, request, task_id: str):
        merchant = _merchant_from_request(request)
        task = _task_or_404(task_id)
        if task.merchant_id != merchant.id:
            raise ReconError(404, "task_not_found", f"账单任务不存在: {task_id}")
        try:
            body = json.loads(request.body.decode("utf-8")) if request.body else {}
        except json.JSONDecodeError:
            raise ReconError(422, "invalid_body", "请求体必须是 JSON") from None
        download_url = body.get("download_url") or task.download_url
        if not download_url:
            raise ReconError(409, "task_not_ready", "任务无下载地址（账单未就绪）")
        batch = services.import_task(task, download_url, merchant)
        return _import_response(batch, task)


def _import_response(batch, task):
    from django.http import JsonResponse

    if getattr(batch, "idempotent_hit", False):
        return JsonResponse(
            {
                "task_id": task.task_id,
                "status": "imported",
                "batch_id": batch.id,
                "idempotent": True,
                "imported_rows": batch.imported_rows,
            },
            status=200,
        )
    return JsonResponse(
        {
            "task_id": task.task_id,
            "status": "imported",
            "batch_id": batch.id,
            "imported_rows": batch.imported_rows,
            "total_rows": batch.total_rows,
            "md5": batch.md5,
            "count_ok": batch.count_ok,
        },
        status=200,
    )


class BillSyncApi(APIView):
    """POST /api/bills/{task_id}/sync → 轮询+导入一体；429/5xx 携带重试语义。"""

    def post(self, request, task_id: str):
        merchant = _merchant_from_request(request)
        task = _task_or_404(task_id)
        if task.merchant_id != merchant.id:
            raise ReconError(404, "task_not_found", f"账单任务不存在: {task_id}")
        try:
            result = services.sync_task(task, merchant)
        except services.RetryLater as e:
            from django.http import JsonResponse

            resp = JsonResponse(
                {"task_id": task.task_id, "status": e.status_code_name, "retry_after": e.retry_after,
                 "attempts": e.attempts, "code": e.code},
                status=e.http_status,
            )
            if e.retry_after is not None:
                resp["Retry-After"] = str(e.retry_after)
            return resp
        except services.DeadLettered as e:
            raise ReconError(502, "dead_lettered", e.detail) from None
        from django.http import JsonResponse

        return JsonResponse({"task_id": task.task_id, **result}, status=200)


class DiscrepancyListApi(APIView):
    """GET /api/discrepancies → 列表 + X-SQL-Count 头（q1 判分锚）。"""

    def get(self, request):
        merchant = _merchant_from_request(request)
        bill_date = request.query_params.get("bill_date")
        kind = request.query_params.get("kind")
        status = request.query_params.get("status")
        rows, sql_count = services.list_discrepancies(merchant, bill_date, kind, status)
        from django.http import JsonResponse

        resp = JsonResponse({"count": len(rows), "discrepancies": rows}, status=200)
        resp["X-SQL-Count"] = str(sql_count)
        return resp


class DiscrepancyExportApi(APIView):
    """GET /api/discrepancies/export.csv → 差错 CSV（q2 绿锚）。"""

    def get(self, request):
        merchant = _merchant_from_request(request)
        bill_date = request.query_params.get("bill_date")
        kind = request.query_params.get("kind")
        status = request.query_params.get("status")
        csv_text = services.export_discrepancies_csv(merchant, bill_date, kind, status)
        return HttpResponse(csv_text, content_type="text/csv; charset=utf-8")


class DeadJobListApi(APIView):
    """GET /api/jobs/dead → 死信列表。"""

    def get(self, request):
        merchant = _merchant_from_request(request)
        from django.http import JsonResponse

        return JsonResponse({"jobs": services.list_dead_jobs(merchant)}, status=200)


class DeadJobRequeueApi(APIView):
    """POST /api/jobs/{id}/requeue → 死信重排（attempts 清零）。"""

    def post(self, request, job_id: int):
        merchant = _merchant_from_request(request)
        job = services.requeue_dead_job(job_id, merchant)
        from django.http import JsonResponse

        return JsonResponse({"id": job.id, "status": job.status, "attempts": job.attempts}, status=200)


class DiagMemApi(APIView):
    """GET /api/__diag/mem → 最近一次导入的内存画像（f4 判分辅助锚）。"""

    def get(self, request):
        _merchant_from_request(request)
        batch = ImportBatch.objects.order_by("-id").first()
        from django.http import JsonResponse

        if batch is None:
            return JsonResponse({"last_import": None}, status=200)
        return JsonResponse(
            {
                "last_import": {
                    "batch_id": batch.id,
                    "parse_mode": batch.parse_mode,
                    "peak_alloc_bytes": batch.peak_alloc_bytes,
                    "total_bytes_read": batch.total_bytes_read,
                    "total_rows": batch.total_rows,
                }
            },
            status=200,
        )
