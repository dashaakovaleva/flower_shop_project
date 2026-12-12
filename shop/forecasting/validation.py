"""Walk-forward проверка модели и сравнение с сезонным наивным baseline."""

from __future__ import annotations

import time

import numpy as np
import pandas as pd
from django.conf import settings

from shop.models import ModelRun, SalesRecord

from .backends import fit_predict
from .metrics import regression_metrics, segment_metrics
from .service import (
    MIN_HISTORY_DAYS,
    _load_sales,
    _model_label,
    _to_builtin,
    holiday_definitions,
)


def seasonal_naive_predict(
    history,
    horizon: int,
    dates_train=None,
    dates_pred=None,
) -> np.ndarray:
    """Сезонный baseline «как в этот же день недели год назад».

    Для длинного окна повторение последней недели размножает попавший в неё
    праздник на все 90 дней и даёт нереалистично завышенную ошибку. Годовая
    сезонность честнее: прогноз берётся с той же недели прошлого года.
    Если даты не переданы, сохраняется простое повторение последней недели.
    """

    values = np.asarray(history, dtype=float)
    if values.size == 0 or horizon <= 0:
        return np.zeros(max(horizon, 0), dtype=float)

    if dates_train is not None and dates_pred is not None:
        series = pd.Series(
            values, index=pd.DatetimeIndex(dates_train, name="date")
        ).sort_index()
        series = series[~series.index.duplicated(keep="last")]
        fallback = float(np.median(values[-28:]))
        result: list[float] = []
        for current in pd.DatetimeIndex(dates_pred)[:horizon]:
            target = current - pd.Timedelta(days=365)
            target -= pd.Timedelta(days=target.weekday() - current.weekday())
            if target in series.index:
                result.append(float(series.loc[target]))
            else:
                prior = series[series.index <= current]
                result.append(
                    float(prior.tail(28).median()) if len(prior) else fallback
                )
        return np.asarray(result, dtype=float)

    pattern = values[-7:] if values.size >= 7 else values
    return np.resize(pattern, horizon).astype(float)


def _fold_ranges(dates: list, horizon: int) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    unique_dates = sorted({pd.Timestamp(item) for item in dates})
    folds: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    cursor = 0
    while cursor + horizon <= len(unique_dates):
        folds.append((unique_dates[cursor], unique_dates[cursor + horizon - 1]))
        cursor += horizon
    return folds


