from datetime import date

from django.contrib.messages import get_messages
from django.test import TestCase

from directory.models import AkunMedsos, Komunitas, RekapMedsos, UnggahanMedsos

from .utils import buat_admin, buat_anggota, masuk


class MedsosTestCase(TestCase):
    def setUp(self):
        self.admin = buat_admin()
        masuk(self.client, self.admin)
        self.komunitas = Komunitas.objects.create(slug='wiki-bandung', nama_komunitas='Wikimedia Bandung')
        self.akun = AkunMedsos.objects.create(komunitas=self.komunitas, platform='instagram', nama_akun='@wikibandung')

    def unggah(self, tanggal, **isian):
        data = {'komunitas': self.komunitas.pk, 'tanggal': tanggal, 'judul': 'Flyer Kopdar',
                'jenis_konten': 'Flyer Kegiatan', 'likes': '10', 'komentar': '2',
                'interaksi_admin': '1 balasan komentar', **isian}
        return self.client.post('/admin/medsos/unggahan/tambah/', data)

    def catat(self, bulan, followers, **catatan):
        return self.client.post(f'/admin/medsos/catatan/{self.komunitas.pk}/?bulan={bulan}',
                                {'followers': followers, **catatan})

    def daftar(self, bulan):
        return self.client.get('/admin/medsos/', {'bulan': bulan}).context['komunitas_list']


class AksesTest(MedsosTestCase):
    def test_hanya_pengurus(self):
        masuk(self.client, buat_anggota())
        for url in ['/admin/medsos/', '/admin/medsos/unggahan/tambah/', '/admin/medsos/akun/',
                    f'/admin/medsos/catatan/{self.komunitas.pk}/']:
            with self.subTest(url=url):
                self.assertRedirects(self.client.get(url), '/', fetch_redirect_response=False)

    def test_halaman_terbuka(self):
        self.unggah('2026-06-01')
        u = UnggahanMedsos.objects.get()
        for url in ['/admin/medsos/', '/admin/medsos/?bulan=2026-06&q=bandung',
                    f'/admin/medsos/?komunitas={self.komunitas.pk}', '/admin/medsos/?komunitas=bukan',
                    '/admin/medsos/?bulan=bukan-bulan', '/admin/medsos/unggahan/tambah/',
                    f'/admin/medsos/unggahan/tambah/?komunitas={self.komunitas.pk}&bulan=2026-06',
                    f'/admin/medsos/unggahan/{u.pk}/ubah/', f'/admin/medsos/catatan/{self.komunitas.pk}/',
                    '/admin/medsos/akun/', '/admin/medsos/akun/tambah/', f'/admin/medsos/akun/{self.akun.pk}/ubah/',
                    f'/admin/komunitas/{self.komunitas.slug}/']:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)


class AkunTest(MedsosTestCase):
    def test_tambah_akun(self):
        resp = self.client.post('/admin/medsos/akun/tambah/', {
            'komunitas': self.komunitas.pk, 'platform': 'facebook', 'nama_akun': 'Wikimedia Bandung',
            'tautan': 'https://facebook.com/wikibandung'})
        self.assertRedirects(resp, '/admin/medsos/akun/', fetch_redirect_response=False)
        self.assertEqual(self.komunitas.akun_medsos.count(), 2)

    def test_akun_ganda_ditolak_tanpa_galat(self):
        resp = self.client.post('/admin/medsos/akun/tambah/', {
            'komunitas': self.komunitas.pk, 'platform': 'instagram', 'nama_akun': '@wikibandung'})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('sudah ada', str(list(get_messages(resp.wsgi_request))[0]))
        self.assertEqual(AkunMedsos.objects.count(), 1)

    def test_hapus_akun_tidak_menghapus_catatan_komunitas(self):
        self.unggah('2026-06-01')
        self.catat('2026-06', '100')
        self.client.post(f'/admin/medsos/akun/{self.akun.pk}/ubah/', {'aksi': 'hapus'})
        self.assertFalse(AkunMedsos.objects.exists())
        self.assertTrue(UnggahanMedsos.objects.exists() and RekapMedsos.objects.exists())


