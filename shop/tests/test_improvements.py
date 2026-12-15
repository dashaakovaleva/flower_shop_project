"""Тесты новых возможностей: метрики, walk-forward, экспорт, фоновые задания."""

from datetime import timedelta
from decimal import Decimal
from unittest import mock

import numpy as np
import pandas as pd
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from shop.forecasting.backends import Prediction
from shop.forecasting.metrics import cost_threshold_analysis
from shop.forecasting.service import cleanup_stuck_runs, run_operational_forecast
from shop.forecasting.validation import _fold_ranges, seasonal_naive_predict
from shop.jobs import execute_job
from shop.models import (
    Category,
    Forecast,
    ModelRun,
    Product,
    PromoPeriod,
    Recommendation,
    SalesRecord,
    Supplier,
    TrainingJob,
    User,
    WriteOff,
)


class CostThresholdTests(SimpleTestCase):
    def test_analysis_returns_optimal_threshold(self):
        rng = np.random.default_rng(42)
        actual = rng.integers(1, 40, 200).astype(float)
        frame = pd.DataFrame(
            {
                "product_id": 1,
                "actual": actual,
                "predicted": actual + rng.normal(0, 3, 200),
                "is_peak": False,
            }
        )
        train = pd.DataFrame(
            {"product_id": [1] * 100, "quantity": rng.integers(1, 40, 100)}
        )
        analysis = cost_threshold_analysis(
            frame, train, cost_fp=1, cost_fn=5, step=0.1
        )
        self.assertTrue(analysis["available"])
        self.assertGreater(len(analysis["points"]), 5)
        self.assertIsNotNone(analysis["optimal"])
        self.assertGreaterEqual(analysis["optimal"]["cost"], 0)
        self.assertEqual(analysis["cost_fn"], 5)

    def test_empty_frame_is_handled(self):
        analysis = cost_threshold_analysis(pd.DataFrame(), [1, 2, 3])
        self.assertFalse(analysis["available"])


class ValidationHelperTests(SimpleTestCase):
    def test_seasonal_naive_repeats_last_week(self):
        history = [1, 2, 3, 4, 5, 6, 7, 8]
        result = seasonal_naive_predict(history, 5)
        self.assertEqual(len(result), 5)
        self.assertEqual(result[0], 2)  # начало последней недели истории
        self.assertEqual(result.tolist(), [2, 3, 4, 5, 6])

    def test_fold_ranges_split_into_windows(self):
        dates = pd.date_range("2026-01-01", periods=10).tolist()
        folds = _fold_ranges(dates, 4)
        self.assertEqual(len(folds), 2)
        self.assertEqual(folds[0][0], pd.Timestamp("2026-01-01"))
        self.assertEqual(folds[0][1], pd.Timestamp("2026-01-04"))


class PromoAndWriteOffModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.category = Category.objects.create(name="Цветы", slug="flowers")
        cls.supplier = Supplier.objects.create(name="Поставщик", lead_time_days=3)
        cls.product = Product.objects.create(
            category=cls.category,
            supplier=cls.supplier,
            name="Роза",
            sku="ROSE-1",
            price=Decimal("300"),
            cost_price=Decimal("150"),
            stock_quantity=5,
        )

    def test_promo_period_covers_dates(self):
        promo = PromoPeriod.objects.create(
            name="8 марта",
            start_date=timezone.localdate(),
            end_date=timezone.localdate() + timedelta(days=3),
            uplift_percent=Decimal("25"),
        )
        self.assertTrue(promo.covers(timezone.localdate()))
        self.assertFalse(promo.covers(timezone.localdate() + timedelta(days=10)))

    def test_product_supplier_lead_time(self):
        self.assertEqual(self.product.supplier.lead_time_days, 3)

    def test_write_off_value(self):
        write_off = WriteOff.objects.create(
            product=self.product, quantity=4, reason=WriteOff.Reason.EXPIRED
        )
        self.assertIn("4", str(write_off))


class WriteOffApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user(
            username="writeoff_manager", password="pass12345", role=User.Role.MANAGER
        )
        category = Category.objects.create(name="Списания", slug="writeoffs")
        cls.product = Product.objects.create(
            category=category,
            name="Хризантема",
            sku="CHR-1",
            price=Decimal("200"),
            cost_price=Decimal("100"),
            stock_quantity=10,
        )

    def setUp(self):
        self.client.login(username="writeoff_manager", password="pass12345")

    def test_api_write_off_and_return_adjust_stock(self):
        response = self.client.post(
            "/api/write-offs/",
            data={"product": self.product.pk, "quantity": 3, "reason": "expired"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        write_off_id = response.json()["id"]
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 7)

        response = self.client.post(
            "/api/write-offs/",
            data={"product": self.product.pk, "quantity": 2, "reason": "return"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 9)

        response = self.client.delete(f"/api/write-offs/{write_off_id}/")
        self.assertEqual(response.status_code, 204)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 12)


class ExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user(
            username="export_manager", password="pass12345", role=User.Role.MANAGER
        )
        category = Category.objects.create(name="Экспорт", slug="export")
        cls.product = Product.objects.create(
            category=category,
            name="Тюльпан",
            sku="TUL-1",
            price=Decimal("100"),
            cost_price=Decimal("50"),
        )
        cls.model_run = ModelRun.objects.create(
            kind=ModelRun.Kind.OPERATIONAL,
            model_name="test",
            status=ModelRun.Status.COMPLETED,
            horizon_days=7,
        )
        Forecast.objects.create(
            run=cls.model_run,
            product=cls.product,
            date=timezone.localdate() + timedelta(days=1),
            predicted_quantity=10,
            lower_bound=8,
            upper_bound=12,
        )
        Recommendation.objects.create(
            run=cls.model_run,
            product=cls.product,
            forecast_demand=10,
            current_stock=2,
            safety_stock=2,
            required_stock=12,
            purchase_quantity=10,
            priority=Recommendation.Priority.HIGH,
        )

    def setUp(self):
        self.client.login(username="export_manager", password="pass12345")

    def test_forecast_csv_export(self):
        response = self.client.get(reverse("forecast_export_csv"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        content = response.content.decode("utf-8")
        self.assertIn("Тюльпан", content)
        self.assertTrue(content.startswith("\ufeff"))

    def test_purchases_csv_export(self):
        response = self.client.get(reverse("purchases_export_csv"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("Закупить", response.content.decode("utf-8"))

    def test_analytics_csv_export(self):
        response = self.client.get(reverse("analytics_export_csv"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("Блок", response.content.decode("utf-8"))


class TrainingJobTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="job_manager", password="pass12345", role=User.Role.MANAGER
        )

    def test_job_execution_stores_run(self):
        job = TrainingJob.objects.create(kind=TrainingJob.Kind.BACKTEST)
        fake_run = ModelRun.objects.create(
            kind=ModelRun.Kind.BACKTEST, model_name="fake", status=ModelRun.Status.COMPLETED
        )

        with mock.patch.dict(
            "shop.jobs.HANDLERS",
            {TrainingJob.Kind.BACKTEST: lambda params: fake_run},
        ):
            executed = execute_job(job.pk)

        self.assertEqual(executed.status, TrainingJob.Status.COMPLETED)
        self.assertEqual(executed.run_id, fake_run.pk)
        self.assertIsNotNone(executed.finished_at)

    def test_failed_job_records_error(self):
        job = TrainingJob.objects.create(kind=TrainingJob.Kind.FORECAST)

        def broken(params):
            raise RuntimeError("boom")

        with mock.patch.dict(
            "shop.jobs.HANDLERS", {TrainingJob.Kind.FORECAST: broken}
        ):
            executed = execute_job(job.pk)

        self.assertEqual(executed.status, TrainingJob.Status.FAILED)
        self.assertIn("boom", executed.error_message)

    def test_job_status_endpoint(self):
        job = TrainingJob.objects.create(kind=TrainingJob.Kind.BACKTEST)
        self.client.login(username="job_manager", password="pass12345")
        response = self.client.get(reverse("job_status", args=[job.pk]))
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], TrainingJob.Status.QUEUED)
        self.assertFalse(payload["is_finished"])


@override_settings(FORECAST_ASYNC_JOBS=False)
class OperationalForecastPromoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.category = Category.objects.create(name="Сезон", slug="season")
        cls.supplier = Supplier.objects.create(name="Лидер", lead_time_days=3)
        cls.product = Product.objects.create(
            category=cls.category,
            supplier=cls.supplier,
            name="Пион",
            sku="PEONY-1",
            price=Decimal("400"),
            cost_price=Decimal("200"),
            stock_quantity=0,
            is_active=True,
        )
        today = timezone.localdate()
        records = [
            SalesRecord(
                product=cls.product,
                date=today - timedelta(days=offset),
                quantity=5,
                revenue=Decimal("2000"),
                dataset=SalesRecord.Dataset.TRAIN,
            )
            for offset in range(1, 61)
        ]
        SalesRecord.objects.bulk_create(records)
        PromoPeriod.objects.create(
            name="Весенняя акция",
            product=cls.product,
            start_date=today,
            end_date=today + timedelta(days=10),
            uplift_percent=Decimal("30"),
        )

    def test_promo_and_lead_time_are_used(self):
        captured = {}

        def fake_fit_predict(dates, y, forecast_dates, holidays, **kwargs):
            captured["promo_pred"] = kwargs.get("promo_pred")
            captured["forecast_dates"] = list(forecast_dates)
            length = len(forecast_dates)
            mean = np.full(length, 10.0)
            return Prediction(
                mean=mean,
                lower=mean - 2,
                upper=mean + 2,
                model_name="mock",
                fallback=False,
            )

        with mock.patch(
            "shop.forecasting.service.fit_predict", side_effect=fake_fit_predict
        ):
            run = run_operational_forecast(horizon=7)

        self.assertGreater(np.sum(captured["promo_pred"]), 0)
        # Признак акции бинарный, как и при обучении (а не доля uplift).
        self.assertTrue(set(np.unique(captured["promo_pred"])) <= {0.0, 1.0})
        # Первый день прогноза — следующий после последней даты истории.
        self.assertEqual(
            captured["forecast_dates"][0].date(), timezone.localdate()
        )
        recommendation = run.recommendations.get(product=self.product)
        self.assertIn("Срок поставки", recommendation.reason)
        self.assertIn("акция", recommendation.reason.lower())
        self.assertGreater(recommendation.required_stock, recommendation.forecast_demand)


class StuckRunCleanupTests(TestCase):
    def test_old_running_run_is_closed(self):
        stale = ModelRun.objects.create(
            kind=ModelRun.Kind.BACKTEST, model_name="stale"
        )
        fresh = ModelRun.objects.create(
            kind=ModelRun.Kind.BACKTEST, model_name="fresh"
        )
        ModelRun.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(hours=5),
            status=ModelRun.Status.RUNNING,
        )

        closed = cleanup_stuck_runs(max_age_minutes=60)

        self.assertIn(stale.pk, closed)
        stale.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual(stale.status, ModelRun.Status.FAILED)
        self.assertIn("зависш", stale.error_message.lower())
        self.assertEqual(fresh.status, ModelRun.Status.RUNNING)

