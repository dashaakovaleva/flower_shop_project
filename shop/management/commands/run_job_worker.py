"""Воркер фоновых заданий: разбирает очередь TrainingJob."""

import time

from django.core.management.base import BaseCommand

from shop.jobs import process_queue


class Command(BaseCommand):
    help = "Обрабатывает очередь заданий на обучение (production-воркер)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="Обработать очередь один раз и выйти (удобно для cron).",
        )
        parser.add_argument(
            "--sleep",
            type=int,
            default=10,
            help="Пауза между проверками очереди, секунд.",
        )

    def handle(self, *args, **options):
        if options["once"]:
            processed = process_queue()
            self.stdout.write(self.style.SUCCESS(f"Обработано заданий: {processed}"))
            return

        self.stdout.write("Воркер запущен. Ctrl+C для остановки.")
        try:
            while True:
                processed = process_queue()
                if processed:
                    self.stdout.write(self.style.SUCCESS(f"Обработано заданий: {processed}"))
                time.sleep(options["sleep"])
        except KeyboardInterrupt:
            self.stdout.write("Воркер остановлен.")
