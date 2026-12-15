"""Прогнозные модели: SARIMAX и сезонная регрессия (fallback)."""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from django.conf import settings

from .features import holiday_feature_frame


@dataclass
class Prediction:
    mean: np.ndarray
    lower: np.ndarray
    upper: np.ndarray
    model_name: str
    fallback: bool = False
    details: dict = field(default_factory=dict)
    validation: pd.DataFrame | None = None


class SeasonalRegressionModel:
    """Регуляризованная лог-линейная регрессия с сезонными признаками.

    Используется как надёжный fallback, если SARIMAX не сошёлся.
    """

    name = "Сезонная регрессия (Fourier + праздничные лаги)"

    def __init__(self, alpha: float = 1e-3):
        self.alpha = alpha
        self.beta: np.ndarray | None = None
        self.q10 = 0.0
        self.q90 = 0.0
        self.sigma = 0.0
        self._columns: list[str] = []

    def fit(self, dates, y, holidays: list[dict], promo=None):
        X_frame = holiday_feature_frame(dates, holidays, include_promo=True, promo=promo)
        self._columns = list(X_frame.columns)
        X = X_frame.to_numpy(dtype=float)
        X = np.column_stack([np.ones(len(X)), X])
        y_log = np.log1p(np.asarray(y, dtype=float))

        penalty = np.eye(X.shape[1]) * self.alpha
        penalty[0, 0] = 0  # не штрафуем свободный член
        self.beta = np.linalg.solve(X.T @ X + penalty, X.T @ y_log)

        residuals = y_log - X @ self.beta
        self.q10, self.q90 = np.quantile(residuals, [0.10, 0.90])
        self.sigma = float(np.std(residuals))
        return self

    def predict(self, dates, holidays: list[dict], promo=None) -> Prediction:
        if self.beta is None:
            raise RuntimeError("Модель не обучена")
        X_frame = holiday_feature_frame(dates, holidays, include_promo=True, promo=promo)
        X_frame = X_frame.reindex(columns=self._columns, fill_value=0.0)
        X = np.column_stack([np.ones(len(X_frame)), X_frame.to_numpy(dtype=float)])
        pred_log = X @ self.beta
        # log1p-модель даёт медиану; сметеринг-поправка возвращает среднее.
        shift = 0.5 * self.sigma**2
        mean = np.expm1(pred_log + shift)
        lower = np.expm1(pred_log + self.q10)
        upper = np.expm1(pred_log + self.q90)
        mean = np.clip(mean, 0, None)
        lower = np.clip(lower, 0, None)
        upper = np.clip(upper, 0, None)
        return Prediction(
            mean=mean,
            lower=np.minimum(lower, mean),
            upper=np.maximum(upper, mean),
            model_name=self.name,
            details={"residual_sigma": round(self.sigma, 4), "alpha": self.alpha},
        )


