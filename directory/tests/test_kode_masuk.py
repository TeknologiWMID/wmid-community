from datetime import timedelta
from unittest import mock

from django.contrib.auth.hashers import make_password
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from directory.models import KodeMasuk, LogAktivitas

from .utils import buat_anggota, kode_dari_email, masuk_lewat_kode

SARI = {'email': 'sari@contoh.org', 'password': 'sandisari1'}


def _langsung(fungsi):
    fungsi()


@override_settings(EMAIL_AKTIF=True)
@mock.patch('directory.surel._jalankan_latar', _langsung)
class KodeMasukTest(TestCase):
    def setUp(self):
        self.anggota = buat_anggota('Sari', email='sari@contoh.org', password_hash=make_password('sandisari1'))

    def masuk_sandi(self, client=None):
        return (client or self.client).post('/masuk/', SARI)

    def sudah_masuk(self, client=None):
        return (client or self.client).get('/profil/').status_code == 200

    def test_sandi_benar_meminta_kode(self):
        resp = self.masuk_sandi()
        self.assertRedirects(resp, '/masuk/kode/')
        self.assertFalse(self.sudah_masuk())
        self.assertEqual(mail.outbox[0].to, ['sari@contoh.org'])
        self.assertIn(kode_dari_email(), mail.outbox[0].subject)
        self.assertContains(self.client.get('/masuk/kode/'), 'sari@contoh.org')

    def test_kode_benar_masuk(self):
        self.masuk_sandi()
        resp = self.client.post('/masuk/kode/', {'kode': kode_dari_email()}, follow=True)
        self.assertContains(resp, 'Selamat datang kembali')
        self.assertTrue(self.sudah_masuk())
        self.assertIsNotNone(KodeMasuk.objects.get().dipakai)

    def test_kode_boleh_berspasi(self):
        self.masuk_sandi()
        kode = kode_dari_email()
        self.client.post('/masuk/kode/', {'kode': f'{kode[:3]} {kode[3:]}'})
        self.assertTrue(self.sudah_masuk())

    def test_kode_salah_lima_kali_hangus(self):
        self.masuk_sandi()
        benar = kode_dari_email()
        salah = '000000' if benar != '000000' else '111111'
        for _ in range(4):
            resp = self.client.post('/masuk/kode/', {'kode': salah})
        self.assertContains(resp, 'Sisa 1 kali percobaan')
        resp = self.client.post('/masuk/kode/', {'kode': salah}, follow=True)
        self.assertContains(resp, 'Kode salah terlalu banyak kali')
        self.client.post('/masuk/kode/', {'kode': benar})
        self.assertFalse(self.sudah_masuk())
        self.assertTrue(LogAktivitas.objects.filter(pesan__contains='hangus setelah 5 kali salah').exists())

    def test_kode_kedaluwarsa_setelah_10_menit(self):
        self.masuk_sandi()
        KodeMasuk.objects.update(dibuat=timezone.now() - timedelta(minutes=11))
        resp = self.client.post('/masuk/kode/', {'kode': kode_dari_email()}, follow=True)
        self.assertContains(resp, 'sudah kedaluwarsa')
        self.assertFalse(self.sudah_masuk())

    def test_kode_hanya_berlaku_untuk_sesi_yang_memintanya(self):
        self.masuk_sandi()
        lain = Client()
        lain.post('/masuk/kode/', {'kode': kode_dari_email()})
        self.assertFalse(self.sudah_masuk(lain))

    def test_kirim_ulang_menghanguskan_kode_lama(self):
        self.masuk_sandi()
        lama = kode_dari_email()
        resp = self.client.post('/masuk/kode/kirim-ulang/', follow=True)
        self.assertContains(resp, 'Kode baru sudah dikirim')
        baru = kode_dari_email()
        if lama != baru:
            self.client.post('/masuk/kode/', {'kode': lama})
            self.assertFalse(self.sudah_masuk())
        self.client.post('/masuk/kode/', {'kode': baru})
        self.assertTrue(self.sudah_masuk())

    def test_maksimal_lima_kode_per_jam(self):
        self.masuk_sandi()
        for _ in range(5):
            resp = self.client.post('/masuk/kode/kirim-ulang/', follow=True)
        self.assertContains(resp, 'terlalu banyak kode')
        self.assertEqual(len(mail.outbox), 5)

    def test_perangkat_diingat_tidak_diminta_kode_lagi(self):
        masuk_lewat_kode(self.client, **SARI, ingat='1')
        self.client.get('/logout/')
        resp = self.masuk_sandi()
        self.assertRedirects(resp, '/profil/')
        self.assertEqual(len(mail.outbox), 1)

    def test_tanpa_centang_ingat_kode_diminta_lagi(self):
        masuk_lewat_kode(self.client, **SARI)
        self.client.get('/logout/')
        self.assertRedirects(self.masuk_sandi(), '/masuk/kode/')

    def test_perangkat_dilupakan_setelah_30_hari(self):
        with mock.patch('django.core.signing.time.time', return_value=timezone.now().timestamp() - 31 * 86400):
            masuk_lewat_kode(self.client, **SARI, ingat='1')
        self.client.get('/logout/')
        self.assertRedirects(self.masuk_sandi(), '/masuk/kode/')

    def test_ganti_sandi_melupakan_perangkat(self):
        masuk_lewat_kode(self.client, **SARI, ingat='1')
        self.client.get('/logout/')
        self.anggota.password_hash = make_password('sandibaru1')
        self.anggota.save()
        resp = self.client.post('/masuk/', {'email': 'sari@contoh.org', 'password': 'sandibaru1'})
        self.assertRedirects(resp, '/masuk/kode/')

    def test_cookie_perangkat_milik_anggota_lain_tidak_berlaku(self):
        buat_anggota('Budi', email='budi@contoh.org', password_hash=make_password('sandibudi1'))
        masuk_lewat_kode(self.client, **SARI, ingat='1')
        self.client.get('/logout/')
        resp = self.client.post('/masuk/', {'email': 'budi@contoh.org', 'password': 'sandibudi1'})
        self.assertRedirects(resp, '/masuk/kode/')

    def test_halaman_kode_tanpa_login_kembali_ke_masuk(self):
        self.assertRedirects(self.client.get('/masuk/kode/'), '/masuk/')


