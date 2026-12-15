"""Закрывает зависшие запуски модели, оставшиеся в статусе «выполняется»."""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from shop.forecasting.service import cleanup_stuck_runs
from shop.models import ModelRun


class Command(BaseCommand):
    help = "Помечает зависшие запуски модели как неуспешные"

    def add_arguments(self, parser):
        parser.add_argument(
            "--minutes",
            type=int,
            default=None,
            help="Возраст запуска в минутах, после которого он считается зависшим",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Только показать список, ничего не менять",
        )

    def handle(self, *args, **options):
        minutes = options.get("minutes")
        if options.get("dry_run"):
            limit = minutes or int(getattr(settings, "FORECAST_STUCK_RUN_MINUTES", 180))
            cutoff = timezone.now() - timedelta(minutes=max(limit, 1))
            ids = list(
                ModelRun.objects.filter(
                    status=ModelRun.Status.RUNNING, created_at__lt=cutoff
                ).values_list("pk", flat=True)
            )
            if ids:
                self.stdout.write(f"Зависшие запуски: {ids}")
            else:
                self.stdout.write("Зависших запусков нет.")
            return

        ids = cleanup_stuck_runs(minutes)
        if ids:
            self.stdout.write(
                self.style.SUCCESS(f"Закрыто зависших запусков: {len(ids)} — {ids}")
            )
        else:
            self.stdout.write(self.style.SUCCESS("Зависших запусков нет."))