class SarimaxModel:
    """SARIMAX(1,0,1)(1,0,1,7) с экзогенными сезонными признаками.

    Дневная сезонность дополнительно описывается дамми дня недели,
    годовая — рядами Фурье, праздничная — ramp-признаками.
    """

    name = "SARIMAX(1,0,1)(1,0,1,7) + экзогенные признаки"

    def __init__(self, order=(1, 0, 1), seasonal_order=(1, 0, 1, 7)):
        self.order = order
        self.seasonal_order = seasonal_order
        self.result = None
        self.q10 = 0.0
        self.q90 = 0.0
        self.sigma = 0.0
        self._columns: list[str] = []
        self._train_len = 0

    def fit(self, dates, y, holidays: list[dict], promo=None):
        from statsmodels.tsa.statespace.sarimax import SARIMAX

        X_frame = holiday_feature_frame(dates, holidays, include_promo=True, promo=promo)
        self._columns = list(X_frame.columns)
        X = X_frame.to_numpy(dtype=float)
        y_log = np.log1p(np.asarray(y, dtype=float))
        self._train_len = len(y_log)

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model = SARIMAX(
                y_log,
                exog=X,
                order=self.order,
                seasonal_order=self.seasonal_order,
                trend="c",
                enforce_stationarity=False,
                enforce_invertibility=False,
            )
            self.result = model.fit(disp=False, maxiter=120, low_memory=True)

        fitted = np.asarray(self.result.fittedvalues, dtype=float)
        residuals = y_log - fitted
        residuals = residuals[np.isfinite(residuals)]
        self.q10, self.q90 = np.quantile(residuals, [0.10, 0.90])
        self.sigma = float(np.std(residuals))
        return self

    def predict(self, dates, holidays: list[dict], promo=None) -> Prediction:
        if self.result is None:
            raise RuntimeError("Модель не обучена")
        dates = pd.DatetimeIndex(dates)
        X_frame = holiday_feature_frame(dates, holidays, include_promo=True, promo=promo)
        X_frame = X_frame.reindex(columns=self._columns, fill_value=0.0)
        X = X_frame.to_numpy(dtype=float)
        if len(X) == 0:
            empty = np.array([], dtype=float)
            return Prediction(empty, empty, empty, self.name)

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            forecast = self.result.get_forecast(steps=len(X), exog=X)
            pred_log = np.asarray(forecast.predicted_mean, dtype=float)
            conf = np.asarray(forecast.conf_int(alpha=0.2), dtype=float)

        mean = np.expm1(pred_log + 0.5 * self.sigma**2)
        interval_mode = getattr(settings, "FORECAST_INTERVAL_MODE", "empirical")
        model_interval_ok = conf.shape == (len(pred_log), 2) and np.isfinite(conf).all()
        if interval_mode != "empirical" and model_interval_ok:
            lower = np.expm1(conf[:, 0])
            upper = np.expm1(conf[:, 1])
        else:
            # Эмпирические квантили остатков калибруют ширину интервала
            # по фактическим ошибкам модели. Это устойчивее вырожденной
            # ковариационной матрицы SARIMAX и лучше соответствует coverage.
            lower = np.expm1(pred_log + self.q10)
            upper = np.expm1(pred_log + self.q90)
        mean = np.clip(mean, 0, None)
        lower = np.clip(lower, 0, None)
        upper = np.clip(upper, 0, None)
        mean = np.nan_to_num(mean, nan=0.0, posinf=0.0, neginf=0.0)
        lower = np.nan_to_num(lower, nan=0.0, posinf=0.0, neginf=0.0)
        upper = np.nan_to_num(upper, nan=0.0, posinf=0.0, neginf=0.0)
        return Prediction(
            mean=mean,
            lower=np.minimum(lower, mean),
            upper=np.maximum(upper, mean),
            model_name=self.name,
            details={
                "aic": round(float(self.result.aic), 2),
                "residual_sigma": round(self.sigma, 4),
                "order": str(self.order),
                "seasonal_order": str(self.seasonal_order),
                "interval_mode": (
                    "model" if interval_mode != "empirical" and model_interval_ok else "empirical"
                ),
            },
        )


@dataclass
class Calibration:
    """Поправки, оценённые на нескольких out-of-sample окнах обучения."""

    bias_factor: float = 1.0
    lower_factor: float = 1.0
    upper_factor: float = 1.0
    folds: int = 0
    samples: int = 0
    interval_scale: float = 0.0
    calibration_mape: float = 0.0
    bias_applied: bool = False
    interval_applied: bool = False
    validation: pd.DataFrame | None = field(default=None, repr=False)

    @property
    def applied(self) -> bool:
        return self.bias_applied or self.interval_applied

    def as_dict(self) -> dict:
        return {
            "applied": self.applied,
            "bias_factor": round(self.bias_factor, 4),
            "lower_factor": round(self.lower_factor, 4),
            "upper_factor": round(self.upper_factor, 4),
            "folds": self.folds,
            "samples": self.samples,
            "interval_scale": round(self.interval_scale, 4),
            "calibration_mape": round(self.calibration_mape, 2),
            "bias_applied": self.bias_applied,
            "interval_applied": self.interval_applied,
        }


def _predict_once(
    model_name: str,
    dates_train,
    y_train,
    dates_pred,
    holidays: list[dict],
    promo_train,
    promo_pred,
) -> Prediction:
    """Один прогон выбранной модели с гарантированным fallback."""

    if model_name in {"sarimax", "auto"}:
        try:
            model = SarimaxModel().fit(dates_train, y_train, holidays, promo=promo_train)
            return model.predict(dates_pred, holidays, promo=promo_pred)
        except Exception as exc:  # noqa: BLE001 - нужен гарантированный fallback
            regression = SeasonalRegressionModel().fit(
                dates_train, y_train, holidays, promo=promo_train
            )
            prediction = regression.predict(dates_pred, holidays, promo=promo_pred)
            prediction.fallback = True
            prediction.details["sarimax_error"] = f"{type(exc).__name__}: {exc}"
            return prediction

    model = SeasonalRegressionModel().fit(dates_train, y_train, holidays, promo=promo_train)
    return model.predict(dates_pred, holidays, promo=promo_pred)


