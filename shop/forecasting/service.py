"""Сервис обучения, бэктеста и рабочего прогнозирования спроса."""

from __future__ import annotations

import math
import time
from datetime import timedelta

import numpy as np
import pandas as pd
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from shop.models import (
    Forecast,
    ModelMetric,
    ModelRun,
    PeakDate,
    Product,
    PromoPeriod,
    RealMarketRecord,
    Recommendation,
    SalesRecord,
)

from .backends import fit_predict
from .constants import HOLIDAYS
from .metrics import (
    comparison_stats,
    cost_threshold_analysis,
    high_demand_confusion,
    segment_metrics,
    weekly_stockout_confusion,
)
from .synthetic import daily_totals

# Минимум наблюдений, при котором регрессия с сезонными признаками устойчива.
MIN_HISTORY_DAYS = 35


def holiday_definitions() -> list[dict]:
    """Праздники из БД, дополненные встроенным справочником.

    Пользовательские пики переопределяют стандартные праздники с той же
    датой, но не удаляют остальные встроенные праздники.
    """

    peaks = list(PeakDate.objects.all())
    if not peaks:
        return HOLIDAYS

    result = [dict(holiday) for holiday in HOLIDAYS]
    index = {(item["month"], item["day"]): position for position, item in enumerate(result)}
    for peak in peaks:
        entry = {
            "code": result[index[(peak.month, peak.day)]]["code"]
            if (peak.month, peak.day) in index
            else f"peak_{peak.month}_{peak.day}",
            "name": peak.name,
            "short_name": peak.name.split("—")[0].strip(),
            "month": peak.month,
            "day": peak.day,
            "coefficient": float(peak.demand_coefficient),
            "window": peak.window_days,
            "color": peak.color,
        }
        key = (peak.month, peak.day)
        if key in index:
            result[index[key]] = entry
        else:
            index[key] = len(result)
            result.append(entry)
    return result


def _load_sales(
    dataset: str | None = None,
    *,
    start=None,
    end=None,
    product_id: int | None = None,
) -> pd.DataFrame:
    queryset = SalesRecord.objects.select_related("product").all()
    if dataset:
        queryset = queryset.filter(dataset=dataset)
    if start:
        queryset = queryset.filter(date__gte=start)
    if end:
        queryset = queryset.filter(date__lte=end)
    if product_id:
        queryset = queryset.filter(product_id=product_id)

    rows = list(
        queryset.values(
            "product_id",
            "product__name",
            "product__sku",
            "date",
            "quantity",
            "is_peak",
            "holiday_name",
            "promo",
        )
    )
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame["date"] = pd.to_datetime(frame["date"])
        # Одна дата на товар: при пересечении train/holdout не должно быть
        # «сдвоенных» дней, иначе SARIMAX обучается на дубликатах индекса.
        frame = frame.drop_duplicates(subset=["product_id", "date"], keep="last")
        frame = frame.sort_values(["product_id", "date"]).reset_index(drop=True)
    return frame


