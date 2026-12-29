"""Sinkronisasi data dari dashboard.wikimedia.or.id, Event Meta, dan suntingan wiki.

Dipakai tombol sinkron di web dan command `sinkron` yang berjalan terjadwal.
"""
import logging
from datetime import timedelta

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .meta_events import sync_peserta_meta
from .models import Kegiatan, KegiatanLink, Komunitas, Member, SkippedExternalSlug
from .wikimedia import sync_contributions

logger = logging.getLogger(__name__)

TIMEOUT = 15
# Pendaftaran Event Meta tidak berubah lagi lama setelah kegiatan selesai
META_SINKRON_HARI_SETELAH_SELESAI = 30
# Suntingan anggota yang baru disinkronkan tidak perlu ditarik ulang
SUNTINGAN_JEDA = timedelta(hours=20)


def _ambil_dashboard(endpoint):
    """Daftar item dari API dashboard. Melempar RequestException/ValueError bila gagal."""
    resp = requests.get(settings.DASHBOARD_API_BASE_URL + endpoint, timeout=TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    if not payload.get('success'):
        raise ValueError(f'API {endpoint} mengembalikan success=false')
    raw = payload.get('data', [])
    # Respons berhalaman dari Laravel membungkus data di .data.data
    if isinstance(raw, dict) and 'data' in raw:
        raw = raw['data']
    return raw


# ── Komunitas ─────────────────────────────────────────────────────────────────

def sinkron_komunitas() -> dict:
    """Tambahkan komunitas baru dari dashboard. Komunitas yang sudah ada tidak ditimpa karena bisa diubah admin."""
    hasil = {'baru': 0, 'sudah_ada': 0}
    for item in _ambil_dashboard('/communities'):
        slug = (item.get('slug') or '').strip()
        if not slug:
            continue
        _, dibuat = Komunitas.objects.get_or_create(
            slug=slug,
            defaults={
                'nama_komunitas':    (item.get('nama_komunitas') or '').strip()[:200],
                'jenis_komunitas':   (item.get('jenis_komunitas') or '').strip()[:50],
                'logo':              (item.get('logo_url') or '')[:500],
                'deskripsi':         (item.get('deskripsi') or '').strip(),
                'pranala_informasi': (item.get('pranala') or '')[:500],
                'latitude':          float(item['latitude']) if item.get('latitude') else None,
                'longitude':         float(item['longitude']) if item.get('longitude') else None,
                'is_active':         bool(item.get('is_active', True)),
            },
        )
        hasil['baru' if dibuat else 'sudah_ada'] += 1
    return hasil


# ── Kegiatan ──────────────────────────────────────────────────────────────────

@transaction.atomic
def sinkron_kegiatan() -> dict:
    """Tarik kegiatan dari dashboard. Field yang sudah disesuaikan admin di sini tidak ditimpa."""
    raw = _ambil_dashboard('/events')

    # Slug yang dihapus manual tidak ditarik ulang, kecuali sudah hilang juga dari dashboard
    api_slugs = {(item.get('slug') or '').strip() for item in raw if (item.get('slug') or '').strip()}
    SkippedExternalSlug.objects.exclude(slug__in=api_slugs).delete()
    skipped_slugs = set(SkippedExternalSlug.objects.values_list('slug', flat=True))

    hasil = {'baru': 0, 'diperbarui': 0, 'tetap': 0}
    for item in raw:
        slug = (item.get('slug') or '').strip()
        if not slug or slug in skipped_slugs:
            hasil['tetap'] += 1
            continue

        tanggal_mulai   = parse_datetime(item.get('tanggal_mulai') or '')
        tanggal_selesai = parse_datetime(item.get('tanggal_selesai') or '')
        if not tanggal_mulai or not tanggal_selesai:
            hasil['tetap'] += 1
            continue
        if settings.KEGIATAN_MULAI and _tanggal_lokal(tanggal_mulai) < settings.KEGIATAN_MULAI:
            continue

        raw_jenis = (item.get('jenis_kegiatan') or '').strip()
        jenis = raw_jenis if raw_jenis in Kegiatan.JENIS_VALUES else (Kegiatan.JENIS_LAINNYA if raw_jenis else '')

        data = {
            'judul':           (item.get('judul') or '').strip()[:255] or slug,
            'deskripsi':       (item.get('deskripsi') or '').strip(),
            'tanggal_mulai':   tanggal_mulai,
            'tanggal_selesai': tanggal_selesai,
            'lokasi':          (item.get('lokasi') or '').strip()[:255],
            'jenis_kegiatan':  jenis,
        }
        links = [((l.get('judul_link') or '').strip()[:255], (l.get('url') or '').strip()[:500])
                 for l in (item.get('links') or [])]
        kom_ids = set(Komunitas.objects.filter(slug__in=item.get('komunitas_terkait') or [])
                      .values_list('pk', flat=True))
        meta_id = item.get('meta_event_id') or None

        kg = Kegiatan.objects.filter(external_slug=slug).first()
        if kg is None:
            _lepas_meta_event_id(meta_id)
            kg = Kegiatan.objects.create(external_slug=slug, sumber=Kegiatan.SUMBER_OTOMATIS,
                                         meta_event_id=meta_id, **data)
            _set_links(kg, links)
            kg.komunitas.set(kom_ids)
            hasil['baru'] += 1
            continue

        changed = []
        # Tautan ke Event Meta selalu mengikuti dashboard: bukan isi yang bisa diubah admin di sini
        if kg.meta_event_id != meta_id:
            _lepas_meta_event_id(meta_id, kecuali=kg.pk)
            kg.meta_event_id = meta_id
            changed.append('meta_event_id')

        # Field yang disesuaikan admin tidak ditimpa, dan isi di sini tidak dikosongkan oleh dashboard
        dikunci = set(kg.field_dikunci)
        for field, value in data.items():
            lama = getattr(kg, field)
            if field in dikunci or lama == value or (value in ('', None) and lama):
                continue
            setattr(kg, field, value)
            changed.append(field)
        if [(l.judul_link, l.url) for l in kg.links.all()] != links:
            _set_links(kg, links)
            changed.append('links')
        if ('komunitas' not in dikunci and kom_ids
                and set(kg.komunitas.values_list('pk', flat=True)) != kom_ids):
            kg.komunitas.set(kom_ids)
            changed.append('komunitas')

        model_fields = [f for f in changed if f not in ('links', 'komunitas')]
        if model_fields:
            kg.save(update_fields=model_fields + ['updated_at'])
        hasil['diperbarui' if changed else 'tetap'] += 1
    return hasil


def _tanggal_lokal(dt):
    return (timezone.localtime(dt) if timezone.is_aware(dt) else dt).date()


def _set_links(kegiatan, links):
    kegiatan.links.all().delete()
    KegiatanLink.objects.bulk_create([
        KegiatanLink(kegiatan=kegiatan, judul_link=judul, url=url, urutan=i)
        for i, (judul, url) in enumerate(links)
    ])


def _lepas_meta_event_id(meta_id, kecuali=None):
    """Satu Event Meta hanya untuk satu kegiatan: lepaskan dari kegiatan lain bila di dashboard dipindah."""
    if meta_id:
        Kegiatan.objects.filter(meta_event_id=meta_id).exclude(pk=kecuali).update(meta_event_id=None)


# ── Peserta Event Meta ────────────────────────────────────────────────────────

def sinkron_semua_peserta_meta() -> dict:
    """Ambil peserta Event Meta untuk kegiatan yang belum lama selesai."""
    batas = timezone.now() - timedelta(days=META_SINKRON_HARI_SETELAH_SELESAI)
    hasil = {'kegiatan': 0, 'gagal': 0}
    for kegiatan in Kegiatan.objects.exclude(meta_event_id=None).filter(tanggal_selesai__gte=batas):
        try:
            sync_peserta_meta(kegiatan, admin=None)
            hasil['kegiatan'] += 1
        except (requests.RequestException, ValueError, KeyError) as e:
            logger.warning('Ambil peserta Event Meta %s gagal: %s', kegiatan.meta_event_id, e)
            hasil['gagal'] += 1
    return hasil


# ── Suntingan wiki ────────────────────────────────────────────────────────────

def sinkron_semua_suntingan() -> dict:
    """Tarik ulang suntingan semua anggota yang punya akun Wikimedia."""
    batas = timezone.now() - SUNTINGAN_JEDA
    # Yang paling lama belum disinkron didahulukan, supaya anggota yang
    # tertunda kemarin tidak selalu kebagian giliran terakhir.
    members = list(Member.objects.exclude(wikimedia_username=None)
                   .exclude(last_synced_at__gte=batas)
                   .order_by(F('last_synced_at').asc(nulls_first=True), 'pk'))
    hasil = {'anggota': 0, 'gagal': 0}
    for i, member in enumerate(members):
        try:
            sync_contributions(member, sabar=True)
            hasil['anggota'] += 1
        except (requests.RequestException, ValueError) as e:
            logger.warning('Sinkronisasi suntingan gagal untuk anggota %s: %s', member.pk, e)
            hasil['gagal'] += 1
            if getattr(getattr(e, 'response', None), 'status_code', None) == 429:
                # Masih dibatasi setelah coba ulang: hentikan, sisanya besok.
                hasil['gagal'] += len(members) - i - 1
                logger.warning('Wikimedia masih membatasi permintaan; %s anggota ditunda',
                               len(members) - i - 1)
                break
    return hasil
