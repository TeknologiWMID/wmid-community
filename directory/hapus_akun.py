"""Hapus akun anggota beserta jejaknya. Dipakai tombol hapus di halaman pengurus dan command hapus_akun_dummy."""
from django.db import transaction

from .models import Kegiatan, KegiatanAnggota


def kegiatan_ikut_terhapus(members):
    """Kegiatan buatan akun-akun ini (bukan dari situs WMID) yang tidak punya peserta lain."""
    return (Kegiatan.objects.filter(dibuat_oleh__in=members)
            .exclude(sumber=Kegiatan.SUMBER_OTOMATIS)
            .exclude(peserta__in=KegiatanAnggota.objects.exclude(member__in=members))
            .distinct())


def hapus(members) -> tuple:
    """Hapus akun beserta riwayat kegiatan, keanggotaan komunitas, suntingan, dan token (CASCADE),
    lalu kegiatan buatannya yang tidak punya peserta lain. Mengembalikan (akun, riwayat, kegiatan)."""
    with transaction.atomic():
        kegiatan_ids = list(kegiatan_ikut_terhapus(members).values_list('pk', flat=True))
        jumlah = (members.count(), KegiatanAnggota.objects.filter(member__in=members).count(), len(kegiatan_ids))
        members.delete()
        Kegiatan.objects.filter(pk__in=kegiatan_ids).delete()
    return jumlah
