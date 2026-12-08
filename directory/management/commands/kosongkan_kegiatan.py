from datetime import datetime, time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from directory.models import Kegiatan, KegiatanAnggota, Member


class Command(BaseCommand):
    help = ('Hapus kegiatan yang mulai sebelum KEGIATAN_MULAI beserta riwayat pesertanya, lalu akun bayangan '
            'yang tidak lagi ikut kegiatan apa pun. Dengan --peserta: kegiatan tetap, tapi semua riwayat peserta '
            'dan akun bayangan dihapus. Komunitas, admin, dan akun yang mendaftar sendiri tetap ada. '
            'Tanpa --ya hanya menampilkan apa yang akan dihapus.')

    def add_arguments(self, parser):
        parser.add_argument('--peserta', action='store_true', help='Hapus semua riwayat peserta, kegiatan tetap.')
        parser.add_argument('--ya', action='store_true', help='Benar-benar hapus.')

    def handle(self, *args, **options):
        bayangan = Member.objects.filter(auth_method=Member.AUTH_IMPORT, role=Member.ROLE_USER)
        if options['peserta']:
            self.stdout.write('Semua riwayat peserta (kegiatan tetap ada)')
            kegiatan = Kegiatan.objects.none()
            riwayat = KegiatanAnggota.objects.all()
        else:
            mulai = settings.KEGIATAN_MULAI
            if not mulai:
                raise CommandError('KEGIATAN_MULAI belum diisi di .env (format YYYY-MM-DD).')
            batas = timezone.make_aware(datetime.combine(mulai, time.min))
            self.stdout.write(f'Batas: kegiatan yang mulai sebelum {mulai:%d-%m-%Y}')
            kegiatan = Kegiatan.objects.filter(tanggal_mulai__lt=batas)
            riwayat = KegiatanAnggota.objects.filter(kegiatan__in=kegiatan)
            # Akun bayangan (impor/Event Meta) yang tidak punya riwayat di kegiatan yang tersisa
            bayangan = bayangan.exclude(riwayat_kegiatan__kegiatan__tanggal_mulai__gte=batas)

        self.stdout.write(f'  {kegiatan.count()} kegiatan')
        self.stdout.write(f'  {riwayat.count()} riwayat peserta')
        self.stdout.write(f'  {bayangan.count()} akun bayangan')

        if not options['ya']:
            self.stdout.write('Belum ada yang dihapus. Jalankan lagi dengan --ya untuk menghapus.')
            return

        with transaction.atomic():
            # Hitung bayangan sebelum riwayat dihapus: setelahnya penyaringnya tidak lagi berlaku
            bayangan_ids = list(bayangan.values_list('pk', flat=True))
            riwayat.delete()
            kegiatan.delete()
            Member.objects.filter(pk__in=bayangan_ids).delete()
        self.stdout.write(self.style.SUCCESS('Selesai dihapus.'))
