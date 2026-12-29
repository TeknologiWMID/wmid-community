import json

from django.contrib.messages import get_messages
from django.test import TestCase

from directory.models import (
    Kegiatan,
    KegiatanAnggota,
    Komunitas,
    KomunitasAnggota,
    KomunitasAnggotaPending,
    Member,
    SkippedExternalSlug,
)

from .utils import buat_admin, buat_anggota, buat_kegiatan, masuk, waktu


class AdminTestCase(TestCase):
    def setUp(self):
        self.admin = buat_admin()
        self.anggota = buat_anggota('Sari', email='sari@contoh.org', wikimedia_username='Sari')
        self.komunitas = Komunitas.objects.create(slug='wiki-ambon', nama_komunitas='Wiki Ambon')
        self.kegiatan = buat_kegiatan('Kopdar Ambon', jenis_kegiatan='Kopdar', mulai=waktu(2026, 3, 1, 9))
        self.kegiatan.komunitas.add(self.komunitas)
        KomunitasAnggota.objects.create(member=self.anggota, komunitas=self.komunitas)
        masuk(self.client, self.admin)

    def pesan(self, resp):
        return [str(m) for m in get_messages(resp.wsgi_request)]


class HalamanAdminTest(AdminTestCase):
    def halaman(self):
        return [
            '/admin/', '/admin/anggota/', '/admin/anggota/?q=sari&sort=kg-desc',
            f'/admin/anggota/{self.anggota.pk}/', f'/admin/anggota/{self.anggota.pk}/edit/',
            '/admin/komunitas/', '/admin/komunitas/?jenis=daerah&sort=nama',
            f'/admin/komunitas/{self.komunitas.slug}/', f'/admin/komunitas/{self.komunitas.slug}/edit/',
            '/admin/kegiatan/', '/admin/kegiatan/?q=kopdar&sort=peserta', '/admin/kegiatan/tambah/',
            f'/admin/kegiatan/{self.kegiatan.kode}/', f'/admin/kegiatan/{self.kegiatan.kode}/edit/',
            '/admin/verifikasi/', '/admin/log/', '/admin/log/?kategori=keamanan&periode=7-hari&q=x',
        ]

    def test_semua_halaman_terbuka_untuk_admin(self):
        for url in self.halaman():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_bukan_admin_dikembalikan_ke_beranda(self):
        masuk(self.client, self.anggota)
        for url in self.halaman():
            with self.subTest(url=url):
                self.assertRedirects(self.client.get(url), '/', fetch_redirect_response=False)

    def test_ringkasan_menghitung_data(self):
        Member.objects.create(email='impor@contoh.org', auth_method=Member.AUTH_IMPORT)
        KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=self.anggota)
        ctx = self.client.get('/admin/').context
        self.assertEqual((ctx['total_sukarelawan'], ctx['total_impor'], ctx['komunitas_aktif']), (2, 1, 1))
        self.assertEqual((ctx['menunggu_kegiatan'], ctx['menunggu_komunitas']), (1, 0))
        self.assertEqual(ctx['avail_aktif'], 2)
        self.assertEqual(len(ctx['chart_labels']), 12)

    def test_detail_komunitas_meringkas_jenis_kegiatan(self):
        buat_kegiatan('WikiLatih', jenis_kegiatan='WikiLatih').komunitas.add(self.komunitas)
        buat_kegiatan('Kopdar 2', jenis_kegiatan='Kopdar').komunitas.add(self.komunitas)
        ctx = self.client.get(f'/admin/komunitas/{self.komunitas.slug}/').context
        self.assertEqual(ctx['jenis_summary'], {'WikiLatih': 1, 'Kopdar': 2})

    def test_daftar_kegiatan_menghitung_peserta_menunggu_dan_bisa_diurutkan(self):
        lain = buat_kegiatan('Kegiatan lain')
        for nama in ('A', 'B'):
            KegiatanAnggota.objects.create(kegiatan=lain, member=buat_anggota(nama))
        KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=self.anggota,
                                       status=KegiatanAnggota.STATUS_TERVERIFIKASI)

        resp = self.client.get('/admin/kegiatan/', {'sort': 'menunggu'})

        baris = [(k.judul, k.peserta_count, k.peserta_menunggu) for k in resp.context['page_obj']]
        self.assertEqual(baris, [('Kegiatan lain', 0, 2), ('Kopdar Ambon', 1, 0)])
        self.assertNotContains(resp, 'Dari situs WMID')

    def test_daftar_komunitas_menghitung_per_jenis(self):
        k = self.client.get('/admin/komunitas/').context['page_obj'][0]
        self.assertEqual((k.anggota_count, k.kg_count, k.kg_kopdar, k.kg_wikilatih), (1, 1, 1, 0))

    def test_daftar_kegiatan_disaring_per_komunitas(self):
        buat_kegiatan('Kegiatan lain')
        resp = self.client.get('/admin/kegiatan/', {'komunitas': 'wiki-ambon'})
        self.assertEqual([k.judul for k in resp.context['page_obj']], ['Kopdar Ambon'])
        self.assertEqual([c['label'] for c in resp.context['saringan']], ['Wiki Ambon'])

    def test_cari_anggota_menurut_keahlian_dan_kontak(self):
        buat_anggota('Budi', skills='Fotografi, Wikidata', phone='081234567890')
        for q in ('wikidata', '0812345', 'sari@contoh'):
            nama = [m.display_name for m in self.client.get('/admin/anggota/', {'q': q}).context['page_obj']]
            self.assertEqual(nama, ['Sari'] if q == 'sari@contoh' else ['Budi'], q)

    def test_saringan_aktif_bisa_dilepas_satu_per_satu(self):
        resp = self.client.get('/admin/anggota/', {'q': 'sari', 'komunitas': 'wiki-ambon', 'sort': 'kg-desc',
                                                   'per': 50, 'page': 2})
        chips = {c['label']: c['url'] for c in resp.context['saringan']}
        self.assertEqual(list(chips), ['“sari”', 'Wiki Ambon'])
        self.assertEqual(chips['Wiki Ambon'], '?q=sari&sort=kg-desc&per=50')
        self.assertEqual(resp.context['url_hapus_semua'], '?sort=kg-desc&per=50')
        self.assertEqual(self.client.get('/admin/kegiatan/').context['saringan'], [])