def run_walk_forward(
    model_name: str | None = None,
    *,
    folds: int | None = None,
    horizon: int | None = None,
) -> ModelRun:
    """Скользящая проверка: обучение на всём прошлом, тест на следующем окне."""

    model_name = model_name or getattr(settings, "FORECAST_MODEL", "sarimax")
    folds = folds or int(getattr(settings, "FORECAST_WALK_FORWARD_FOLDS", 3))
    horizon = horizon or int(getattr(settings, "FORECAST_WALK_FORWARD_HORIZON", 90))

    train = _load_sales(SalesRecord.Dataset.TRAIN)
    holdout = _load_sales(SalesRecord.Dataset.HOLDOUT)
    if train.empty or holdout.empty:
        raise RuntimeError(
            "Нет данных для walk-forward. Выполните: python manage.py generate_sales"
        )

    history = pd.concat([train, holdout], ignore_index=True)
    history = history.drop_duplicates(subset=["product_id", "date"], keep="last")
    history = history.sort_values(["product_id", "date"]).reset_index(drop=True)
    holdout_dates = sorted(holdout["date"].dt.normalize().unique().tolist())
    all_folds = _fold_ranges(holdout_dates, horizon)
    # Для оценки текущего качества берём последние фолды, а не самые ранние.
    selected_folds = all_folds[-folds:]
    if not selected_folds:
        raise RuntimeError("Недостаточно дат отложенного года для walk-forward.")

    start_time = time.perf_counter()
    run = ModelRun.objects.create(
        kind=ModelRun.Kind.WALK_FORWARD,
        model_name=_model_label(model_name),
        status=ModelRun.Status.RUNNING,
        train_start=train["date"].min().date(),
        train_end=train["date"].max().date(),
        test_start=selected_folds[0][0].date(),
        test_end=selected_folds[-1][1].date(),
        horizon_days=horizon,
        params={
            "requested_model": model_name,
            "folds": len(selected_folds),
            "fold_horizon": horizon,
            "interval_mode": getattr(settings, "FORECAST_INTERVAL_MODE", "empirical"),
        },
    )

    holidays = holiday_definitions()
    fold_summaries: list[dict] = []
    sarimax_rows: list[pd.DataFrame] = []
    naive_rows: list[pd.DataFrame] = []

    try:
        for index, (test_start, test_end) in enumerate(selected_folds, start=1):
            fold_train = history[history["date"] < test_start]
            fold_test = history[
                (history["date"] >= test_start) & (history["date"] <= test_end)
            ]
            product_ids = sorted(fold_test["product_id"].unique().tolist())
            fold_sarimax: list[pd.DataFrame] = []
            fold_naive: list[pd.DataFrame] = []

            for product_id in product_ids:
                train_group = fold_train[fold_train["product_id"] == product_id].sort_values(
                    "date"
                )
                test_group = fold_test[fold_test["product_id"] == product_id].sort_values(
                    "date"
                )
                if (
                    train_group.empty
                    or test_group.empty
                    or len(train_group) < MIN_HISTORY_DAYS
                ):
                    continue

                prediction = fit_predict(
                    pd.DatetimeIndex(train_group["date"]),
                    train_group["quantity"].to_numpy(dtype=float),
                    pd.DatetimeIndex(test_group["date"]),
                    holidays,
                    model_name=model_name,
                    promo_train=train_group["promo"].astype(float).to_numpy(),
                    promo_pred=test_group["promo"].astype(float).to_numpy(),
                )
                actual = test_group["quantity"].to_numpy(dtype=float)
                frame = pd.DataFrame(
                    {
                        "product_id": int(product_id),
                        "date": test_group["date"].to_numpy(),
                        "actual": actual,
                        "predicted": prediction.mean,
                        "lower": prediction.lower,
                        "upper": prediction.upper,
                        "is_peak": test_group["is_peak"].astype(bool).to_numpy(),
                    }
                )
                fold_sarimax.append(frame)
                naive = seasonal_naive_predict(
                    train_group["quantity"].to_numpy(dtype=float),
                    len(test_group),
                    dates_train=train_group["date"],
                    dates_pred=test_group["date"],
                )
                fold_naive.append(
                    frame.assign(predicted=naive, lower=naive, upper=naive)
                )

            if not fold_sarimax:
                continue

            sarimax_frame = pd.concat(fold_sarimax, ignore_index=True)
            naive_frame = pd.concat(fold_naive, ignore_index=True)
            sarimax_rows.append(sarimax_frame)
            naive_rows.append(naive_frame)
            sarimax_metrics = regression_metrics(
                sarimax_frame["actual"],
                sarimax_frame["predicted"],
                sarimax_frame["lower"],
                sarimax_frame["upper"],
            )
            naive_metrics = regression_metrics(
                naive_frame["actual"], naive_frame["predicted"]
            )
            fold_summaries.append(
                {
                    "fold": index,
                    "test_start": test_start.date().isoformat(),
                    "test_end": test_end.date().isoformat(),
                    "products": int(sarimax_frame["product_id"].nunique()),
                    "sarimax": sarimax_metrics,
                    "naive": naive_metrics,
                    "mape_improvement_pct": round(
                        (
                            (naive_metrics["mape"] - sarimax_metrics["mape"])
                            / naive_metrics["mape"]
                            * 100
                        )
                        if naive_metrics["mape"]
                        else 0.0,
                        2,
                    ),
                }
            )

        if not sarimax_rows:
            raise RuntimeError("Не удалось построить ни одного walk-forward фолда.")

        sarimax_all = pd.concat(sarimax_rows, ignore_index=True)
        naive_all = pd.concat(naive_rows, ignore_index=True)
        sarimax_metrics = segment_metrics(sarimax_all)
        naive_metrics = regression_metrics(naive_all["actual"], naive_all["predicted"])
        sarimax_all_metrics = regression_metrics(
            sarimax_all["actual"],
            sarimax_all["predicted"],
            sarimax_all["lower"],
            sarimax_all["upper"],
        )

        duration = time.perf_counter() - start_time
        summary = {
            "duration_seconds": round(duration, 2),
            "method": "walk-forward",
            "folds": len(fold_summaries),
            "fold_horizon": horizon,
            "fold_results": fold_summaries,
            "aggregate": {
                "sarimax": sarimax_all_metrics,
                "naive": naive_metrics,
                "mape_improvement_pct": round(
                    (
                        (naive_metrics["mape"] - sarimax_all_metrics["mape"])
                        / naive_metrics["mape"]
                        * 100
                    )
                    if naive_metrics["mape"]
                    else 0.0,
                    2,
                ),
            },
            "segment_metrics": {item["segment"]: item for item in sarimax_metrics},
            "interval_mode": getattr(settings, "FORECAST_INTERVAL_MODE", "empirical"),
            "requested_model": model_name,
        }

        run.status = ModelRun.Status.COMPLETED
        run.summary = _to_builtin(summary)
        run.save(update_fields=["status", "summary"])
        return run
    except Exception as exc:
        run.status = ModelRun.Status.FAILED
        run.error_message = f"{type(exc).__name__}: {exc}"
        run.save(update_fields=["status", "error_message"])
        raise
