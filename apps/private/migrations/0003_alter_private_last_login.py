from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('Private', '0002_alter_private_is_active'),
    ]

    operations = [
        migrations.AlterField(
            model_name='private',
            name='last_login',
            field=models.DateTimeField(blank=True, null=True, verbose_name='last login'),
        ),
    ]