@override_settings(EMAIL_AKTIF=False)
class MasukTanpaEmailTest(TestCase):
    def test_tanpa_smtp_langsung_masuk(self):
        buat_anggota('Sari', email='sari@contoh.org', password_hash=make_password('sandisari1'))
        self.assertRedirects(self.client.post('/masuk/', SARI), '/profil/')


class BatasPercobaanTest(TestCase):
    def setUp(self):
        buat_anggota('Sari', email='sari@contoh.org', password_hash=make_password('sandisari1'))

    def test_ip_diambil_dari_entri_terakhir_x_forwarded_for(self):
        # Entri pertama bisa dipalsukan pengunjung; entri terakhir ditambahkan oleh proxy
        self.client.post('/masuk/', {'email': 'x@contoh.org', 'password': 'salah'},
                         HTTP_X_FORWARDED_FOR='1.1.1.1, 203.0.113.7')
        self.assertEqual(LogAktivitas.objects.get().ip, '203.0.113.7')

    def test_ganti_x_forwarded_for_palsu_tidak_lolos_batas_ip(self):
        for i in range(10):
            self.client.post('/masuk/', {'email': f'x{i}@contoh.org', 'password': 'salah'},
                             HTTP_X_FORWARDED_FOR=f'10.0.0.{i}, 203.0.113.7')
        resp = self.client.post('/masuk/', SARI, HTTP_X_FORWARDED_FOR='10.0.0.99, 203.0.113.7')
        self.assertContains(resp, 'Tunggu 1 menit')

    def test_batas_per_email_walau_ip_berganti(self):
        for i in range(10):
            self.client.post('/masuk/', {'email': 'sari@contoh.org', 'password': 'salah'}, REMOTE_ADDR=f'10.0.1.{i}')
        resp = self.client.post('/masuk/', SARI, REMOTE_ADDR='10.0.2.1')
        self.assertContains(resp, 'Tunggu 15 menit')
        self.assertEqual(self.client.get('/profil/').status_code, 302)

    def test_login_berhasil_mengosongkan_hitungan(self):
        for _ in range(9):
            self.client.post('/masuk/', {'email': 'sari@contoh.org', 'password': 'salah'})
        self.client.post('/masuk/', SARI)
        self.client.get('/logout/')
        resp = self.client.post('/masuk/', {'email': 'sari@contoh.org', 'password': 'salah'})
        self.assertContains(resp, 'tidak cocok')
