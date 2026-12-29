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
            self.assertEqual(wikimedia._api_get('https://contoh.org/w/api.php', {}), {'ok': 1})
        self.assertEqual(get.call_count, 2)
        tidur.assert_any_call(7.0)

    def test_menyerah_setelah_batas_coba_ulang(self, tidur):
        with mock.patch('directory.wikimedia.requests.get', return_value=respons(429)) as get:
            with self.assertRaises(requests.HTTPError):
                wikimedia._api_get('https://contoh.org/w/api.php', {})
        self.assertEqual(get.call_count, wikimedia.COBA_ULANG + 1)

    def test_retry_after_dibatasi(self, tidur):
        jawaban = [respons(429, headers={'Retry-After': '3600'}), respons(200)]
        with mock.patch('directory.wikimedia.requests.get', side_effect=jawaban):
            wikimedia._api_get('https://contoh.org/w/api.php', {})
        tidur.assert_any_call(wikimedia.TUNGGU_MAKS)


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
