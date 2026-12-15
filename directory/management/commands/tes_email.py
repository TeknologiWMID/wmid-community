from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Kirim email uji untuk memastikan pengaturan SMTP di .env sudah benar.'

    def add_arguments(self, parser):
        parser.add_argument('tujuan', help='Alamat email penerima')

    def handle(self, tujuan, **opsi):
        if not settings.EMAIL_AKTIF:
            raise CommandError('EMAIL_HOST di .env masih kosong, jadi email belum bisa dikirim.')
        self.stdout.write(f'Mengirim lewat {settings.EMAIL_HOST}:{settings.EMAIL_PORT} '
                          f'sebagai {settings.EMAIL_HOST_USER or "(tanpa login)"}...')
        try:
            send_mail('Email uji Sukarelawan Wikimedia Indonesia',
                      'Kalau email ini sampai, pengaturan SMTP sudah benar.',
                      None, [tujuan])
        except Exception as e:
            raise CommandError(f'Gagal mengirim: {e}')
        self.stdout.write(self.style.SUCCESS(f'Terkirim ke {tujuan}. Periksa kotak masuk dan folder spam.'))
