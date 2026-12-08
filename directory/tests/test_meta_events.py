from datetime import datetime, timezone as dt_timezone
from unittest import mock

import requests
from django.test import TestCase

from directory.meta_events import (
    PAGE_SIZE,
    fetch_participants,
    fetch_total_participants,
    gabung_akun_bayangan,
    sync_peserta_meta,
)
from directory.models import KegiatanAnggota, Komunitas, KomunitasAnggota, KomunitasAnggotaPending, Member

from .utils import buat_admin, buat_anggota, buat_bayangan, buat_kegiatan, respons_json

TERVERIFIKASI = KegiatanAnggota.STATUS_TERVERIFIKASI
MENUNGGU = KegiatanAnggota.STATUS_MENUNGGU


class AmbilDataMetaTest(TestCase):
    def test_peserta_diambil_per_halaman(self):
        halaman1 = [{'participant_id': i, 'user_name': f'User{i}'} for i in range(1, PAGE_SIZE + 1)]
        halaman2 = [{'participant_id': 100, 'user_name': 'Terakhir'}, {'participant_id': 101, 'user_name': None}]
        with mock.patch('directory.meta_events.requests.get',
                        side_effect=[respons_json(halaman1), respons_json(halaman2)]) as get:
            usernames = fetch_participants(5194)

        self.assertEqual(len(usernames), PAGE_SIZE + 1)
        self.assertEqual(usernames[-1], 'Terakhir')
        self.assertEqual(get.call_args.kwargs['params']['last_participant_id'], PAGE_SIZE)

    def test_jumlah_total_dibaca_dari_halaman_event(self):
        halaman = mock.Mock(text='..."wgCampaignEventsEventDetailsParticipantsTotal":18,"wgFoo":1...')
        with mock.patch('directory.meta_events.requests.get', return_value=halaman):
            self.assertEqual(fetch_total_participants(5194), 18)

    def test_jumlah_total_none_bila_tidak_terbaca(self):
        with mock.patch('directory.meta_events.requests.get', return_value=mock.Mock(text='<html></html>')):
            self.assertIsNone(fetch_total_participants(5194))
        with mock.patch('directory.meta_events.requests.get', side_effect=requests.ConnectionError):
            self.assertIsNone(fetch_total_participants(5194))


class SinkronPesertaMetaTest(TestCase):
    def setUp(self):
        self.admin = buat_admin()
        self.kegiatan = buat_kegiatan(meta_event_id=5194)

    def sinkron(self, usernames, total=None):
        with mock.patch('directory.meta_events.fetch_participants', return_value=usernames), \
             mock.patch('directory.meta_events.fetch_total_participants', return_value=total):
            return sync_peserta_meta(self.kegiatan, self.admin)

    def test_pendaftar_jadi_peserta_terverifikasi(self):
        budi = buat_anggota('Budi', wikimedia_username='Budi', wikimedia_userid='1')

        hasil = self.sinkron(['Budi', 'Sari'], total=3)

        self.assertEqual(hasil['baru'], 2)
        self.assertEqual(hasil['belum_terhubung'], 1)
        self.assertEqual(hasil['privat'], 1)
        ka = KegiatanAnggota.objects.get(kegiatan=self.kegiatan, member=budi)
        self.assertEqual((ka.status, ka.dari_meta, ka.verified_by), (TERVERIFIKASI, True, self.admin))
        sari = Member.objects.get(wikimedia_username='Sari')
        self.assertTrue(sari.belum_terhubung)
        self.kegiatan.refresh_from_db()
        self.assertEqual(self.kegiatan.meta_peserta_privat, 1)
        self.assertIsNotNone(self.kegiatan.meta_disinkron_at)

    def test_jumlah_privat_kosong_bila_total_tidak_terbaca(self):
        self.assertIsNone(self.sinkron(['Sari'], total=None)['privat'])

    def test_pendaftaran_manual_yang_menunggu_ikut_diverifikasi(self):
        budi = buat_anggota('Budi', wikimedia_username='Budi', wikimedia_userid='1')
        KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=budi, role='panitia', status=MENUNGGU)

        hasil = self.sinkron(['Budi'])

        self.assertEqual(hasil['diverifikasi'], 1)
        ka = KegiatanAnggota.objects.get(kegiatan=self.kegiatan, member=budi)
        self.assertEqual((ka.status, ka.role, ka.dari_meta), (TERVERIFIKASI, 'panitia', False))

    def test_batal_di_meta_hanya_menghapus_yang_masuk_lewat_meta(self):
        manual = buat_anggota('Manual', wikimedia_username='Manual', wikimedia_userid='2')
        KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=manual, status=TERVERIFIKASI)
        self.sinkron(['Sari', 'Budi'])

        hasil = self.sinkron(['Budi'])

        self.assertEqual(hasil['dihapus'], 1)
        peserta = set(self.kegiatan.peserta.values_list('member__wikimedia_username', flat=True))
        self.assertEqual(peserta, {'Budi', 'Manual'})
        # Akun bayangan Sari tidak ikut kegiatan apa pun lagi
        self.assertFalse(Member.objects.filter(wikimedia_username='Sari').exists())

    def test_akun_bayangan_yang_masih_ikut_kegiatan_lain_tidak_dihapus(self):
        lain = buat_kegiatan('Kegiatan lain')
        self.sinkron(['Sari'])
        sari = Member.objects.get(wikimedia_username='Sari')
        KegiatanAnggota.objects.create(kegiatan=lain, member=sari, status=TERVERIFIKASI)

        self.sinkron([])
        self.assertTrue(Member.objects.filter(pk=sari.pk).exists())

    def test_tanpa_admin_untuk_sinkron_terjadwal(self):
        with mock.patch('directory.meta_events.fetch_participants', return_value=['Sari']), \
             mock.patch('directory.meta_events.fetch_total_participants', return_value=1):
            sync_peserta_meta(self.kegiatan, admin=None)
        self.assertIsNone(self.kegiatan.peserta.get().verified_by)


