from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('directory', '0017_token_reset_sandi'),
    ]

    operations = [
        migrations.CreateModel(
            name='PendaftaranTertunda',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('email', models.EmailField(db_index=True, max_length=254)),
                ('display_name', models.CharField(max_length=200)),
                ('password_hash', models.CharField(max_length=128)),
                ('token_hash', models.CharField(max_length=64, unique=True)),
                ('dibuat', models.DateTimeField(auto_now_add=True, db_index=True)),
            ],
            options={
                'ordering': ['-dibuat'],
            },
        ),
    ]
