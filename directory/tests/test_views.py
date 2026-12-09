from datetime import date
from unittest import mock

from django.contrib.messages import get_messages
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from directory.models import Kegiatan, Komunitas, KomunitasAnggota, Member

from .utils import buat_admin, buat_anggota, buat_kegiatan, masuk, waktu


class AksiSinkronTest(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = buat_admin()
        masuk(self.client, self.admin)

    @mock.patch('directory.views.kegiatan.sinkron_kegiatan', return_value={'baru': 2, 'diperbarui': 1, 'tetap': 5})
    def test_sinkron_kegiatan_hanya_lewat_post(self, sinkron):
        self.client.get('/kegiatan/sinkron/')
        sinkron.assert_not_called()

        resp = self.client.post('/kegiatan/sinkron/')
        sinkron.assert_called_once()
        self.assertIn('2 kegiatan baru', str(list(get_messages(resp.wsgi_request))[0]))

    @mock.patch('directory.views.komunitas.sinkron_komunitas', return_value={'baru': 0, 'sudah_ada': 3})
    def test_sinkron_komunitas_hanya_lewat_post(self, sinkron):
        self.client.get('/komunitas/sinkron/')
        sinkron.assert_not_called()
        self.client.post('/komunitas/sinkron/')
        sinkron.assert_called_once()

    @mock.patch('directory.views.kegiatan.sinkron_kegiatan')
    def test_bukan_admin_tidak_bisa_sinkron(self, sinkron):
        masuk(self.client, buat_anggota())
        self.client.post('/kegiatan/sinkron/')
        sinkron.assert_not_called()

    @mock.patch('directory.views.profile.sync_contributions',
                return_value={'saved': 3, 'wikis_found': 1, 'wikis_synced': 1, 'errors': []})
    def test_sinkron_suntingan_hanya_lewat_post(self, sinkron):
        self.client.get('/profil/sinkron/')
        sinkron.assert_not_called()
        self.client.post('/profil/sinkron/')
        sinkron.assert_called_once()


class UbahKegiatanTest(TestCase):
    def setUp(self):
        self.admin = buat_admin()
        masuk(self.client, self.admin)
        self.kg = buat_kegiatan(
            'Kopdar Ambon', mulai=waktu(2026, 3, 1, 9, 0, 30), selesai=waktu(2026, 3, 1, 13),
            sumber=Kegiatan.SUMBER_OTOMATIS, lokasi='Ambon', deskripsi='Baris satu\nBaris dua', jenis_kegiatan='Kopdar',
        )

    def formulir(self, **ubah):
        """Isi formulir persis seperti yang dikirim browser dari halaman ubah kegiatan."""
        data = {
            'judul': self.kg.judul,
            'deskripsi': self.kg.deskripsi.replace('\n', '\r\n'),
            'lokasi': self.kg.lokasi,
            'jenis_kegiatan': self.kg.jenis_kegiatan,
            'tanggal_mulai': timezone.localtime(self.kg.tanggal_mulai).strftime('%Y-%m-%dT%H:%M'),
            'tanggal_selesai': timezone.localtime(self.kg.tanggal_selesai).strftime('%Y-%m-%dT%H:%M'),
        }
        data.update(ubah)
        return self.client.post(f'/admin/kegiatan/{self.kg.kode}/edit/', data)

    def test_simpan_tanpa_perubahan_tidak_mengunci_apa_pun(self):
        self.formulir()
        self.kg.refresh_from_db()
        self.assertEqual(self.kg.field_dikunci, [])
        self.assertEqual(self.kg.tanggal_mulai, waktu(2026, 3, 1, 9, 0, 30))

    def test_hanya_field_yang_diubah_yang_dikunci(self):
        self.formulir(lokasi='Gedung Siwalima, Ambon', tanggal_selesai='2026-03-01T15:00')
        self.kg.refresh_from_db()
        self.assertEqual(self.kg.lokasi, 'Gedung Siwalima, Ambon')
        self.assertEqual(self.kg.tanggal_selesai, waktu(2026, 3, 1, 15))
        self.assertEqual(sorted(self.kg.field_dikunci), ['lokasi', 'tanggal_selesai'])

    def test_kunci_bertambah_tidak_menggantikan(self):
        self.formulir(lokasi='Gedung Siwalima')
        self.formulir(judul='Kopdar Ambon Raya')
        self.kg.refresh_from_db()
        self.assertEqual(sorted(self.kg.field_dikunci), ['judul', 'lokasi'])

    def test_menambah_komunitas_mengunci_komunitas(self):
        kom = Komunitas.objects.create(slug='wiki-ambon', nama_komunitas='Wiki Ambon')
        self.client.post(f'/admin/kegiatan/{self.kg.kode}/edit/', {'_add_komunitas': '1', 'new_komunitas_id': kom.pk})
        self.kg.refresh_from_db()
        self.assertEqual(self.kg.field_dikunci, ['komunitas'])

    def test_kegiatan_dari_halaman_komunitas_mengunci_komunitas(self):
        kom = Komunitas.objects.create(slug='wiki-ambon', nama_komunitas='Wiki Ambon')
        self.client.post(f'/admin/komunitas/{kom.slug}/edit/', {'_add_kegiatan': '1', 'new_kegiatan_id': self.kg.pk})
        self.kg.refresh_from_db()
        self.assertEqual(list(self.kg.komunitas.all()), [kom])
        self.assertEqual(self.kg.field_dikunci, ['komunitas'])


class DaftarKegiatanTest(TestCase):
    def setUp(self):
        masuk(self.client, buat_anggota())
        buat_kegiatan('Maret A', mulai=waktu(2026, 3, 2, 9))
        buat_kegiatan('Maret B', mulai=waktu(2026, 3, 20, 9))
        buat_kegiatan('Juni', mulai=waktu(2026, 6, 1, 9))
        buat_kegiatan('Tahun lalu', mulai=waktu(2025, 11, 1, 9))
        buat_kegiatan('Catatan anggota', mulai=waktu(2026, 6, 2, 9), sumber=Kegiatan.SUMBER_ANGGOTA)

    def test_dibagi_per_tahun_dan_bulan(self):
        resp = self.client.get('/kegiatan/', {'tahun': 2026})

        self.assertEqual(resp.context['tahun'], 2026)
        self.assertEqual([(t['tahun'], t['jumlah']) for t in resp.context['per_tahun']], [(2026, 3), (2025, 1)])
        per_bulan = [(b, n, [k.judul for k in daftar]) for b, n, daftar in resp.context['per_bulan']]
        self.assertEqual(per_bulan, [
            (date(2026, 6, 1), 1, ['Juni']),
            (date(2026, 3, 1), 2, ['Maret B', 'Maret A']),
        ])

    def test_tahun_tanpa_kegiatan_beralih_ke_tahun_terbaru(self):
        with mock.patch('directory.views.kegiatan.timezone.localdate', return_value=date(2030, 1, 1)):
            resp = self.client.get('/kegiatan/')
        self.assertEqual(resp.context['tahun'], 2026)
        self.assertEqual(self.client.get('/kegiatan/', {'tahun': 'abc'}).status_code, 200)

    def test_memilih_tahun_lain(self):
        resp = self.client.get('/kegiatan/', {'tahun': 2025})
        self.assertEqual([k.judul for _, _, daftar in resp.context['per_bulan'] for k in daftar], ['Tahun lalu'])


class DetailKomunitasTest(TestCase):
    def test_anggota_tampil_dengan_ketersediaan_kecuali_akun_impor(self):
        kom = Komunitas.objects.create(slug='wiki-ambon', nama_komunitas='Wiki Ambon')
        sibuk = buat_anggota('Sari', availability='sibuk')
        impor = buat_anggota('Budi', auth_method=Member.AUTH_IMPORT)
        for m in (sibuk, impor):
            KomunitasAnggota.objects.create(member=m, komunitas=kom)
        masuk(self.client, sibuk)
        resp = self.client.get('/komunitas/wiki-ambon/')
        self.assertContains(resp, '>Sibuk</span>', count=1)
        self.assertContains(resp, 'class="avail ', count=1)