def _to_builtin(value):
    """Рекурсивно приводит numpy-типы к JSON-совместимым Python-типам."""

    if isinstance(value, dict):
        return {key: _to_builtin(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_builtin(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def _model_label(model_name: str) -> str:
    return {
        "sarimax": "SARIMAX(1,0,1)(1,0,1,7) + экзогенные признаки",
        "regression": "Сезонная регрессия (Fourier + праздничные лаги)",
        "auto": "SARIMAX с автоматическим fallback",
    }.get(model_name, model_name)


def _real_reference_frame() -> pd.DataFrame:
    rows = list(RealMarketRecord.objects.values("date", "cut_flowers"))
    if not rows:
        return pd.DataFrame(columns=["date", "quantity"])
    frame = pd.DataFrame(rows).rename(columns={"cut_flowers": "quantity"})
    frame["date"] = pd.to_datetime(frame["date"])
    return frame.sort_values("date").reset_index(drop=True)


def run_backtest(model_name: str | None = None, *, horizon: int = 365) -> ModelRun:
    """Обучает модель на 2 годах синтетики и проверяет на 3-м годе."""

    model_name = model_name or getattr(settings, "FORECAST_MODEL", "sarimax")
    train = _load_sales(SalesRecord.Dataset.TRAIN)
    holdout = _load_sales(SalesRecord.Dataset.HOLDOUT)
    if train.empty or holdout.empty:
        raise RuntimeError(
            "Нет данных для бэктеста. Выполните: python manage.py generate_sales"
        )

    start_time = time.perf_counter()
    run = ModelRun.objects.create(
        kind=ModelRun.Kind.BACKTEST,
        model_name=_model_label(model_name),
        status=ModelRun.Status.RUNNING,
        train_start=train["date"].min().date(),
        train_end=train["date"].max().date(),
        test_start=holdout["date"].min().date(),
        test_end=holdout["date"].max().date(),
        horizon_days=int(holdout["date"].nunique()),
        params={"requested_model": model_name, "safety_rate": settings.FORECAST_SAFETY_STOCK_RATE},
    )

    holidays = holiday_definitions()
    frames: list[pd.DataFrame] = []
    validation_frames: list[pd.DataFrame] = []
    fallback_count = 0
    used_models: set[str] = set()
    forecast_objects: list[Forecast] = []

    try:
        for product_id, train_group in train.groupby("product_id"):
            test_group = holdout[holdout["product_id"] == product_id].sort_values("date")
            if test_group.empty or len(train_group) < MIN_HISTORY_DAYS:
                continue

            train_group = train_group.sort_values("date")
            prediction = fit_predict(
                pd.DatetimeIndex(train_group["date"]),
                train_group["quantity"].to_numpy(dtype=float),
                pd.DatetimeIndex(test_group["date"]),
                holidays,
                model_name=model_name,
                promo_train=train_group["promo"].astype(float).to_numpy(),
                # Фактические флаги акций теста, а не искусственные нули:
                # иначе модель не видит промо-дни и метрики искажены.
                promo_pred=test_group["promo"].astype(float).to_numpy(),
                validation_folds=int(
                    getattr(settings, "FORECAST_THRESHOLD_VALIDATION_FOLDS", 4)
                ),
            )
            if prediction.fallback:
                fallback_count += 1
            used_models.add(prediction.model_name)

            # Out-of-sample окна внутри обучения нужны для выбора порогов
            # по стоимости ошибок. Тестовый год в выборе не участвует.
            if prediction.validation is not None and not prediction.validation.empty:
                validation_frame = prediction.validation.copy()
                validation_frame["product_id"] = int(product_id)
                validation_frames.append(validation_frame)

            frame = pd.DataFrame(
                {
                    "product_id": int(product_id),
                    "product_name": test_group["product__name"].iloc[0],
                    "date": test_group["date"].to_numpy(),
                    "actual": test_group["quantity"].to_numpy(dtype=float),
                    "predicted": prediction.mean,
                    "lower": prediction.lower,
                    "upper": prediction.upper,
                    "is_peak": test_group["is_peak"].astype(bool).to_numpy(),
                    "holiday_name": test_group["holiday_name"].to_numpy(),
                }
            )
            frames.append(frame)

            for row in frame.itertuples(index=False):
                forecast_objects.append(
                    Forecast(
                        run=run,
                        product_id=int(row.product_id),
                        date=pd.Timestamp(row.date).date(),
                        predicted_quantity=round(float(row.predicted), 3),
                        lower_bound=round(float(row.lower), 3),
                        upper_bound=round(float(row.upper), 3),
                        actual_quantity=float(row.actual),
                        is_peak=bool(row.is_peak),
                        holiday_name=str(row.holiday_name or ""),
                    )
                )

        if not frames:
            raise RuntimeError("Не удалось построить прогноз ни для одного товара.")

        all_predictions = pd.concat(frames, ignore_index=True)
        metrics = segment_metrics(all_predictions)

        validation_predictions = (
            pd.concat(validation_frames, ignore_index=True)
            if validation_frames
            else pd.DataFrame(columns=["date", "actual", "predicted", "product_id"])
        )
        cost_fp = float(getattr(settings, "FORECAST_COST_FP", 1.0))
        cost_fn = float(getattr(settings, "FORECAST_COST_FN", 3.0))

        # Порог выбирается по out-of-sample окнам внутри обучающего ряда и
        # затем фиксируется. На тестовом годе только оценивается результат.
        threshold_analysis = cost_threshold_analysis(
            validation_predictions,
            train,
            cost_fp=cost_fp,
            cost_fn=cost_fn,
        )
        optimal_multiplier = 1.0
        if threshold_analysis.get("available") and threshold_analysis.get("optimal"):
            optimal_multiplier = float(threshold_analysis["optimal"]["multiplier"])
        demand_confusion = high_demand_confusion(
            all_predictions, train, threshold_multiplier=optimal_multiplier
        )

        validation_stockout = weekly_stockout_confusion(
            validation_predictions,
            train,
            horizon=7,
            safety_rate=settings.FORECAST_SAFETY_STOCK_RATE,
            cost_fp=cost_fp,
            cost_fn=cost_fn,
        )
        stockout_multiplier = 1.0
        if validation_stockout.get("selected_by_cost"):
            stockout_multiplier = float(
                validation_stockout.get("threshold_multiplier", 1.0)
            )
        stockout_confusion = weekly_stockout_confusion(
            all_predictions,
            train,
            horizon=7,
            safety_rate=settings.FORECAST_SAFETY_STOCK_RATE,
            threshold_multiplier=stockout_multiplier,
            cost_fp=cost_fp,
            cost_fn=cost_fn,
        )

        real_reference = _real_reference_frame()
        comparison = comparison_stats(daily_totals(train), real_reference)

        duration = time.perf_counter() - start_time
        summary = {
            "duration_seconds": round(duration, 2),
            "products": int(all_predictions["product_id"].nunique()),
            "forecast_points": int(len(all_predictions)),
            "requested_model": model_name,
            "used_models": sorted(used_models),
            "fallback_products": fallback_count,
            "safety_rate": settings.FORECAST_SAFETY_STOCK_RATE,
            "applied_threshold_multiplier": optimal_multiplier,
            "stockout_threshold_multiplier": stockout_multiplier,
            "threshold_selection": {
                "source": "validation_windows",
                "description": (
                    "Множители порогов выбраны по out-of-sample окнам внутри "
                    "обучающего ряда и зафиксированы до оценки на тесте."
                ),
                "observations": int(len(validation_predictions)),
                "days": int(validation_predictions["date"].nunique())
                if not validation_predictions.empty
                else 0,
                "high_demand_multiplier": optimal_multiplier,
                "stockout_multiplier": stockout_multiplier,
            },
            "calibration": {
                "enabled": bool(getattr(settings, "FORECAST_CALIBRATION_ENABLED", True)),
                "bias_correction": bool(
                    getattr(settings, "FORECAST_BIAS_CORRECTION", True)
                ),
                "folds": getattr(settings, "FORECAST_CALIBRATION_FOLDS", 2),
                "window_days": getattr(
                    settings, "FORECAST_CALIBRATION_WINDOW_DAYS", 60
                ),
                "interval_quantile": getattr(
                    settings, "FORECAST_INTERVAL_QUANTILE", 0.90
                ),
                "bias_clip": getattr(settings, "FORECAST_BIAS_CLIP", 0.15),
            },
            "demand_confusion": demand_confusion,
            "threshold_analysis": threshold_analysis,
            "stockout_confusion": {
                key: value
                for key, value in stockout_confusion.items()
                if key != "windows"
            },
            "comparison": comparison,
            "segment_metrics": {item["segment"]: item for item in metrics},
            "train_days": int(train["date"].nunique()),
            "test_days": int(holdout["date"].nunique()),
            "train_quantity_mean": round(float(train["quantity"].mean()), 3),
            "test_quantity_mean": round(float(holdout["quantity"].mean()), 3),
        }

        with transaction.atomic():
            # Точки прогноза и метрики пишем вместе: при сбое не остаётся
            # запуск с частично сохранёнными данными.
            Forecast.objects.bulk_create(forecast_objects, batch_size=1000)
            for item in metrics:
                ModelMetric.objects.create(
                    run=run,
                    segment=item["segment"],
                    n_obs=item["n_obs"],
                    mae=item["mae"],
                    rmse=item["rmse"],
                    mape=item["mape"],
                    wape=item["wape"],
                    bias_pct=item["bias_pct"],
                    coverage_pct=item["coverage_pct"],
                    actual_mean=item["actual_mean"],
                    predicted_mean=item["predicted_mean"],
                )
            run.status = ModelRun.Status.COMPLETED
            run.summary = _to_builtin(summary)
            run.save(update_fields=["status", "summary"])

    except Exception as exc:  # noqa: BLE001
        run.status = ModelRun.Status.FAILED
        run.error_message = f"{type(exc).__name__}: {exc}"
        run.summary = {"duration_seconds": round(time.perf_counter() - start_time, 2)}
        run.save(update_fields=["status", "error_message", "summary"])
        raise

    return run


def run_operational_forecast(
    *, horizon: int | None = None, model_name: str | None = None
) -> ModelRun:
    """Строит рабочий прогноз на 7 дней и рекомендации по дозакупке."""

    horizon = horizon or getattr(settings, "FORECAST_HORIZON_DAYS", 7)
    model_name = model_name or getattr(settings, "FORECAST_MODEL", "sarimax")
    today = timezone.localdate()
    history = _load_sales(end=today - timedelta(days=1))
    if history.empty:
        raise RuntimeError("Нет истории продаж. Выполните: python manage.py generate_sales")

    # Опираемся на фактическую последнюю дату, а не на «желаемую»: если данные
    # устарели, прогноз не должен сдвигаться и врать в метаданных.
    history_end = history["date"].max().date()

    start_time = time.perf_counter()
    run = ModelRun.objects.create(
        kind=ModelRun.Kind.OPERATIONAL,
        model_name=_model_label(model_name),
        status=ModelRun.Status.RUNNING,
        train_start=history["date"].min().date(),
        train_end=history_end,
        horizon_days=horizon,
        params={
            "requested_model": model_name,
            "safety_rate": settings.FORECAST_SAFETY_STOCK_RATE,
        },
    )

    holidays = holiday_definitions()
    # Первый шаг модели после последнего наблюдения — следующий день.
    forecast_dates = pd.date_range(
        history_end + timedelta(days=1), periods=horizon, freq="D"
    )
    products = list(
        Product.objects.filter(is_active=True).select_related("supplier").order_by("name")
    )
    promo_periods = list(PromoPeriod.objects.filter(is_active=True))
    forecasts: list[Forecast] = []
    recommendations: list[Recommendation] = []
    failed_products: list[dict] = []
    fallback_count = 0
    used_models: set[str] = set()
    peak_by_date = {}

    def _promo_pred(day) -> float:
        # Обучающий признак promo бинарный (0/1), поэтому на прогнозе тоже
        # передаём флаг, а не долю uplift: иначе эффект акции занижается.
        for period in promo_periods:
            if period.product_id and period.product_id != product.id:
                continue
            if period.covers(day):
                return 1.0
        return 0.0

    for holiday in holidays:
        for year in {today.year, today.year + 1}:
            try:
                peak_date = pd.Timestamp(year=year, month=holiday["month"], day=holiday["day"]).date()
            except ValueError:
                continue
            if forecast_dates[0].date() <= peak_date <= forecast_dates[-1].date():
                peak_by_date[peak_date] = holiday.get("short_name") or holiday["name"]
            # Разгон до праздника тоже считаем пиковым окном.
            for offset in range(1, int(holiday.get("window", 10)) + 1):
                ramp_date = peak_date - timedelta(days=offset)
                if forecast_dates[0].date() <= ramp_date <= forecast_dates[-1].date():
                    peak_by_date.setdefault(
                        ramp_date, f"разгон: {holiday.get('short_name') or holiday['name']}"
                    )

    for product in products:
        product_history = history[history["product_id"] == product.id].sort_values("date")
        if product_history.empty:
            failed_products.append(
                {"product_id": product.id, "product": product.name, "error": "нет истории"}
            )
            continue
        if len(product_history) < MIN_HISTORY_DAYS:
            failed_products.append(
                {
                    "product_id": product.id,
                    "product": product.name,
                    "error": f"недостаточно истории: {len(product_history)} дн.",
                }
            )
            continue
        try:
            prediction = fit_predict(
                pd.DatetimeIndex(product_history["date"]),
                product_history["quantity"].to_numpy(dtype=float),
                forecast_dates,
                holidays,
                model_name=model_name,
                promo_train=product_history["promo"].astype(float).to_numpy(),
                promo_pred=np.array(
                    [_promo_pred(ts.date()) for ts in forecast_dates], dtype=float
                ),
            )
        except Exception as exc:  # noqa: BLE001
            failed_products.append(
                {
                    "product_id": product.id,
                    "product": product.name,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        if prediction.fallback:
            fallback_count += 1
        used_models.add(prediction.model_name)

        for offset, timestamp in enumerate(forecast_dates):
            forecast_date = timestamp.date()
            forecasts.append(
                Forecast(
                    run=run,
                    product=product,
                    date=forecast_date,
                    predicted_quantity=round(float(prediction.mean[offset]), 3),
                    lower_bound=round(float(prediction.lower[offset]), 3),
                    upper_bound=round(float(prediction.upper[offset]), 3),
                    is_peak=forecast_date in peak_by_date,
                    holiday_name=peak_by_date.get(forecast_date, ""),
                )
            )

        demand = float(np.sum(prediction.mean))
        safety = math.ceil(demand * settings.FORECAST_SAFETY_STOCK_RATE)
        lead_time = product.supplier.lead_time_days if product.supplier_id else 0
        daily_average = float(product_history["quantity"].tail(28).mean() or 0)
        lead_demand = math.ceil(daily_average * lead_time)
        required = demand + safety + lead_demand
        purchase = max(0, math.ceil(required - product.stock_quantity))
        if purchase <= 0:
            continue

        coverage = product.stock_quantity / required if required else 1.0
        if coverage < 0.5:
            priority = Recommendation.Priority.CRITICAL
        elif coverage < 0.75:
            priority = Recommendation.Priority.HIGH
        elif coverage < 0.95:
            priority = Recommendation.Priority.MEDIUM
        else:
            priority = Recommendation.Priority.LOW

        holiday_note = ""
        for holiday in holidays:
            peak_date = holiday["month"], holiday["day"]
            for year in {today.year, today.year + 1}:
                try:
                    candidate = pd.Timestamp(year=year, month=peak_date[0], day=peak_date[1]).date()
                except ValueError:
                    continue
                delta = (candidate - today).days
                if 0 <= delta <= 21:
                    holiday_note = (
                        f" Ближайший пик: {holiday.get('short_name') or holiday['name']} "
                        f"через {delta} дн."
                    )
                    break
            if holiday_note:
                break

        lead_note = (
            f" Срок поставки {lead_time} дн. — резерв {lead_demand} шт."
            if lead_time
            else ""
        )
        promo_note = ""
        active_promos = [
            period.name
            for period in promo_periods
            if (not period.product_id or period.product_id == product.id)
            and any(period.covers(ts.date()) for ts in forecast_dates)
        ]
        if active_promos:
            promo_note = f" Учтена акция: {', '.join(active_promos[:2])}."

        recommendations.append(
            Recommendation(
                run=run,
                product=product,
                horizon_days=horizon,
                forecast_demand=round(demand, 3),
                current_stock=product.stock_quantity,
                safety_stock=float(safety),
                required_stock=round(required, 3),
                purchase_quantity=purchase,
                priority=priority,
                reason=(
                    f"Прогноз спроса на {horizon} дн. — {demand:.0f} шт., "
                    f"остаток — {product.stock_quantity} шт., страховой запас "
                    f"{settings.FORECAST_SAFETY_STOCK_RATE * 100:.0f}% — {safety} шт."
                    f"{lead_note} Рекомендуется закупить {purchase} шт."
                    f"{holiday_note}{promo_note}"
                ),
            )
        )

    if not forecasts:
        raise RuntimeError(
            "Не удалось построить прогноз ни для одного товара. "
            f"Пропущено товаров: {len(failed_products)}."
        )

    duration = time.perf_counter() - start_time
    critical = sum(1 for r in recommendations if r.priority == Recommendation.Priority.CRITICAL)
    high = sum(1 for r in recommendations if r.priority == Recommendation.Priority.HIGH)
    nearest_peak = None
    peak_candidates = []
    for holiday in holidays:
        try:
            candidate = pd.Timestamp(
                year=today.year, month=holiday["month"], day=holiday["day"]
            ).date()
        except ValueError:
            continue
        if candidate < today:
            candidate = pd.Timestamp(
                year=today.year + 1, month=holiday["month"], day=holiday["day"]
            ).date()
        peak_candidates.append(
            {
                "name": holiday.get("short_name") or holiday["name"],
                "date": str(candidate),
                "days_until": (candidate - today).days,
            }
        )
    if peak_candidates:
        nearest_peak = min(peak_candidates, key=lambda item: item["days_until"])

    summary = _to_builtin(
        {
            "duration_seconds": round(duration, 2),
            "products": len(products) - len(failed_products),
            "forecast_points": len(forecasts),
            "recommendations": len(recommendations),
            "critical": critical,
            "high": high,
            "total_purchase_units": int(sum(r.purchase_quantity for r in recommendations)),
            "used_models": sorted(used_models),
            "fallback_products": fallback_count,
            "failed_products": failed_products,
            "failed_products_count": len(failed_products),
            "history_end": str(history_end),
            "nearest_peak": nearest_peak,
            "horizon": horizon,
            "safety_rate": settings.FORECAST_SAFETY_STOCK_RATE,
            "promo_periods": len(promo_periods),
            "promo_products": sum(
                1
                for product in products
                if any(
                    (not p.product_id or p.product_id == product.id)
                    and any(p.covers(ts.date()) for ts in forecast_dates)
                    for p in promo_periods
                )
            ),
        }
    )
    try:
        with transaction.atomic():
            Forecast.objects.bulk_create(forecasts, batch_size=1000)
            Recommendation.objects.bulk_create(recommendations, batch_size=500)
            run.status = ModelRun.Status.COMPLETED
            run.summary = summary
            run.save(update_fields=["status", "summary"])
    except Exception as exc:  # noqa: BLE001
        run.status = ModelRun.Status.FAILED
        run.error_message = f"{type(exc).__name__}: {exc}"
        run.summary = {"duration_seconds": round(duration, 2)}
        run.save(update_fields=["status", "error_message", "summary"])
        raise
    return run


def latest_run(kind: str):
    return ModelRun.objects.filter(kind=kind, status=ModelRun.Status.COMPLETED).first()


def cleanup_stuck_runs(max_age_minutes: int | None = None) -> list[int]:
    """Закрывает запуски, зависшие в статусе ``running`` дольше N минут.

    Такие записи остаются после перезапуска процесса или падения воркера и
    искажают аналитику (их видно как «выполняется», хотя расчёт давно прерван).
    Возвращает список идентификаторов закрытых запусков.
    """

    minutes = (
        int(max_age_minutes)
        if max_age_minutes is not None
        else int(getattr(settings, "FORECAST_STUCK_RUN_MINUTES", 180))
    )
    minutes = max(minutes, 1)
    cutoff = timezone.now() - timedelta(minutes=minutes)
    stale = ModelRun.objects.filter(
        status=ModelRun.Status.RUNNING, created_at__lt=cutoff
    )
    ids = list(stale.values_list("pk", flat=True))
    if ids:
        stale.update(
            status=ModelRun.Status.FAILED,
            error_message=(
                "Запуск автоматически закрыт как зависший: "
                f"не завершился за {minutes} мин."
            ),
        )
    return ids
