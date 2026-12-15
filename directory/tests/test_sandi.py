import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth.hashers import check_password, make_password
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from directory.models import LogAktivitas, Member, TokenResetSandi

from .utils import buat_anggota, masuk_lewat_kode


def _langsung(fungsi):
    fungsi()


@override_settings(EMAIL_AKTIF=True)
@mock.patch('directory.surel._jalankan_latar', _langsung)
class LupaSandiTest(TestCase):
    def setUp(self):
        self.anggota = buat_anggota('Sari', email='sari@contoh.org', password_hash=make_password('sandilama1'))

    def minta(self, email='sari@contoh.org'):
        return self.client.post('/lupa-sandi/', {'email': email}, follow=True)

    def token_dari_email(self):
        return re.search(r'/lupa-sandi/([\w-]+)/', mail.outbox[-1].body).group(1)

    def test_email_terdaftar_dikirimi_tautan(self):
        resp = self.minta('SARI@contoh.org ')
        self.assertContains(resp, 'Kalau email itu terdaftar')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['sari@contoh.org'])
        self.assertIn('http://testserver/lupa-sandi/', mail.outbox[0].body)
        # Token tidak disimpan apa adanya
        self.assertNotEqual(TokenResetSandi.objects.get().token_hash, self.token_dari_email())

    def test_email_tidak_terdaftar_dijawab_sama_tanpa_email(self):
        resp = self.minta('tidakada@contoh.org')
        self.assertContains(resp, 'Kalau email itu terdaftar')
        self.assertEqual(len(mail.outbox), 0)

    def test_maksimal_tiga_permintaan_per_jam(self):
        for _ in range(4):
            resp = self.minta()
        self.assertContains(resp, 'Kalau email itu terdaftar')
        self.assertEqual(len(mail.outbox), 3)
        self.assertTrue(LogAktivitas.objects.filter(kategori='keamanan', pesan__contains='ditolak').exists())

    def test_permintaan_lebih_dari_sejam_lalu_tidak_dihitung(self):
        for _ in range(3):
            self.minta()
        TokenResetSandi.objects.update(dibuat=timezone.now() - timedelta(minutes=61))
        self.minta()
        self.assertEqual(len(mail.outbox), 4)

    def test_ganti_sandi_lewat_tautan(self):
        self.minta()
        token = self.token_dari_email()
        self.assertContains(self.client.get(f'/lupa-sandi/{token}/'), 'sari@contoh.org')
        resp = self.client.post(f'/lupa-sandi/{token}/', {'password': 'sandibaru1', 'password2': 'sandibaru1'},
                                follow=True)
        self.assertContains(resp, 'Kata sandi sudah diganti')
        self.anggota.refresh_from_db()
        self.assertTrue(check_password('sandibaru1', self.anggota.password_hash))
        self.assertTrue(masuk_lewat_kode(self.client, 'sari@contoh.org', 'sandibaru1').url.endswith('/profil/'))

    def test_tautan_sekali_pakai_dan_tautan_lain_ikut_hangus(self):
        self.minta()
        token1 = self.token_dari_email()
        self.minta()
        token2 = self.token_dari_email()
        self.client.post(f'/lupa-sandi/{token2}/', {'password': 'sandibaru1', 'password2': 'sandibaru1'})
        for token in (token1, token2):
            resp = self.client.post(f'/lupa-sandi/{token}/', {'password': 'sandilain1', 'password2': 'sandilain1'},
                                    follow=True)
            self.assertContains(resp, 'sudah tidak berlaku')
        self.anggota.refresh_from_db()
        self.assertTrue(check_password('sandibaru1', self.anggota.password_hash))

    def test_tautan_kedaluwarsa_setelah_satu_jam(self):
        self.minta()
        token = self.token_dari_email()
        TokenResetSandi.objects.update(dibuat=timezone.now() - timedelta(minutes=61))
        self.assertContains(self.client.get(f'/lupa-sandi/{token}/', follow=True), 'sudah tidak berlaku')

    def test_membuka_tautan_tidak_menghabiskannya(self):
        self.minta()
        token = self.token_dari_email()
        self.client.get(f'/lupa-sandi/{token}/')
        self.assertIsNone(TokenResetSandi.objects.get().dipakai)

    def test_sandi_baru_tetap_divalidasi(self):
        self.minta()
        token = self.token_dari_email()
        resp = self.client.post(f'/lupa-sandi/{token}/', {'password': 'pendek', 'password2': 'pendek'})
        self.assertContains(resp, 'terlalu pendek')
        self.assertIsNone(TokenResetSandi.objects.get().dipakai)

    def test_sesi_lain_keluar_setelah_sandi_diganti(self):
        lain = Client()
        masuk_lewat_kode(lain, 'sari@contoh.org', 'sandilama1')
        self.assertEqual(lain.get('/profil/').status_code, 200)
        self.minta()
        self.client.post(f'/lupa-sandi/{self.token_dari_email()}/',
                         {'password': 'sandibaru1', 'password2': 'sandibaru1'})
        self.assertEqual(lain.get('/profil/').status_code, 302)

    def test_akun_impor_bisa_diklaim(self):
        impor = buat_anggota('Budi', email='budi@contoh.org', auth_method=Member.AUTH_IMPORT)
        self.minta('budi@contoh.org')
        self.client.post(f'/lupa-sandi/{self.token_dari_email()}/',
                         {'password': 'sandibaru1', 'password2': 'sandibaru1'})
        impor.refresh_from_db()
        self.assertEqual(impor.auth_method, Member.AUTH_EMAIL)
        self.assertTrue(LogAktivitas.objects.filter(pesan__contains='mengklaim akun hasil impor').exists())

    def test_tautan_lupa_sandi_tampil_di_halaman_masuk(self):
        self.assertContains(self.client.get('/masuk/'), 'Lupa kata sandi?')