def _calibration_windows(
    n: int,
    *,
    folds: int,
    window: int,
    step: int,
    min_train: int,
) -> list[tuple[int, int]]:
    """Возвращает пары (start, end) валидационных окон внутри истории.

    Окна идут от конца ряда назад с шагом ``step``. Каждое окно проверяется
    моделью, обученной только на данных до его начала, поэтому остатки
    получаются честно out-of-sample и покрывают разные сезоны.
    """

    windows: list[tuple[int, int]] = []
    for index in range(max(folds, 0)):
        end = n - index * step
        start = end - window
        if start < min_train or end <= start:
            continue
        windows.append((start, end))
    return windows


def _calibrate(
    dates_train,
    y_train,
    holidays: list[dict],
    model_name: str,
    promo_train,
    *,
    calibrate_intervals: bool,
    correct_bias: bool,
    validation_folds: int | None = None,
) -> Calibration | None:
    """Оценивает смещение и ширину интервала по нескольким окнам истории.

    Для каждого окна модель обучается на всём прошлом до его начала и
    прогнозирует окно. Остатки объединяются. Ширина интервала берётся как
    конформный квантиль абсолютных относительных ошибок, поэтому она
    отражает реальную ошибку вне обучения, а не подгонку на трейне.

    Поправка смещения применяется только при устойчивом занижении: все окна
    должны показывать отношение факт/прогноз больше 1. Это осознанно
    асимметричное правило — уменьшать прогноз из-за шумной калибровки опасно
    для запасов.
    """

    y = np.asarray(y_train, dtype=float)
    n = y.size
    if n <= 0:
        return None

    folds = int(getattr(settings, "FORECAST_CALIBRATION_FOLDS", 2))
    validation_folds = int(validation_folds or folds)
    window = int(getattr(settings, "FORECAST_CALIBRATION_WINDOW_DAYS", 60))
    step = int(getattr(settings, "FORECAST_CALIBRATION_STEP_DAYS", 120))
    min_train = int(getattr(settings, "FORECAST_CALIBRATION_MIN_TRAIN_DAYS", 120))
    all_windows = _calibration_windows(
        n,
        folds=max(folds, validation_folds),
        window=window,
        step=step,
        min_train=min_train,
    )
    windows = all_windows[:folds]
    extra_windows = all_windows[folds:]
    if not windows:
        return None

    dates = pd.DatetimeIndex(dates_train)
    actuals: list[np.ndarray] = []
    predictions: list[np.ndarray] = []
    date_chunks: list[np.ndarray] = []
    ratios: list[float] = []
    validation_actuals: list[np.ndarray] = []
    validation_predictions: list[np.ndarray] = []
    validation_dates: list[np.ndarray] = []

    def _predict_window(start: int, end: int):
        promo_fit = promo_train[:start] if promo_train is not None else None
        promo_valid = promo_train[start:end] if promo_train is not None else None
        try:
            fold_prediction = _predict_once(
                model_name,
                dates[:start],
                y[:start],
                dates[start:end],
                holidays,
                promo_fit,
                promo_valid,
            )
        except Exception:  # noqa: BLE001 - калибровка не должна ронять прогноз
            return None
        predicted = np.maximum(np.asarray(fold_prediction.mean, dtype=float), 0.0)
        actual = y[start:end]
        if actual.size != predicted.size or not np.isfinite(predicted).all():
            return None
        if float(predicted.sum()) <= 0:
            return None
        return actual, predicted, dates[start:end].to_numpy()

    for start, end in windows:
        result = _predict_window(start, end)
        if result is None:
            continue
        actual, predicted, date_chunk = result
        actuals.append(actual)
        predictions.append(predicted)
        date_chunks.append(date_chunk)
        ratios.append(float(actual.sum() / predicted.sum()))
        validation_actuals.append(actual)
        validation_predictions.append(predicted)
        validation_dates.append(date_chunk)

    if not actuals:
        return None

    # Дополнительные окна нужны только для устойчивого выбора порогов:
    # они расширяют покрытие сезонов внутри обучения и не меняют
    # калибровку интервалов и поправку смещения.
    for start, end in extra_windows:
        result = _predict_window(start, end)
        if result is None:
            continue
        actual, predicted, date_chunk = result
        validation_actuals.append(actual)
        validation_predictions.append(predicted)
        validation_dates.append(date_chunk)

    actual = np.concatenate(actuals)
    predicted = np.concatenate(predictions)
    calibration = Calibration(folds=len(actuals), samples=int(actual.size))

    if correct_bias and ratios and all(ratio > 1.02 for ratio in ratios):
        clip = float(getattr(settings, "FORECAST_BIAS_CLIP", 0.15))
        pooled = float(actual.sum() / predicted.sum())
        if np.isfinite(pooled):
            calibration.bias_factor = float(np.clip(pooled, 1.0, 1.0 + clip))
            calibration.bias_applied = calibration.bias_factor > 1.0 + 1e-9

    corrected = predicted * calibration.bias_factor
    calibration.validation = pd.DataFrame(
        {
            "date": pd.to_datetime(np.concatenate(validation_dates)),
            "actual": np.concatenate(validation_actuals),
            "predicted": np.concatenate(validation_predictions)
            * calibration.bias_factor,
        }
    )

    if calibrate_intervals:
        mask = corrected > 1e-6
        if int(mask.sum()) >= 10:
            relative = (actual[mask] - corrected[mask]) / corrected[mask]
            level = float(getattr(settings, "FORECAST_INTERVAL_QUANTILE", 0.90))
            level = min(max(level, 0.50), 0.99)
            scale = float(np.quantile(np.abs(relative), level))
            scale = float(np.clip(scale, 0.02, 0.98))
            calibration.interval_scale = scale
            calibration.lower_factor = 1.0 - scale
            calibration.upper_factor = 1.0 + scale
            calibration.interval_applied = True

    positive = actual > 0
    if positive.any():
        calibration.calibration_mape = float(
            np.mean(np.abs(actual[positive] - predicted[positive]) / actual[positive])
            * 100
        )
    return calibration


