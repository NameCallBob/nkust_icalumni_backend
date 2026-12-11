"""
清理過期的監控日誌。

用法:
    python manage.py cleanup_logs [--days N]

建議以 cron 每日執行（每天 03:00）:
    0 3 * * * cd /home/nkustic/alumni/IC_alumni && venv-alumni/bin/python manage.py cleanup_logs >> log/cleanup.log 2>&1
"""
from django.conf import settings
from django.core.management.base import BaseCommand

from apps.record.func import cleanup_old_logs


class Command(BaseCommand):
    help = '清理過期的監控日誌（RequestLog、QueryLog、已處理 ErrorLog 等）'

    def add_arguments(self, parser):
        parser.add_argument(
            '--days',
            type=int,
            default=settings.MONITORING.get('LOG_RETENTION_DAYS', 30),
            help='保留天數（預設取 settings.MONITORING["LOG_RETENTION_DAYS"]）',
        )

    def handle(self, *args, **options):
        days = options['days']
        if days < 1:
            self.stderr.write('--days 必須為正整數')
            return
        result = cleanup_old_logs(days=days)
        self.stdout.write(self.style.SUCCESS(f'已清理 {days} 天前的日誌: {result}'))