class EksporAdminTest(AdminTestCase):
    def test_ekspor_anggota(self):
        rows = self.client.get('/admin/anggota/export/').json()['rows']
        sari = next(r for r in rows if r['email'] == 'sari@contoh.org')
        self.assertEqual((sari['komunitas'], sari['availability'], sari['role']), ('Wiki Ambon', 'Aktif', 'Anggota'))

    def test_ekspor_komunitas(self):
        [row] = self.client.get('/admin/komunitas/export/').json()['rows']
        self.assertEqual((row['nama_komunitas'], row['anggota_count'], row['kg_kopdar']), ('Wiki Ambon', 1, 1))

    def test_ekspor_kegiatan(self):
        KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=self.anggota,
                                       status=KegiatanAnggota.STATUS_TERVERIFIKASI)
        [row] = self.client.get('/admin/kegiatan/export/').json()['rows']
        self.assertEqual((row['judul'], row['komunitas'], row['peserta_count']), ('Kopdar Ambon', 'Wiki Ambon', 1))

    def test_ekspor_ditolak_untuk_bukan_admin(self):
        masuk(self.client, self.anggota)
        for url in ['/admin/anggota/export/', '/admin/komunitas/export/', '/admin/kegiatan/export/']:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)


class AksiAdminTest(AdminTestCase):
    def test_tambah_kegiatan_manual(self):
        resp = self.client.post('/admin/kegiatan/tambah/', {
            'judul': 'Rapat pengurus', 'tanggal_mulai': '2026-04-01T09:00', 'tanggal_selesai': '2026-04-01T11:00',
            'jenis_kegiatan': 'Rapat', 'komunitas': [self.komunitas.pk],
        })
        kg = Kegiatan.objects.get(judul='Rapat pengurus')
        self.assertRedirects(resp, f'/admin/kegiatan/{kg.kode}/', fetch_redirect_response=False)
        self.assertEqual((kg.sumber, kg.dibuat_oleh, kg.tanggal_mulai), (Kegiatan.SUMBER_ADMIN, self.admin, waktu(2026, 4, 1, 9)))

    def test_tambah_kegiatan_waktu_selesai_sebelum_mulai_ditolak(self):
        resp = self.client.post('/admin/kegiatan/tambah/', {
            'judul': 'Salah', 'tanggal_mulai': '2026-04-01T09:00', 'tanggal_selesai': '2026-04-01T08:00',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Kegiatan.objects.filter(judul='Salah').exists())

    def test_impor_peserta(self):
        rows = [{'nama': 'Baru', 'email': 'BARU@contoh.org', 'role': 'panitia'},
                {'nama': 'Sari', 'email': 'sari@contoh.org'}, {'nama': 'Tanpa email'}]
        resp = self.client.post(f'/admin/kegiatan/{self.kegiatan.kode}/import/',
                                json.dumps({'rows': rows}), content_type='application/json')
        self.assertEqual(resp.json(), {'ok': True, 'imported': 2, 'skipped_duplicate': 0, 'skipped_no_data': 1})
        baru = Member.objects.get(email='baru@contoh.org')
        self.assertEqual(baru.auth_method, Member.AUTH_IMPORT)
        self.assertEqual(self.kegiatan.peserta.get(member=baru).role, 'panitia')

    def test_ubah_anggota(self):
        lain = Komunitas.objects.create(slug='wiki-medan', nama_komunitas='Wiki Medan')
        riwayat = KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=self.anggota)
        self.client.post(f'/admin/anggota/{self.anggota.pk}/edit/', {
            'role': 'user', 'availability': 'sibuk', 'komunitas': [lain.pk],
            f'riwayat_{riwayat.pk}_status': 'terverifikasi', f'riwayat_{riwayat.pk}_role': 'pelatih',
        })
        self.anggota.refresh_from_db()
        riwayat.refresh_from_db()
        self.assertEqual(self.anggota.availability, 'sibuk')
        self.assertEqual(list(self.anggota.keanggotaan.values_list('komunitas__slug', flat=True)), ['wiki-medan'])
        self.assertEqual((riwayat.status, riwayat.role, riwayat.verified_by), ('terverifikasi', 'pelatih', self.admin))

    def test_admin_tidak_bisa_menurunkan_perannya_sendiri(self):
        resp = self.client.post(f'/admin/anggota/{self.admin.pk}/edit/', {'role': 'user'})
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_admin)
        self.assertIn('Kamu tidak bisa mengubah peranmu sendiri', self.pesan(resp)[0])

    def test_ubah_komunitas(self):
        self.client.post(f'/admin/komunitas/{self.komunitas.slug}/edit/', {
            'nama_komunitas': 'Wikimedia Ambon', 'jenis_komunitas': 'daerah', 'narahubung_id': self.anggota.pk,
        })
        self.komunitas.refresh_from_db()
        self.assertEqual((self.komunitas.nama_komunitas, self.komunitas.narahubung, self.komunitas.is_active),
                         ('Wikimedia Ambon', self.anggota, False))

    def test_verifikasi_riwayat_kegiatan(self):
        terima = KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=self.anggota)
        tolak = KegiatanAnggota.objects.create(kegiatan=buat_kegiatan('Lain'), member=self.anggota)
        self.client.post(f'/admin/kegiatan/verifikasi/{terima.pk}/', {'action': 'terima'})
        self.client.post(f'/admin/kegiatan/verifikasi/{tolak.pk}/', {'action': 'tolak'})
        terima.refresh_from_db()
        self.assertEqual((terima.status, terima.verified_by), (KegiatanAnggota.STATUS_TERVERIFIKASI, self.admin))
        self.assertFalse(KegiatanAnggota.objects.filter(pk=tolak.pk).exists())

    def test_verifikasi_permintaan_komunitas(self):
        lain = Komunitas.objects.create(slug='wiki-medan', nama_komunitas='Wiki Medan')
        gabung = KomunitasAnggotaPending.objects.create(member=self.anggota, komunitas=lain, tipe='gabung')
        keluar = KomunitasAnggotaPending.objects.create(member=self.anggota, komunitas=self.komunitas, tipe='keluar')
        self.client.post(f'/admin/komunitas/verifikasi/{gabung.pk}/', {'action': 'terima'})
        self.client.post(f'/admin/komunitas/verifikasi/{keluar.pk}/', {'action': 'terima'})
        self.assertEqual(list(self.anggota.keanggotaan.values_list('komunitas__slug', flat=True)), ['wiki-medan'])
        self.assertFalse(KomunitasAnggotaPending.objects.exists())

    def test_tambahkan_peserta_ke_kegiatan(self):
        url = f'/admin/kegiatan/{self.kegiatan.kode}/edit/'
        data = {'_add_peserta': '1', 'new_member_id': self.anggota.pk, 'role': 'narasumber', 'catatan': 'Sesi 1'}
        self.client.post(url, data)
        resp = self.client.post(url, {**data, 'role': 'juri'})
        ka = self.kegiatan.peserta.get()
        self.assertEqual((ka.member, ka.role, ka.catatan, ka.status, ka.verified_by),
                         (self.anggota, 'narasumber', 'Sesi 1', 'terverifikasi', self.admin))
        self.assertIn('sudah ada di daftar peserta', self.pesan(resp)[-1])

    def test_hapus_kegiatan_beserta_riwayat_dan_tidak_ditarik_ulang(self):
        self.kegiatan.external_slug = 'kopdar-ambon'
        self.kegiatan.save(update_fields=['external_slug'])
        KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=self.anggota, status='terverifikasi')
        url = f'/admin/kegiatan/{self.kegiatan.kode}/hapus/'

        self.assertRedirects(self.client.get(url), f'/admin/kegiatan/{self.kegiatan.kode}/edit/',
                             fetch_redirect_response=False)
        self.assertTrue(Kegiatan.objects.filter(pk=self.kegiatan.pk).exists())

        resp = self.client.post(url)
        self.assertRedirects(resp, '/admin/kegiatan/', fetch_redirect_response=False)
        self.assertFalse(Kegiatan.objects.filter(pk=self.kegiatan.pk).exists())
        self.assertFalse(KegiatanAnggota.objects.filter(member=self.anggota).exists())
        self.assertTrue(SkippedExternalSlug.objects.filter(slug='kopdar-ambon').exists())

    def test_anggota_biasa_tidak_bisa_menghapus_kegiatan(self):
        masuk(self.client, self.anggota)
        self.client.post(f'/admin/kegiatan/{self.kegiatan.kode}/hapus/')
        self.assertTrue(Kegiatan.objects.filter(pk=self.kegiatan.pk).exists())