def _apply_calibration(prediction: Prediction, calibration: Calibration) -> None:
    """Применяет поправки смещения и интервала к точечному прогнозу."""

    mean = np.clip(np.asarray(prediction.mean, dtype=float) * calibration.bias_factor, 0, None)
    lower = np.clip(mean * calibration.lower_factor, 0, None)
    upper = np.clip(mean * calibration.upper_factor, 0, None)
    prediction.mean = mean
    prediction.lower = np.minimum(lower, mean)
    prediction.upper = np.maximum(upper, mean)


def fit_predict(
    dates_train,
    y_train,
    dates_pred,
    holidays: list[dict],
    *,
    model_name: str = "sarimax",
    promo_train=None,
    promo_pred=None,
    calibration: bool | None = None,
    bias_correction: bool | None = None,
    validation_folds: int | None = None,
) -> Prediction:
    """Обучает выбранную модель и калибрует интервалы/смещение.

    При ошибке SARIMAX автоматически переходит на сезонную регрессию.
    Поправки оцениваются на нескольких out-of-sample окнах истории,
    а не на остатках обучения, поэтому интервалы не занижены.
    """

    if calibration is None:
        calibration = bool(getattr(settings, "FORECAST_CALIBRATION_ENABLED", True))
    if bias_correction is None:
        bias_correction = bool(getattr(settings, "FORECAST_BIAS_CORRECTION", True))

    dates_train = pd.DatetimeIndex(dates_train)
    dates_pred = pd.DatetimeIndex(dates_pred)
    y_train = np.asarray(y_train, dtype=float)

    adjustments: Calibration | None = None
    if calibration or bias_correction:
        adjustments = _calibrate(
            dates_train,
            y_train,
            holidays,
            model_name,
            promo_train,
            calibrate_intervals=calibration,
            correct_bias=bias_correction,
            validation_folds=validation_folds,
        )

    prediction = _predict_once(
        model_name,
        dates_train,
        y_train,
        dates_pred,
        holidays,
        promo_train,
        promo_pred,
    )
    if adjustments is not None:
        _apply_calibration(prediction, adjustments)
        prediction.details["calibration"] = adjustments.as_dict()
        prediction.validation = adjustments.validation
    else:
        prediction.details["calibration"] = {"applied": False}
    return prediction
