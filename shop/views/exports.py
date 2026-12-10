"""Экспорт отчётов в CSV (открывается в Excel с корректной кодировкой)."""

from __future__ import annotations

import csv
from decimal import Decimal

from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from shop.models import ModelRun
from shop.permissions import role_required


class _Utf8BomCsv:
    """Пишет CSV с BOM, чтобы Excel не ломал кириллицу."""

    def __init__(self, response: HttpResponse):
        self.writer = csv.writer(response, delimiter=";")

    def writerow(self, row):
        self.writer.writerow(row)


def _csv_response(filename: str) -> tuple[HttpResponse, _Utf8BomCsv]:
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response.write("\ufeff")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response, _Utf8BomCsv(response)


def _fmt(value) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return str(value.quantize(Decimal("0.01")))
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


@require_GET
@role_required("manager", "admin")
def export_forecast_csv(request):
    """Выгрузка последнего рабочего прогноза по дням и товарам."""

    run = (
        ModelRun.objects.filter(
            kind=ModelRun.Kind.OPERATIONAL, status=ModelRun.Status.COMPLETED
        )
        .order_by("-created_at")
        .first()
    )
    response, writer = _csv_response(
        f"florais_forecast_{timezone.localdate():%Y%m%d}.csv"
    )
    writer.writerow(
        [
            "Дата",
            "Товар",
            "Артикул",
            "Прогноз, шт.",
            "Нижняя граница",
            "Верхняя граница",
            "Пиковый день",
            "Праздник",
        ]
    )
    if run:
        rows = run.forecasts.select_related("product").order_by("date", "product__name")
        for item in rows.iterator():
            writer.writerow(
                [
                    item.date.strftime("%d.%m.%Y"),
                    item.product.name,
                    item.product.sku,
                    _fmt(item.predicted_quantity),
                    _fmt(item.lower_bound),
                    _fmt(item.upper_bound),
                    "да" if item.is_peak else "нет",
                    item.holiday_name,
                ]
            )
    return response


@require_GET
@role_required("manager", "admin")
def export_recommendations_csv(request):
    """Выгрузка рекомендаций по закупке."""

    run = (
        ModelRun.objects.filter(
            kind=ModelRun.Kind.OPERATIONAL, status=ModelRun.Status.COMPLETED
        )
        .order_by("-created_at")
        .first()
    )
    response, writer = _csv_response(
        f"florais_purchases_{timezone.localdate():%Y%m%d}.csv"
    )
    writer.writerow(
        [
            "Товар",
            "Артикул",
            "Приоритет",
            "Прогноз спроса",
            "Текущий остаток",
            "Страховой запас",
            "Требуемый запас",
            "Закупить, шт.",
            "Обоснование",
        ]
    )
    if run:
        rows = run.recommendations.select_related("product").order_by(
            "priority", "-purchase_quantity"
        )
        for item in rows.iterator():
            writer.writerow(
                [
                    item.product.name,
                    item.product.sku,
                    item.priority_label,
                    _fmt(item.forecast_demand),
                    item.current_stock,
                    _fmt(item.safety_stock),
                    _fmt(item.required_stock),
                    item.purchase_quantity,
                    item.reason,
                ]
            )
    return response


@require_GET
@role_required("manager", "admin")
def export_analytics_csv(request):
    """Выгрузка метрик бэктеста: сегменты и качество по товарам."""

    run_id = request.GET.get("run", "").strip()
    queryset = ModelRun.objects.filter(
        kind=ModelRun.Kind.BACKTEST, status=ModelRun.Status.COMPLETED
    ).order_by("-created_at")
    if run_id and not run_id.isdigit():
        run = None
    else:
        run = queryset.filter(pk=int(run_id)).first() if run_id else queryset.first()
    response, writer = _csv_response(
        f"florais_backtest_{run.pk if run else 'none'}.csv"
    )
    writer.writerow(["Блок", "Сегмент/товар", "MAE", "RMSE", "MAPE, %", "WAPE, %",
                     "Bias, %", "Покрытие, %", "Наблюдений"])
    if run:
        for metric in run.metrics.all().order_by("segment"):
            writer.writerow(
                [
                    "Метрики модели",
                    metric.get_segment_display(),
                    _fmt(metric.mae),
                    _fmt(metric.rmse),
                    _fmt(metric.mape),
                    _fmt(metric.wape),
                    _fmt(metric.bias_pct),
                    _fmt(metric.coverage_pct),
                    metric.n_obs,
                ]
            )
        rows = (
            run.forecasts.select_related("product")
            .values(
                "product__name",
                "product_id",
                "predicted_quantity",
                "actual_quantity",
                "lower_bound",
                "upper_bound",
            )
            .iterator()
        )
        grouped: dict[int, dict] = {}
        for row in rows:
            bucket = grouped.setdefault(
                row["product_id"],
                {
                    "name": row["product__name"],
                    "actual": [],
                    "predicted": [],
                    "inside": 0,
                },
            )
            actual = row["actual_quantity"] or 0
            bucket["actual"].append(actual)
            bucket["predicted"].append(row["predicted_quantity"] or 0)
            if row["lower_bound"] <= actual <= row["upper_bound"]:
                bucket["inside"] += 1
        for bucket in grouped.values():
            n = len(bucket["actual"]) or 1
            errors = [
                abs(p - a) for p, a in zip(bucket["predicted"], bucket["actual"])
            ]
            writer.writerow(
                [
                    "Качество по товару",
                    bucket["name"],
                    _fmt(sum(errors) / n),
                    "",
                    "",
                    "",
                    "",
                    _fmt(bucket["inside"] / n * 100),
                    n,
                ]
            )
    return response
