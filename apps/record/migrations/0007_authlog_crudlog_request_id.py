from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('record', '0006_contactmessage'),
    ]

    operations = [
        migrations.AddField(
            model_name='crudlog',
            name='request_id',
            field=models.CharField(blank=True, help_text='關聯的請求ID（由 middleware 產生）', max_length=64, null=True),
        ),
        migrations.CreateModel(
            name='AuthLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('event', models.CharField(help_text='事件類型，例如 login_success/login_failed/logout', max_length=50)),
                ('email_attempted', models.CharField(blank=True, help_text='嘗試使用的 email', max_length=254, null=True)),
                ('ip_address', models.GenericIPAddressField(blank=True, help_text='來源IP', null=True)),
                ('user_agent', models.TextField(blank=True, help_text='用戶代理字符串', null=True)),
                ('timestamp', models.DateTimeField(auto_now_add=True, help_text='事件時間')),
                ('detail', models.JSONField(blank=True, help_text='事件細節', null=True)),
                ('user', models.ForeignKey(blank=True, help_text='相關使用者', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='auth_logs', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'auth_logs',
                'indexes': [
                    models.Index(fields=['event'], name='auth_logs_event_idx'),
                    models.Index(fields=['timestamp'], name='auth_logs_timestamp_idx'),
                    models.Index(fields=['ip_address'], name='auth_logs_ip_idx'),
                ],
            },
        ),
    ]
