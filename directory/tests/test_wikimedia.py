from itertools import chain, repeat
from unittest import mock

import requests
from django.test import SimpleTestCase, TestCase

from directory import wikimedia
from directory.sinkron import sinkron_semua_suntingan

from .utils import buat_anggota


def respons(status, data=None, headers=None):
    resp = mock.Mock(status_code=status, headers=headers or {})
    resp.json.return_value = data or {}
    if status >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(f'{status} Client Error', response=resp)
    else:
        resp.raise_for_status.return_value = None
    return resp


@mock.patch('directory.wikimedia.time.sleep')
class ApiGetTest(SimpleTestCase):
    def test_coba_ulang_setelah_429_sesuai_retry_after(self, tidur):
        jawaban = [respons(429, headers={'Retry-After': '7'}), respons(200, {'ok': 1})]
        with mock.patch('directory.wikimedia.requests.get', side_effect=jawaban) as get:
            self.assertEqual(wikimedia._api_get('https://contoh.org/w/api.php', {}, coba_ulang=3), {'ok': 1})
        self.assertEqual(get.call_count, 2)
        tidur.assert_any_call(7.0)

    def test_menyerah_setelah_batas_coba_ulang(self, tidur):
        with mock.patch('directory.wikimedia.requests.get', return_value=respons(429)) as get:
            with self.assertRaises(requests.HTTPError):
                wikimedia._api_get('https://contoh.org/w/api.php', {}, coba_ulang=3)
        self.assertEqual(get.call_count, 4)

    def test_tanpa_coba_ulang_langsung_gagal(self, tidur):
        with mock.patch('directory.wikimedia.requests.get', return_value=respons(429)) as get:
            with self.assertRaises(requests.HTTPError):
                wikimedia._api_get('https://contoh.org/w/api.php', {})
        self.assertEqual(get.call_count, 1)

    def test_retry_after_dibatasi(self, tidur):
        jawaban = [respons(429, headers={'Retry-After': '3600'}), respons(200)]
        with mock.patch('directory.wikimedia.requests.get', side_effect=jawaban):
            wikimedia._api_get('https://contoh.org/w/api.php', {}, coba_ulang=1)
        tidur.assert_any_call(wikimedia.TUNGGU_MAKS)


WIKIS = ([{'wiki': f'w{i}', 'url': f'https://w{i}.org', 'editcount': 1} for i in range(3)], 3)


class SyncContributionsTest(TestCase):
    def setUp(self):
        self.member = buat_anggota('Sari', wikimedia_username='Sari')

    def test_interaktif_berhenti_setelah_batas_waktu(self):
        # tenggat dihitung di 0; wiki pertama di 0 detik, wiki berikutnya sudah lewat 25 detik
        jam = chain([0, 0], repeat(30))
        with mock.patch('directory.wikimedia.fetch_user_wikis', return_value=WIKIS), \
             mock.patch('directory.wikimedia.fetch_contributions_from_url', return_value=[]) as ambil, \
             mock.patch('directory.wikimedia.time.monotonic', side_effect=lambda: next(jam)):
            hasil = wikimedia.sync_contributions(self.member)
        self.assertEqual(ambil.call_count, 1)
        self.assertEqual(hasil['wikis_synced'], 1)
        self.member.refresh_from_db()
        self.assertIsNotNone(self.member.last_synced_at)

    def test_429_di_satu_wiki_menghentikan_sinkron(self):
        galat = requests.HTTPError('429', response=mock.Mock(status_code=429))
        with mock.patch('directory.wikimedia.fetch_user_wikis', return_value=WIKIS), \
             mock.patch('directory.wikimedia.fetch_contributions_from_url', side_effect=galat) as ambil:
            with self.assertRaises(requests.HTTPError):
                wikimedia.sync_contributions(self.member)
        self.assertEqual(ambil.call_count, 1)

    def test_sabar_memakai_coba_ulang(self):
        with mock.patch('directory.wikimedia.fetch_user_wikis', return_value=WIKIS) as daftar, \
             mock.patch('directory.wikimedia.fetch_contributions_from_url', return_value=[]) as ambil:
            wikimedia.sync_contributions(self.member, sabar=True)
        daftar.assert_called_once_with('Sari', wikimedia.COBA_ULANG)
        self.assertEqual(ambil.call_count, 3)
        self.assertEqual(ambil.call_args.kwargs['coba_ulang'], wikimedia.COBA_ULANG)


class SinkronSuntinganTest(TestCase):
    def test_berhenti_bila_masih_dibatasi(self):
        for nama in ('A', 'B', 'C'):
            buat_anggota(nama, wikimedia_username=nama)
        galat = requests.HTTPError('429', response=mock.Mock(status_code=429))
        with mock.patch('directory.sinkron.sync_contributions', side_effect=galat) as sync:
            hasil = sinkron_semua_suntingan()
        self.assertEqual(sync.call_count, 1)
        self.assertEqual(hasil, {'anggota': 0, 'gagal': 3})

    def test_galat_lain_tidak_menghentikan(self):
        for nama in ('A', 'B'):
            buat_anggota(nama, wikimedia_username=nama)
        with mock.patch('directory.sinkron.sync_contributions',
                        side_effect=[requests.ConnectionError(), {}]) as sync:
            hasil = sinkron_semua_suntingan()
        self.assertEqual(sync.call_count, 2)
        self.assertEqual(hasil, {'anggota': 1, 'gagal': 1})