class HapusAnggotaTest(AdminTestCase):
    def test_hapus_akun_beserta_riwayat_dan_kegiatan_buatannya(self):
        lain = buat_anggota('Lain', email='lain@contoh.org')
        KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=self.anggota)
        KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=lain)
        buatan = buat_kegiatan('Buatan Sari', sumber=Kegiatan.SUMBER_ANGGOTA, dibuat_oleh=self.anggota)
        KegiatanAnggota.objects.create(kegiatan=buatan, member=self.anggota)
        url = f'/admin/anggota/{self.anggota.pk}/hapus/'

        self.assertContains(self.client.get(f'/admin/anggota/{self.anggota.pk}/edit/'), buatan.kode)
        self.client.get(url)
        self.assertTrue(Member.objects.filter(pk=self.anggota.pk).exists())

        resp = self.client.post(url)
        self.assertRedirects(resp, '/admin/anggota/', fetch_redirect_response=False)
        self.assertFalse(Member.objects.filter(pk=self.anggota.pk).exists())
        self.assertFalse(Kegiatan.objects.filter(pk=buatan.pk).exists())
        self.assertTrue(Kegiatan.objects.filter(pk=self.kegiatan.pk).exists())
        self.assertTrue(KegiatanAnggota.objects.filter(member=lain).exists())
        self.assertFalse(KomunitasAnggota.objects.filter(komunitas=self.komunitas).exists())

    def test_akun_pengurus_tidak_bisa_dihapus(self):
        admin_lain = Member.objects.create(role=Member.ROLE_ADMIN, email='admin2@contoh.org')
        for target in (self.admin, admin_lain):
            self.client.post(f'/admin/anggota/{target.pk}/hapus/')
            self.assertTrue(Member.objects.filter(pk=target.pk).exists())

    def test_anggota_biasa_tidak_bisa_menghapus_akun(self):
        lain = buat_anggota('Lain', email='lain@contoh.org')
        masuk(self.client, self.anggota)
        self.client.post(f'/admin/anggota/{lain.pk}/hapus/')
        self.assertTrue(Member.objects.filter(pk=lain.pk).exists())
