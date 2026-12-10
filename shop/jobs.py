"""Фоновая очередь заданий на обучение без внешних брокеров.

В разработке задание запускается в daemon-потоке сразу при создании.
Для production есть management-команда `python manage.py run_job_worker`,
которая последовательно разбирает очередь TrainingJob.
"""

from __future__ import annotations

import logging
import threading

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

from shop.models import TrainingJob

logger = logging.getLogger(__name__)


def _run_backtest(params: dict):
    from shop.forecasting.service import run_backtest

    return run_backtest(model_name=params.get("model_name") or params.get("model"))


def _run_forecast(params: dict):
    from shop.forecasting.service import run_operational_forecast

    return run_operational_forecast(
        horizon=params.get("horizon"),
        model_name=params.get("model_name") or params.get("model"),
    )


def _run_walk_forward(params: dict):
    from shop.forecasting.validation import run_walk_forward

    return run_walk_forward(
        model_name=params.get("model_name") or params.get("model"),
        folds=params.get("folds"),
        horizon=params.get("horizon"),
    )


HANDLERS = {
    TrainingJob.Kind.BACKTEST: _run_backtest,
    TrainingJob.Kind.FORECAST: _run_forecast,
    TrainingJob.Kind.WALK_FORWARD: _run_walk_forward,
}


def execute_job(job_id: int) -> TrainingJob:
    """Выполняет одно задание синхронно и сохраняет результат.

    Задание захватывается атомарно: только один поток/процесс может перевести
    его из QUEUED в RUNNING, поэтому повторный запуск не создаёт дубль.
    """

    close_old_connections()
    now = timezone.now()
    claimed = TrainingJob.objects.filter(
        pk=job_id, status=TrainingJob.Status.QUEUED
    ).update(status=TrainingJob.Status.RUNNING, started_at=now)
    job = TrainingJob.objects.get(pk=job_id)
    if not claimed:
        return job

    handler = HANDLERS.get(job.kind)
    try:
        if handler is None:
            raise ValueError(f"Неизвестный тип задания: {job.kind}")
        run = handler(job.params or {})
        job.run = run
        job.status = TrainingJob.Status.COMPLETED
        job.error_message = ""
    except Exception as exc:  # noqa: BLE001
        logger.exception("Training job %s failed", job_id)
        job.status = TrainingJob.Status.FAILED
        job.error_message = f"{type(exc).__name__}: {exc}"
    finally:
        job.finished_at = timezone.now()
        job.save(update_fields=["run", "status", "error_message", "finished_at"])
        close_old_connections()
    return job


def _thread_target(job_id: int) -> None:
    try:
        execute_job(job_id)
    except Exception:  # noqa: BLE001
        logger.exception("Unhandled error in training thread for job %s", job_id)


def enqueue(
    kind: str,
    *,
    requested_by=None,
    params: dict | None = None,
    sync: bool | None = None,
) -> TrainingJob:
    """Создаёт задание и запускает его в фоне или синхронно."""

    job = TrainingJob.objects.create(
        kind=kind,
        requested_by=requested_by,
        params=params or {},
    )
    async_jobs = getattr(settings, "FORECAST_ASYNC_JOBS", True)
    if sync or not async_jobs:
        return execute_job(job.pk)
    if not getattr(settings, "FORECAST_JOB_THREAD", True):
        # Production: задание остаётся в очереди и его забирает run_job_worker.
        return job
    thread = threading.Thread(
        target=_thread_target,
        args=(job.pk,),
        name=f"training-job-{job.pk}",
        daemon=True,
    )
    thread.start()
    return job


def process_queue(limit: int | None = None) -> int:
    """Разбирает очередь заданий (для management-команды воркера)."""

    processed = 0
    queryset = TrainingJob.objects.filter(status=TrainingJob.Status.QUEUED).order_by(
        "created_at"
    )
    if limit:
        queryset = queryset[:limit]
    for job in list(queryset):
        execute_job(job.pk)
        processed += 1
    return processed
