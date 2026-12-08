import logging

import requests
from django.conf import settings
from django.db import migrations, models
from django.utils.dateparse import parse_datetime

logger = logging.getLogger(__name__)

FIELD_SINKRON = ['judul', 'deskripsi', 'lokasi', 'jenis_kegiatan', 'tanggal_mulai', 'tanggal_selesai', 'komunitas']
JENIS_VALUES = ['WikiLatih', 'Kopdar', 'Makrab', 'Mitra', 'Rapat', 'Dana Wiki', 'Hibah Buku', 'Rapid Fund', 'Lainnya']


def _nilai_dashboard(item, slug):
    jenis = (item.get('jenis_kegiatan') or '').strip()
    return {
        'judul':           (item.get('judul') or '').strip()[:255] or slug,
        'deskripsi':       (item.get('deskripsi') or '').strip(),
        'lokasi':          (item.get('lokasi') or '').strip()[:255],
        'jenis_kegiatan':  jenis if jenis in JENIS_VALUES else ('Lainnya' if jenis else ''),
        'tanggal_mulai':   parse_datetime(item.get('tanggal_mulai') or ''),
        'tanggal_selesai': parse_datetime(item.get('tanggal_selesai') or ''),
        'komunitas':       set(item.get('komunitas_terkait') or []),
    }


def kunci_per_field(apps, schema_editor):
    """Tanda lama berlaku untuk seluruh kegiatan. Sekarang yang dikunci hanya field yang memang
    berbeda dari dashboard, dan dashboard mengisinya (isi yang kosong di dashboard tidak lagi menimpa)."""
    Kegiatan = apps.get_model('directory', 'Kegiatan')
    qs = Kegiatan.objects.filter(diedit_admin=True, sumber='otomatis').prefetch_related('komunitas')
    if not qs.exists():
        return

    try:
        resp = requests.get(settings.DASHBOARD_API_BASE_URL + '/events', timeout=30)
        resp.raise_for_status()
        raw = resp.json().get('data', [])
        if isinstance(raw, dict) and 'data' in raw:
            raw = raw['data']
        dashboard = {(i.get('slug') or '').strip(): i for i in raw}
    except (requests.RequestException, ValueError) as e:
        # Tanpa data dashboard, pertahankan perlindungan lama: semua field tetap dikunci
        logger.warning('Dashboard tidak bisa dihubungi, semua field kegiatan yang pernah diedit tetap dikunci: %s', e)
        qs.update(field_dikunci=FIELD_SINKRON)
        return

    for kg in qs:
        item = dashboard.get(kg.external_slug)
        if item is None:
            kg.field_dikunci = FIELD_SINKRON
        else:
            baru = _nilai_dashboard(item, kg.external_slug)
            lokal = {f: getattr(kg, f) for f in FIELD_SINKRON if f != 'komunitas'}
            lokal['komunitas'] = {k.slug for k in kg.komunitas.all()}
            kg.field_dikunci = [f for f in FIELD_SINKRON if baru[f] and lokal[f] != baru[f]]
        kg.save(update_fields=['field_dikunci'])


class Migration(migrations.Migration):

    dependencies = [
        ('directory', '0012_meta_sinkron_privat'),
    ]

    operations = [
        migrations.AddField(
            model_name='kegiatan',
            name='field_dikunci',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.RunPython(kunci_per_field, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='kegiatan',
            name='diedit_admin',
        ),
    ]