@override_settings(EMAIL_AKTIF=False)
class EmailMatiTest(TestCase):
    def test_lupa_sandi_tidak_tersedia(self):
        self.assertEqual(self.client.get('/lupa-sandi/').status_code, 404)
        self.assertNotContains(self.client.get('/masuk/'), 'Lupa kata sandi?')

    def test_tes_email_menolak_saat_smtp_kosong(self):
        with self.assertRaises(CommandError):
            call_command('tes_email', 'a@contoh.org')


class SesiLamaTest(TestCase):
    def test_sesi_tanpa_sidik_tetap_masuk(self):
        anggota = buat_anggota('Sari', email='sari@contoh.org')
        session = self.client.session
        session['member_id'] = anggota.pk
        session.save()
        self.assertEqual(self.client.get('/profil/').status_code, 200)
        self.assertIn('sidik_sandi', self.client.session)


@override_settings(EMAIL_AKTIF=True)
class TesEmailTest(TestCase):
    def test_mengirim_email_uji(self):
        call_command('tes_email', 'a@contoh.org', stdout=mock.Mock())
        self.assertEqual(mail.outbox[0].to, ['a@contoh.org'])


class BersihkanTokenTest(TestCase):
    def test_token_lebih_dari_sehari_dihapus(self):
        anggota = buat_anggota('Sari')
        lama = TokenResetSandi.objects.create(member=anggota, token_hash='a' * 64)
        TokenResetSandi.objects.filter(pk=lama.pk).update(dibuat=timezone.now() - timedelta(days=2))
        TokenResetSandi.objects.create(member=anggota, token_hash='b' * 64)
        self.assertEqual(TokenResetSandi.bersihkan_lama(), 1)
        self.assertEqual(TokenResetSandi.objects.count(), 1)


class GantiSandiTest(TestCase):
    def setUp(self):
        self.anggota = buat_anggota('Sari', email='sari@contoh.org', password_hash=make_password('sandilama1'))
        self.client.post('/masuk/', {'email': 'sari@contoh.org', 'password': 'sandilama1'})

    def ganti(self, lama='sandilama1', baru='sandibaru1', ulang=None, **kwargs):
        return self.client.post('/profil/kata-sandi/', {'sandi_lama': lama, 'password': baru,
                                                        'password2': ulang or baru}, follow=True, **kwargs)

    def test_menu_ada_di_ubah_profil(self):
        self.assertContains(self.client.get('/profil/edit/'), '/profil/kata-sandi/')

    def test_ganti_sandi_tetap_masuk_dan_sesi_lain_keluar(self):
        lain = Client()
        lain.post('/masuk/', {'email': 'sari@contoh.org', 'password': 'sandilama1'})
        resp = self.ganti()
        self.assertContains(resp, 'Kata sandi sudah diganti')
        self.anggota.refresh_from_db()
        self.assertTrue(check_password('sandibaru1', self.anggota.password_hash))
        self.assertEqual(self.client.get('/profil/').status_code, 200)
        self.assertEqual(lain.get('/profil/').status_code, 302)
        self.assertTrue(LogAktivitas.objects.filter(pesan='Mengganti kata sandi').exists())

    def test_sandi_lama_salah_ditolak(self):
        resp = self.ganti(lama='salahsekali')
        self.assertContains(resp, 'Kata sandi lama tidak cocok')
        self.anggota.refresh_from_db()
        self.assertTrue(check_password('sandilama1', self.anggota.password_hash))

    def test_sandi_lama_salah_lima_kali_terkunci(self):
        for _ in range(5):
            self.ganti(lama='salahsekali')
        resp = self.ganti()
        self.assertContains(resp, 'Tunggu 15 menit')
        self.anggota.refresh_from_db()
        self.assertTrue(check_password('sandilama1', self.anggota.password_hash))

    def test_sandi_baru_divalidasi(self):
        self.assertContains(self.ganti(baru='pendek'), 'terlalu pendek')
        self.assertContains(self.ganti(ulang='beda12345'), 'tidak sama')

    def test_tautan_atur_ulang_yang_belum_dipakai_hangus(self):
        TokenResetSandi.objects.create(member=self.anggota, token_hash='a' * 64)
        self.ganti()
        self.assertIsNotNone(TokenResetSandi.objects.get().dipakai)

    def test_belum_masuk_diarahkan_ke_halaman_masuk(self):
        self.client.get('/logout/')
        self.assertRedirects(self.client.get('/profil/kata-sandi/'), '/masuk/')


@override_settings(EMAIL_AKTIF=True)
@mock.patch('directory.surel._jalankan_latar', _langsung)
class GantiSandiPerangkatTest(TestCase):
    def test_perangkat_ini_tetap_diingat_setelah_ganti_sandi(self):
        buat_anggota('Sari', email='sari@contoh.org', password_hash=make_password('sandilama1'))
        masuk_lewat_kode(self.client, 'sari@contoh.org', 'sandilama1', ingat='1')
        self.client.post('/profil/kata-sandi/', {'sandi_lama': 'sandilama1', 'password': 'sandibaru1',
                                                 'password2': 'sandibaru1'})
        self.client.get('/logout/')
        resp = self.client.post('/masuk/', {'email': 'sari@contoh.org', 'password': 'sandibaru1'})
        self.assertRedirects(resp, '/profil/', fetch_redirect_response=False)
