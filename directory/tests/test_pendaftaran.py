import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth.hashers import check_password
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from directory.models import KegiatanAnggota, Member, PendaftaranTertunda

from .utils import buat_anggota, buat_kegiatan

ISIAN = {'display_name': 'Sari', 'email': 'Sari@Contoh.org', 'password': 'sandisari1', 'password2': 'sandisari1'}


def _langsung(fungsi):
    fungsi()


@override_settings(EMAIL_AKTIF=True)
@mock.patch('directory.surel._jalankan_latar', _langsung)
class VerifikasiDaftarTest(TestCase):
    def daftar(self, **ubah):
        return self.client.post('/daftar/', {**ISIAN, **ubah}, follow=True)

    def token_dari_email(self):
        return re.search(r'/daftar/verifikasi/([\w-]+)/', mail.outbox[-1].body).group(1)

    def test_akun_belum_dibuat_sebelum_verifikasi(self):
        resp = self.daftar()
        self.assertContains(resp, 'Periksa emailmu')
        self.assertContains(resp, 'sari@contoh.org')
        self.assertFalse(Member.objects.exists())
        self.assertEqual(mail.outbox[0].to, ['sari@contoh.org'])
        # Belum masuk, dan tidak bisa masuk dengan sandi yang didaftarkan
        self.assertEqual(self.client.get('/profil/').status_code, 302)
        self.client.post('/masuk/', {'email': 'sari@contoh.org', 'password': 'sandisari1'})
        self.assertEqual(self.client.get('/profil/').status_code, 302)

    def test_klik_tautan_membuat_akun_dan_masuk(self):
        self.daftar()
        resp = self.client.get(f'/daftar/verifikasi/{self.token_dari_email()}/', follow=True)
        self.assertContains(resp, 'Akunmu sudah jadi')
        member = Member.objects.get()
        self.assertEqual((member.email, member.display_name, member.auth_method),
                         ('sari@contoh.org', 'Sari', Member.AUTH_EMAIL))
        self.assertTrue(check_password('sandisari1', member.password_hash))
        self.assertEqual(self.client.get('/profil/').status_code, 200)
        self.assertFalse(PendaftaranTertunda.objects.exists())

    def test_tautan_hanya_sekali_pakai(self):
        self.daftar()
        token = self.token_dari_email()
        self.client.get(f'/daftar/verifikasi/{token}/')
        self.client.get('/logout/')
        resp = self.client.get(f'/daftar/verifikasi/{token}/', follow=True)
        self.assertContains(resp, 'sudah dipakai atau kedaluwarsa')
        self.assertEqual(Member.objects.count(), 1)

    def test_tautan_kedaluwarsa_setelah_24_jam(self):
        self.daftar()
        PendaftaranTertunda.objects.update(dibuat=timezone.now() - timedelta(hours=25))
        resp = self.client.get(f'/daftar/verifikasi/{self.token_dari_email()}/', follow=True)
        self.assertContains(resp, 'sudah dipakai atau kedaluwarsa')
        self.assertFalse(Member.objects.exists())

    def test_pendaftaran_palsu_tidak_menghalangi_pemilik_email(self):
        self.daftar(display_name='Penyusup', password='sandipalsu1', password2='sandipalsu1')
        token_palsu = self.token_dari_email()
        self.client.session.flush()
        self.daftar()
        self.client.get(f'/daftar/verifikasi/{self.token_dari_email()}/')
        member = Member.objects.get()
        self.assertEqual(member.display_name, 'Sari')
        # Tautan pendaftaran lain untuk email yang sama ikut hangus
        self.client.get('/logout/')
        self.client.get(f'/daftar/verifikasi/{token_palsu}/')
        member.refresh_from_db()
        self.assertTrue(check_password('sandisari1', member.password_hash))

    def test_akun_impor_baru_diklaim_setelah_verifikasi(self):
        impor = buat_anggota('Sari Lama', email='sari@contoh.org', auth_method=Member.AUTH_IMPORT)
        KegiatanAnggota.objects.create(member=impor, kegiatan=buat_kegiatan(), status='terverifikasi')
        self.daftar()
        impor.refresh_from_db()
        self.assertEqual(impor.auth_method, Member.AUTH_IMPORT)
        resp = self.client.get(f'/daftar/verifikasi/{self.token_dari_email()}/', follow=True)
        self.assertContains(resp, '1 riwayat kegiatanmu yang lama sudah tersambung')
        impor.refresh_from_db()
        self.assertEqual((impor.auth_method, impor.display_name), (Member.AUTH_EMAIL, 'Sari'))
        self.assertEqual(Member.objects.count(), 1)

    def test_email_yang_sudah_punya_akun_ditolak(self):
        buat_anggota('Sari', email='sari@contoh.org')
        resp = self.daftar()
        self.assertContains(resp, 'Email ini sudah punya akun')
        self.assertEqual(len(mail.outbox), 0)

    def test_kirim_ulang(self):
        self.daftar()
        resp = self.client.post('/daftar/kirim-ulang/', follow=True)
        self.assertContains(resp, 'sudah dikirim ulang')
        self.assertEqual(len(mail.outbox), 2)
        # Tautan dari email pertama tetap berlaku
        token_pertama = re.search(r'/daftar/verifikasi/([\w-]+)/', mail.outbox[0].body).group(1)
        self.client.get(f'/daftar/verifikasi/{token_pertama}/')
        self.assertTrue(Member.objects.filter(email='sari@contoh.org').exists())

    def test_maksimal_tiga_email_per_jam(self):
        self.daftar()
        for _ in range(3):
            resp = self.client.post('/daftar/kirim-ulang/', follow=True)
        self.assertContains(resp, 'sudah dikirim beberapa kali')
        self.assertEqual(len(mail.outbox), 3)

    def test_kirim_ulang_tanpa_pendaftaran_kembali_ke_formulir(self):
        resp = self.client.post('/daftar/kirim-ulang/')
        self.assertRedirects(resp, '/daftar/')

    def test_halaman_cek_email_tanpa_pendaftaran_kembali_ke_formulir(self):
        self.assertRedirects(self.client.get('/daftar/cek-email/'), '/daftar/')


@override_settings(EMAIL_AKTIF=False)
class DaftarTanpaEmailTest(TestCase):
    def test_akun_langsung_jadi_selama_smtp_kosong(self):
        resp = self.client.post('/daftar/', ISIAN, follow=True)
        self.assertContains(resp, 'Akunmu sudah jadi')
        self.assertTrue(Member.objects.filter(email='sari@contoh.org').exists())
        self.assertFalse(PendaftaranTertunda.objects.exists())

    def test_isian_tetap_divalidasi(self):
        resp = self.client.post('/daftar/', {**ISIAN, 'password2': 'beda'})
        self.assertContains(resp, 'Kedua kata sandi tidak sama')
        self.assertFalse(Member.objects.exists())


class BersihkanPendaftaranTest(TestCase):
    def test_pendaftaran_lebih_dari_dua_hari_dihapus(self):
        lama = PendaftaranTertunda.objects.create(email='a@contoh.org', display_name='A', password_hash='x',
                                                  token_hash='a' * 64)
        PendaftaranTertunda.objects.filter(pk=lama.pk).update(dibuat=timezone.now() - timedelta(days=3))
        PendaftaranTertunda.objects.create(email='b@contoh.org', display_name='B', password_hash='x',
                                           token_hash='b' * 64)
        self.assertEqual(PendaftaranTertunda.bersihkan_lama(), 1)
