"""Peserta kegiatan dari Event Registration (ekstensi CampaignEvents) di Meta-Wiki."""
import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import KegiatanAnggota, KegiatanAnggotaMetaPending, Member

META_REST = 'https://meta.wikimedia.org/w/rest.php/campaignevents/v0'
TIMEOUT = 15
PAGE_SIZE = 20  # jumlah peserta per halaman dari API Meta


def fetch_participants(event_id: int) -> list:
    """Username peserta publik. Peserta yang memilih privat tidak bisa diambil tanpa login penyelenggara."""
    usernames = []
    last_id = None
    while True:
        params = {'include_private': 'false'}
        if last_id:
            params['last_participant_id'] = last_id
        resp = requests.get(
            f'{META_REST}/event_registration/{event_id}/participants',
            params=params,
            headers={'User-Agent': settings.WIKIMEDIA_USER_AGENT},
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
        batch = resp.json()
        usernames += [p['user_name'] for p in batch if p.get('user_name')]
        if len(batch) < PAGE_SIZE:
            return usernames
        last_id = batch[-1]['participant_id']


@transaction.atomic
def sync_peserta_meta(kegiatan, admin) -> dict:
    """Samakan peserta kegiatan dengan pendaftar Event Meta.

    - Username yang cocok dengan anggota: jadi peserta terverifikasi (pendaftaran manual yang
      masih menunggu ikut diverifikasi).
    - Username tanpa akun di sini: disimpan sebagai pending, diklaim saat akunnya dihubungkan.
    - Yang batal di Meta: dihapus, tapi hanya yang dulu masuk lewat Meta.
    """
    usernames = set(fetch_participants(kegiatan.meta_event_id))
    now = timezone.now()
    hasil = {'baru': 0, 'diverifikasi': 0, 'pending': 0, 'dihapus': 0, 'total_meta': len(usernames)}

    members = {m.wikimedia_username: m for m in Member.objects.filter(wikimedia_username__in=usernames)}
    existing = {ka.member_id: ka for ka in KegiatanAnggota.objects.filter(kegiatan=kegiatan, member__in=members.values())}

    for member in members.values():
        ka = existing.get(member.pk)
        if ka is None:
            KegiatanAnggota.objects.create(
                kegiatan=kegiatan, member=member, role='peserta',
                status=KegiatanAnggota.STATUS_TERVERIFIKASI, dari_meta=True,
                added_by=admin, verified_by=admin, verified_at=now,
            )
            hasil['baru'] += 1
        elif ka.status == KegiatanAnggota.STATUS_MENUNGGU:
            ka.status, ka.verified_by, ka.verified_at = KegiatanAnggota.STATUS_TERVERIFIKASI, admin, now
            ka.save(update_fields=['status', 'verified_by', 'verified_at'])
            hasil['diverifikasi'] += 1

    belum_terhubung = usernames - members.keys()
    for username in belum_terhubung:
        _, created = KegiatanAnggotaMetaPending.objects.get_or_create(kegiatan=kegiatan, wiki_username=username)
        hasil['pending'] += created
    KegiatanAnggotaMetaPending.objects.filter(kegiatan=kegiatan).exclude(wiki_username__in=belum_terhubung).delete()

    batal = (KegiatanAnggota.objects
             .filter(kegiatan=kegiatan, dari_meta=True)
             .exclude(member__wikimedia_username__in=usernames))
    hasil['dihapus'], _ = batal.delete()

    return hasil


def klaim_peserta_meta(member) -> int:
    """Pindahkan pendaftaran Event Meta yang tertunda ke riwayat anggota yang baru menghubungkan akun Wikimedia."""
    if not member.wikimedia_username:
        return 0

    now = timezone.now()
    klaim = 0
    with transaction.atomic():
        for pending in KegiatanAnggotaMetaPending.objects.filter(wiki_username=member.wikimedia_username):
            ka, created = KegiatanAnggota.objects.get_or_create(
                kegiatan_id=pending.kegiatan_id, member=member,
                defaults={'role': 'peserta', 'status': KegiatanAnggota.STATUS_TERVERIFIKASI,
                          'dari_meta': True, 'verified_at': now},
            )
            if not created and ka.status == KegiatanAnggota.STATUS_MENUNGGU:
                ka.status, ka.verified_at = KegiatanAnggota.STATUS_TERVERIFIKASI, now
                ka.save(update_fields=['status', 'verified_at'])
            pending.delete()
            klaim += 1
    return klaim
