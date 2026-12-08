from datetime import timedelta

from django.test import TestCase

from directory.models import Kegiatan, KegiatanAnggota, Komunitas, KomunitasAnggota, KomunitasAnggotaPending, Member

from .utils import buat_anggota, buat_kegiatan, masuk, waktu


class CatatKegiatanTest(TestCase):
    def setUp(self):
        self.member = buat_anggota('Sari')
        masuk(self.client, self.member)

    def test_kegiatan_resmi_tidak_dibatasi_jumlahnya(self):
        awal = waktu(2026, 1, 1, 9)
        Kegiatan.objects.bulk_create([
            Kegiatan(kode=f'KGT-UJI-{i:04d}', judul=f'Kegiatan {i}', tanggal_mulai=awal + timedelta(days=i),
                     tanggal_selesai=awal + timedelta(days=i), sumber=Kegiatan.SUMBER_OTOMATIS)
            for i in range(200)
        ])
        daftar = self.client.get('/profil/kegiatan/catat/').context['wmid_kegiatan']
        self.assertEqual(len(daftar), 200)

    def test_klaim_kegiatan_resmi(self):
        kg = buat_kegiatan(sumber=Kegiatan.SUMBER_OTOMATIS)
        self.client.post('/profil/kegiatan/catat/', {'kegiatan_id': kg.pk, 'role': 'panitia'})
        ka = KegiatanAnggota.objects.get()
        self.assertEqual((ka.kegiatan, ka.role, ka.status), (kg, 'panitia', KegiatanAnggota.STATUS_MENUNGGU))

    def test_id_kegiatan_tidak_valid_tidak_error(self):
        for nilai in ['abc', '999999']:
            with self.subTest(kegiatan_id=nilai):
                resp = self.client.post('/profil/kegiatan/catat/', {'kegiatan_id': nilai})
                self.assertRedirects(resp, '/profil/kegiatan/catat/', fetch_redirect_response=False)
        self.assertFalse(KegiatanAnggota.objects.exists())

    def test_kegiatan_lain_tanggalnya_waktu_lokal_dan_komunitas_tidak_valid_diabaikan(self):
        kom = Komunitas.objects.create(slug='wiki-ambon', nama_komunitas='Wiki Ambon')
        self.client.post('/profil/kegiatan/catat/', {
            'judul': 'Edit-a-thon kampus', 'tanggal_mulai': '2026-05-02', 'tanggal_selesai': '2026-05-03',
            'komunitas_id': [str(kom.pk), 'abc'],
        })
        kg = Kegiatan.objects.get(judul='Edit-a-thon kampus')
        self.assertEqual((kg.sumber, kg.tanggal_mulai, kg.tanggal_selesai),
                         (Kegiatan.SUMBER_ANGGOTA, waktu(2026, 5, 2), waktu(2026, 5, 3)))
        self.assertEqual(list(kg.komunitas.all()), [kom])


class KembaliSetelahAksiKomunitasTest(TestCase):
    def setUp(self):
        self.member = buat_anggota('Sari')
        self.komunitas = Komunitas.objects.create(slug='wiki-ambon', nama_komunitas='Wiki Ambon')
        masuk(self.client, self.member)

    def test_next_di_situs_ini_diikuti(self):
        resp = self.client.post(f'/komunitas/{self.komunitas.slug}/join/', {'next': '/profil/edit/#komunitas'})
        self.assertRedirects(resp, '/profil/edit/#komunitas', fetch_redirect_response=False)

    def test_next_ke_situs_luar_diabaikan(self):
        for nilai in ['https://contoh-jahat.com/', '//contoh-jahat.com/']:
            with self.subTest(next=nilai):
                KomunitasAnggotaPending.objects.all().delete()
                resp = self.client.post(f'/komunitas/{self.komunitas.slug}/join/', {'next': nilai})
                self.assertRedirects(resp, '/profil/', fetch_redirect_response=False)

    def test_tanpa_next_kembali_ke_halaman_default(self):
        KomunitasAnggota.objects.create(member=self.member, komunitas=self.komunitas)
        resp = self.client.post(f'/komunitas/{self.komunitas.slug}/leave/')
        self.assertRedirects(resp, '/profil/', fetch_redirect_response=False)
        resp = self.client.post(f'/komunitas/{self.komunitas.slug}/cancel-pending/')
        self.assertRedirects(resp, '/profil/edit/#komunitas', fetch_redirect_response=False)


class BerandaTest(TestCase):
    def test_beranda_untuk_tamu_dan_anggota(self):
        resp = self.client.get('/')
        self.assertContains(resp, 'Daftar sekarang')
        masuk(self.client, buat_anggota('Sari'))
        self.assertContains(self.client.get('/'), 'Buka profil saya')

    def test_tempat_foto_kosong_hanya_terlihat_pengurus(self):
        self.assertNotContains(self.client.get('/'), 'Tempat foto kegiatan WMID')
        masuk(self.client, Member.objects.create(role=Member.ROLE_ADMIN, display_name='Admin'))
        self.assertContains(self.client.get('/'), 'Tempat foto kegiatan WMID')
