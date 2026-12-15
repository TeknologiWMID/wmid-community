from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('directory', '0018_pendaftaran_tertunda'),
    ]

    operations = [
        migrations.CreateModel(
            name='KodeMasuk',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kode_hash', models.CharField(max_length=64)),
                ('dibuat', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('salah', models.PositiveSmallIntegerField(default=0)),
                ('dipakai', models.DateTimeField(blank=True, null=True)),
                ('member', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                             related_name='kode_masuk', to='directory.member')),
            ],
            options={
                'ordering': ['-dibuat'],
            },
        ),
    ]
