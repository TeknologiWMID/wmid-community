from django.core.management.base import BaseCommand
from django.db import transaction

from directory import log_aktivitas
from directory.models import Kegiatan, KegiatanAnggota, Member

DOMAIN_DUMMY = '@example.com'


class Command(BaseCommand):
    help = (f'Hapus akun dummy (email berakhiran {DOMAIN_DUMMY}) beserta riwayat kegiatan, keanggotaan komunitas, '
            'dan suntingannya. Kegiatan yang dibuat akun dummy ikut dihapus bila tidak ada peserta lain. '
            'Kegiatan dari situs WMID, admin, dan akun lain tidak disentuh. Tanpa --ya hanya menampilkan '
            'apa yang akan dihapus.')

    def add_arguments(self, parser):
        parser.add_argument('--ya', action='store_true', help='Benar-benar hapus.')

    def handle(self, *args, **options):
        cocok = Member.objects.filter(email__iendswith=DOMAIN_DUMMY)
        admin = cocok.filter(role=Member.ROLE_ADMIN)
        dummy = cocok.exclude(role=Member.ROLE_ADMIN)
        riwayat = KegiatanAnggota.objects.filter(member__in=dummy)
        kegiatan = (Kegiatan.objects.filter(dibuat_oleh__in=dummy)
                    .exclude(sumber=Kegiatan.SUMBER_OTOMATIS)
                    .exclude(peserta__in=KegiatanAnggota.objects.exclude(member__in=dummy))
                    .distinct())

        self.stdout.write(f'Akun dummy ({DOMAIN_DUMMY}):')
        for m in dummy.order_by('email'):
            self.stdout.write(f'  {m.pk:>5}  {m.email}  {m.display_name}')
        self.stdout.write(f'  {dummy.count()} akun')
        self.stdout.write(f'  {riwayat.count()} riwayat kegiatan')
        self.stdout.write(f'  {kegiatan.count()} kegiatan buatan akun dummy tanpa peserta lain')
        for kg in kegiatan:
            self.stdout.write(f'         {kg.kode}  {kg.judul}')
        if admin.exists():
            self.stdout.write(self.style.WARNING(
                'Admin ber-email dummy tidak dihapus: ' + ', '.join(admin.values_list('email', flat=True))))

        if not options['ya']:
            self.stdout.write('Belum ada yang dihapus. Jalankan lagi dengan --ya untuk menghapus.')
            return

        with transaction.atomic():
            jumlah = (dummy.count(), riwayat.count(), kegiatan.count())
            kegiatan_ids = list(kegiatan.values_list('pk', flat=True))
            # Riwayat, keanggotaan komunitas, suntingan, dan token ikut terhapus (CASCADE)
            dummy.delete()
            Kegiatan.objects.filter(pk__in=kegiatan_ids).delete()
        log_aktivitas.catat(
            log_aktivitas.PENGURUS,
            f'Hapus akun dummy {DOMAIN_DUMMY}: {jumlah[0]} akun, {jumlah[1]} riwayat kegiatan, '
            f'{jumlah[2]} kegiatan buatan akun dummy',
        )
        self.stdout.write(self.style.SUCCESS('Selesai dihapus.'))
