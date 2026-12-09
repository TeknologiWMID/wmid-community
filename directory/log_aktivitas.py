"""Pencatat log aktivitas. Dipanggil setelah aksi penting berhasil; kegagalan mencatat tidak boleh
menggagalkan aksinya."""
import logging
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from .models import Kegiatan, Komunitas, LogAktivitas, Member

logger = logging.getLogger(__name__)

SIMPAN_HARI = 183  # sekitar 6 bulan

PENGURUS   = LogAktivitas.KATEGORI_PENGURUS
VERIFIKASI = LogAktivitas.KATEGORI_VERIFIKASI
SINKRON    = LogAktivitas.KATEGORI_SINKRON
ANGGOTA    = LogAktivitas.KATEGORI_ANGGOTA
KEAMANAN   = LogAktivitas.KATEGORI_KEAMANAN


def _tautan(objek):
    """Halaman pengurus untuk objek yang dikenai aksi."""
    if isinstance(objek, Member):
        return reverse('admin_anggota_detail', args=[objek.pk])
    if isinstance(objek, Kegiatan):
        return reverse('admin_kegiatan_detail', args=[objek.kode])
    if isinstance(objek, Komunitas):
        return reverse('admin_komunitas_detail', args=[objek.slug])
    return ''


def catat(kategori, pesan, pelaku=None, objek=None, ip=None):
    try:
        LogAktivitas.objects.create(
            kategori=kategori,
            pelaku=pelaku,
            pelaku_label=pelaku.display_label[:200] if pelaku else '',
            pesan=pesan[:500],
            tautan=_tautan(objek),
            ip=ip,
        )
    except Exception:
        logger.exception('Gagal mencatat log aktivitas: %s', pesan)


def ringkas_hasil(hasil):
    """{'baru': 2, 'sudah_ada': 5} -> 'baru 2, sudah ada 5'"""
    return ', '.join(f"{k.replace('_', ' ')} {v}" for k, v in hasil.items())


def bersihkan_log_lama():
    batas = timezone.now() - timedelta(days=SIMPAN_HARI)
    return LogAktivitas.objects.filter(waktu__lt=batas).delete()[0]
