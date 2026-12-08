"""Peserta kegiatan dari Event Registration (ekstensi CampaignEvents) di Meta-Wiki."""
import logging
import re

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import KegiatanAnggota, KomunitasAnggota, KomunitasAnggotaPending, Member

logger = logging.getLogger(__name__)

META_REST = 'https://meta.wikimedia.org/w/rest.php/campaignevents/v0'
META_EVENT_DETAILS = 'https://meta.wikimedia.org/wiki/Special:EventDetails/{id}'
TIMEOUT = 15
PAGE_SIZE = 20  # jumlah peserta per halaman dari API Meta
_RE_TOTAL = re.compile(r'"wgCampaignEventsEventDetailsParticipantsTotal":(\d+)')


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


def fetch_total_participants(event_id: int):
    """Jumlah semua pendaftar termasuk yang privat. API tidak menyediakannya, jadi dibaca dari
    konfigurasi halaman Special:EventDetails. None bila tidak terbaca."""
    try:
        resp = requests.get(
            META_EVENT_DETAILS.format(id=event_id),
            headers={'User-Agent': settings.WIKIMEDIA_USER_AGENT},
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
    except requests.RequestException as e:
        logger.warning('Jumlah pendaftar Event Meta %s tidak terbaca: %s', event_id, e)
        return None
    m = _RE_TOTAL.search(resp.text)
    return int(m.group(1)) if m else None


@transaction.atomic
def sync_peserta_meta(kegiatan, admin) -> dict:
    """Samakan peserta kegiatan dengan pendaftar Event Meta.

    - Semua pendaftar jadi peserta terverifikasi (pendaftaran manual yang masih menunggu ikut diverifikasi).
    - Pendaftar tanpa akun di sini dibuatkan akun bayangan (seperti impor CSV), digabung ke akun
      aslinya saat orang itu menghubungkan akun Wikimedia.
    - Yang batal di Meta: dihapus, tapi hanya yang dulu masuk lewat Meta.
    """
    usernames = set(fetch_participants(kegiatan.meta_event_id))
    total = fetch_total_participants(kegiatan.meta_event_id)
    privat = max(total - len(usernames), 0) if total is not None else None
    now = timezone.now()
    hasil = {'baru': 0, 'diverifikasi': 0, 'belum_terhubung': 0, 'dihapus': 0,
             'total_meta': len(usernames), 'privat': privat}

    members = {m.wikimedia_username: m for m in Member.objects.filter(wikimedia_username__in=usernames)}
    for username in usernames - members.keys():
        members[username] = Member.objects.create(
            wikimedia_username=username, display_name=username, auth_method=Member.AUTH_IMPORT,
        )
    existing = {ka.member_id: ka for ka in KegiatanAnggota.objects.filter(kegiatan=kegiatan, member__in=members.values())}

    for member in members.values():
        hasil['belum_terhubung'] += member.belum_terhubung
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

    batal = (KegiatanAnggota.objects
             .filter(kegiatan=kegiatan, dari_meta=True)
             .exclude(member__wikimedia_username__in=usernames))
    batal_member_ids = list(batal.values_list('member_id', flat=True))
    hasil['dihapus'], _ = batal.delete()
    # Akun bayangan yang tidak lagi ikut kegiatan apa pun tidak perlu disimpan
    (Member.objects
     .filter(pk__in=batal_member_ids, auth_method=Member.AUTH_IMPORT, wikimedia_userid=None, email='')
     .filter(riwayat_kegiatan=None, keanggotaan=None)
     .delete())

    kegiatan.meta_disinkron_at, kegiatan.meta_peserta_privat = now, privat
    kegiatan.save(update_fields=['meta_disinkron_at', 'meta_peserta_privat'])
    return hasil


def gabung_akun_bayangan(member, wiki_username: str) -> int:
    """Akun bayangan pendaftar Event Meta dengan username ini dilebur ke akun yang baru menghubungkan
    akun Wikimedia. Harus dipanggil sebelum username disimpan ke member (username unik).
    Mengembalikan jumlah kegiatan dari Event Meta yang kini tercatat di riwayat member."""
    bayangan = (Member.objects
                .filter(wikimedia_username=wiki_username, auth_method=Member.AUTH_IMPORT, wikimedia_userid=None)
                .exclude(pk=member.pk)
                .first())
    if not bayangan:
        return 0

    pindah = 0
    with transaction.atomic():
        punya = {ka.kegiatan_id: ka for ka in member.riwayat_kegiatan.all()}
        for ka in bayangan.riwayat_kegiatan.all():
            milik = punya.get(ka.kegiatan_id)
            if milik is None:
                ka.member = member
                ka.save(update_fields=['member'])
                pindah += 1
            else:
                if milik.status == KegiatanAnggota.STATUS_MENUNGGU and ka.status == KegiatanAnggota.STATUS_TERVERIFIKASI:
                    milik.status, milik.verified_by, milik.verified_at = ka.status, ka.verified_by, ka.verified_at
                    milik.save(update_fields=['status', 'verified_by', 'verified_at'])
                ka.delete()
                pindah += 1

        # Bila admin sempat memasukkan akun bayangan ke komunitas, keanggotaannya ikut pindah
        for ko in KomunitasAnggota.objects.filter(member=bayangan):
            if KomunitasAnggota.objects.filter(member=member, komunitas_id=ko.komunitas_id).exists():
                ko.delete()
            else:
                ko.member = member
                ko.save(update_fields=['member'])
        KomunitasAnggotaPending.objects.filter(member=bayangan).delete()

        bayangan.delete()
    return pindah