class UnggahanDanCatatanTest(MedsosTestCase):
    def test_unggahan_masuk_ke_bulan_sesuai_tanggal(self):
        self.unggah('2026-06-01', likes='12')
        self.unggah('2026-06-23', likes='33', komentar='')
        resp = self.unggah('2026-07-05', likes='140')
        self.assertRedirects(resp, f'/admin/medsos/?bulan=2026-07#kom-{self.komunitas.pk}',
                             fetch_redirect_response=False)

        [kom] = self.daftar('2026-06')
        self.assertEqual([(u.likes, u.komentar) for u in kom.unggahan_bulan], [(12, 2), (33, 0)])

    def test_satu_unggahan_bisa_punya_tautan_beberapa_platform(self):
        self.unggah('2026-11-02', judul='Flyer WikiLatih Wikipedia',
                    tautan_instagram='https://instagram.com/p/abc', tautan_facebook='https://facebook.com/123',
                    tautan_x='')
        u = UnggahanMedsos.objects.get()
        self.assertEqual(u.tautan, {'instagram': 'https://instagram.com/p/abc', 'facebook': 'https://facebook.com/123'})
        self.assertEqual(u.daftar_tautan, [('Instagram', 'https://instagram.com/p/abc'),
                                           ('Facebook', 'https://facebook.com/123')])

    def test_saring_per_komunitas(self):
        lain = Komunitas.objects.create(slug='wiki-banjar', nama_komunitas='Wikimedia Banjar')
        AkunMedsos.objects.create(komunitas=lain, platform='instagram', nama_akun='@wikibanjar')
        self.assertEqual(len(self.daftar('2026-06')), 2)
        resp = self.client.get('/admin/medsos/', {'bulan': '2026-06', 'komunitas': lain.pk})
        self.assertEqual([k.pk for k in resp.context['komunitas_list']], [lain.pk])

    def test_unggahan_tanpa_judul_atau_komunitas_ditolak(self):
        self.unggah('2026-06-01', judul='')
        self.unggah('2026-06-01', komunitas='')
        self.assertFalse(UnggahanMedsos.objects.exists())

    def test_followers_dan_kenaikan_dari_bulan_tercatat_sebelumnya(self):
        self.catat('2026-06', '1.968', catatan_komunitas='(+) Jenis konten beragam')
        self.catat('2026-08', '2004', catatan_komunikasi='Ucapan hari penting terlalu monoton')

        rekap = RekapMedsos.objects.get(bulan=date(2026, 6, 1))
        self.assertEqual((rekap.followers, rekap.catatan_komunitas, rekap.diubah_oleh),
                         (1968, '(+) Jenis konten beragam', self.admin))
        [kom] = self.daftar('2026-08')
        self.assertEqual((kom.followers, kom.kenaikan), (2004, 36))
        self.assertEqual(kom.rekap_bulan.catatan_komunikasi, 'Ucapan hari penting terlalu monoton')
        [kom] = self.daftar('2026-06')
        self.assertEqual((kom.followers, kom.kenaikan), (1968, None))

    def test_ubah_dan_hapus_unggahan(self):
        self.unggah('2026-06-01')
        u = UnggahanMedsos.objects.get()
        self.client.post(f'/admin/medsos/unggahan/{u.pk}/ubah/', {
            'komunitas': self.komunitas.pk, 'tanggal': '2026-06-02', 'judul': 'Flyer Kopdar Daring',
            'likes': '25', 'komentar': '0', 'interaksi_admin': '6 likes admin'})
        u.refresh_from_db()
        self.assertEqual((u.tanggal, u.judul, u.likes, u.interaksi_admin),
                         (date(2026, 6, 2), 'Flyer Kopdar Daring', 25, '6 likes admin'))

        self.client.post(f'/admin/medsos/unggahan/{u.pk}/ubah/', {'aksi': 'hapus'})
        self.assertFalse(UnggahanMedsos.objects.exists())

    def test_saran_jenis_konten_dari_yang_pernah_dipakai(self):
        self.unggah('2026-06-01', jenis_konten='Kuis Wiki')
        saran = self.client.get('/admin/medsos/unggahan/tambah/').context['saran_jenis']
        self.assertIn('Kuis Wiki', saran)
        self.assertIn('Flyer Kegiatan', saran)
