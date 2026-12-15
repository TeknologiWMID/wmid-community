from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('directory', '0016_log_aktivitas'),
    ]

    operations = [
        migrations.CreateModel(
            name='TokenResetSandi',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('token_hash', models.CharField(max_length=64, unique=True)),
                ('dibuat', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('dipakai', models.DateTimeField(blank=True, null=True)),
                ('member', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                             related_name='token_reset_sandi', to='directory.member')),
            ],
            options={
                'ordering': ['-dibuat'],
            },
        ),
    ]
