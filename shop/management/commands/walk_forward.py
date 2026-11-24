"""Walk-forward проверка модели и сравнение с сезонным наивным baseline."""

from django.core.management.base import BaseCommand

from shop.forecasting.validation import run_walk_forward


class Command(BaseCommand):
    help = "Скользящая проверка модели (walk-forward) и сравнение с baseline"

    def add_arguments(self, parser):
        parser.add_argument(
            "--model",
            default="sarimax",
            choices=["sarimax", "regression", "auto"],
            help="Прогнозная модель",
        )
        parser.add_argument("--folds", type=int, default=None, help="Количество фолдов")
        parser.add_argument(
            "--horizon", type=int, default=None, help="Длина тестового окна, дней"
        )

    def handle(self, *args, **options):
        self.stdout.write("Walk-forward проверка… Это может занять несколько минут.")
        run = run_walk_forward(
            model_name=options["model"],
            folds=options["folds"],
            horizon=options["horizon"],
        )
        summary = run.summary or {}
        self.stdout.write(self.style.SUCCESS(f"Запуск #{run.pk} завершён."))
        self.stdout.write(
            f"Фолдов: {summary.get('folds')} · окно {summary.get('fold_horizon')} дн. · "
            f"интервалы: {summary.get('interval_mode')} · "
            f"{summary.get('duration_seconds')} с."
        )
        self.stdout.write("")
        self.stdout.write("Фолд | Период | SARIMAX MAPE | Naive MAPE | Улучшение")
        for fold in summary.get("fold_results", []):
            self.stdout.write(
                f"  {fold['fold']:>2} | {fold['test_start']}–{fold['test_end']} | "
                f"{fold['sarimax']['mape']:>10.2f}% | "
                f"{fold['naive']['mape']:>9.2f}% | "
                f"{fold['mape_improvement_pct']:>+8.2f}%"
            )
        aggregate = summary.get("aggregate", {})
        if aggregate:
            sarimax = aggregate.get("sarimax", {})
            naive = aggregate.get("naive", {})
            self.stdout.write("")
            self.stdout.write(
                f"Итого: SARIMAX MAPE={sarimax.get('mape')}%, "
                f"coverage={sarimax.get('coverage_pct')}%; "
                f"naive MAPE={naive.get('mape')}%; "
                f"улучшение={aggregate.get('mape_improvement_pct')}%"
            )
