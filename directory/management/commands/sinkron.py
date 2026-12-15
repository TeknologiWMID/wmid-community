import time
from datetime import datetime, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.utils import timezone

from directory import log_aktivitas as log
from directory import sinkron
from directory.models import KodeMasuk, PendaftaranTertunda, TokenResetSandi

# Urutan penting: kegiatan merujuk slug komunitas, peserta Meta merujuk kegiatan
LANGKAH = {
    'komunitas': sinkron.sinkron_komunitas,
    'kegiatan':  sinkron.sinkron_kegiatan,
    'meta':      sinkron.sinkron_semua_peserta_meta,
    'suntingan': sinkron.sinkron_semua_suntingan,
}


class Command(BaseCommand):
    help = ('Sinkronkan komunitas dan kegiatan dari dashboard, peserta Event Meta, dan suntingan wiki anggota. '
            'Dengan --jadwal, terus berjalan dan sinkron setiap hari pada jam itu (waktu lokal server Django).')

    def add_arguments(self, parser):
        parser.add_argument('--hanya', nargs='+', choices=LANGKAH, help='Jalankan sebagian langkah saja.')
        parser.add_argument('--jadwal', metavar='JJ:MM', help='Contoh: 02:00. Tanpa ini, sinkron sekali lalu selesai.')

    def handle(self, *args, **options):
        langkah = options['hanya'] or list(LANGKAH)
        if not options['jadwal']:
            self._jalankan(langkah)
            return

        try:
            jam = datetime.strptime(options['jadwal'], '%H:%M').time()
        except ValueError:
            raise CommandError('Format --jadwal harus JJ:MM, misalnya 02:00.')

        while True:
            berikut = self._waktu_berikut(jam)
            self.stdout.write(f'Sinkron berikutnya: {berikut:%Y-%m-%d %H:%M}')
            self.stdout.flush()
            time.sleep(max((berikut - timezone.localtime()).total_seconds(), 0))
            self._jalankan(langkah)
            # Proses ini hidup berhari-hari: jangan pakai koneksi database yang sudah lama menganggur
            connections.close_all()

    @staticmethod
    def _waktu_berikut(jam):
        sekarang = timezone.localtime()
        berikut = sekarang.replace(hour=jam.hour, minute=jam.minute, second=0, microsecond=0)
        return berikut if berikut > sekarang else berikut + timedelta(days=1)

    def _jalankan(self, langkah):
        ringkasan = []
        for nama in langkah:
            try:
                hasil = LANGKAH[nama]()
            except Exception as e:
                # Satu langkah gagal tidak boleh menghentikan langkah lain
                self.stderr.write(f'[{timezone.localtime():%Y-%m-%d %H:%M}] {nama}: gagal ({e})')
                ringkasan.append(f'{nama} GAGAL')
            else:
                ringkas = log.ringkas_hasil(hasil)
                self.stdout.write(f'[{timezone.localtime():%Y-%m-%d %H:%M}] {nama}: {ringkas}')
                ringkasan.append(f'{nama} ({ringkas})')
            self.stdout.flush()
        log.catat(log.SINKRON, f'Sinkron otomatis: {"; ".join(ringkasan)}')
        # Sinkron berjalan harian, jadi pembersihan log, tautan atur ulang sandi, kode masuk, dan
        # pendaftaran yang tidak pernah diverifikasi ikut di sini
        log.bersihkan_log_lama()
        TokenResetSandi.bersihkan_lama()
        PendaftaranTertunda.bersihkan_lama()
        KodeMasuk.bersihkan_lama()