class GabungAkunBayanganTest(TestCase):
    def setUp(self):
        self.bayangan = buat_bayangan('Sari')
        self.member = buat_anggota('Sari Asli', email='sari@contoh.org')

    def test_riwayat_dan_komunitas_pindah_ke_akun_asli(self):
        kg = buat_kegiatan()
        kom = Komunitas.objects.create(slug='wiki-ambon', nama_komunitas='Wiki Ambon')
        KegiatanAnggota.objects.create(kegiatan=kg, member=self.bayangan, status=TERVERIFIKASI, dari_meta=True)
        KomunitasAnggota.objects.create(member=self.bayangan, komunitas=kom)
        KomunitasAnggotaPending.objects.create(member=self.bayangan, komunitas=kom, tipe='gabung')

        self.assertEqual(gabung_akun_bayangan(self.member, 'Sari'), 1)

        self.assertFalse(Member.objects.filter(pk=self.bayangan.pk).exists())
        self.assertEqual(KegiatanAnggota.objects.get().member, self.member)
        self.assertEqual(KomunitasAnggota.objects.get().member, self.member)
        self.assertFalse(KomunitasAnggotaPending.objects.exists())

    def test_kegiatan_yang_sama_tidak_dobel_dan_status_terverifikasi_dibawa(self):
        kg = buat_kegiatan()
        KegiatanAnggota.objects.create(kegiatan=kg, member=self.member, role='panitia', status=MENUNGGU)
        KegiatanAnggota.objects.create(kegiatan=kg, member=self.bayangan, status=TERVERIFIKASI, dari_meta=True)

        gabung_akun_bayangan(self.member, 'Sari')

        ka = KegiatanAnggota.objects.get()
        self.assertEqual((ka.member, ka.role, ka.status), (self.member, 'panitia', TERVERIFIKASI))

    def test_tanpa_akun_bayangan(self):
        self.assertEqual(gabung_akun_bayangan(self.member, 'OrangLain'), 0)
        self.assertTrue(Member.objects.filter(pk=self.bayangan.pk).exists())

    def test_akun_yang_sudah_terhubung_bukan_bayangan(self):
        terhubung = buat_anggota('Andi', wikimedia_username='Andi', wikimedia_userid='9',
                                 auth_method=Member.AUTH_IMPORT)
        self.assertEqual(gabung_akun_bayangan(self.member, 'Andi'), 0)
        self.assertTrue(Member.objects.filter(pk=terhubung.pk).exists())


@mock.patch('directory.views.auth.sync_contributions',
            return_value={'saved': 0, 'wikis_found': 0, 'wikis_synced': 0, 'errors': []})
@mock.patch('directory.views.auth.fetch_profile',
            return_value={'sub': 4321, 'username': 'Sari', 'registered': '20200115083000'})
@mock.patch('directory.views.auth.exchange_code_for_token', return_value={'access_token': 'token'})
class HubungkanAkunWikimediaTest(TestCase):
    def test_menghubungkan_akun_menggabungkan_akun_bayangan(self, *_):
        bayangan = buat_bayangan('Sari')
        kg = buat_kegiatan()
        KegiatanAnggota.objects.create(kegiatan=kg, member=bayangan, status=TERVERIFIKASI, dari_meta=True)
        member = buat_anggota('Sari Asli', email='sari@contoh.org')
        session = self.client.session
        session.update({'member_id': member.pk, 'oauth_state': 'abc', 'linking_member_id': member.pk})
        session.save()

        resp = self.client.get('/oauth/callback/', {'code': 'kode', 'state': 'abc'})

        self.assertRedirects(resp, '/profil/', fetch_redirect_response=False)
        member.refresh_from_db()
        self.assertEqual((member.wikimedia_username, member.wikimedia_userid), ('Sari', '4321'))
        self.assertEqual(member.registered_at, datetime(2020, 1, 15, 8, 30, tzinfo=dt_timezone.utc))
        self.assertFalse(Member.objects.filter(pk=bayangan.pk).exists())
        self.assertEqual(KegiatanAnggota.objects.get().member, member)
