from datetime import timedelta
from unittest import mock

from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from directory.models import KegiatanAnggota, LogAktivitas

from .test_admin import AdminTestCase
from .utils import buat_anggota, masuk


class LogAksiTest(AdminTestCase):
    def log_terakhir(self):
        return LogAktivitas.objects.first()

    def test_aksi_pengurus_tercatat_dengan_pelaku_dan_tautan(self):
        self.client.post(f'/admin/kegiatan/{self.kegiatan.kode}/edit/',
                         {'_add_peserta': '1', 'new_member_id': self.anggota.pk, 'role': 'panitia'})
        log = self.log_terakhir()
        self.assertEqual((log.kategori, log.pelaku, log.pelaku_label), ('pengurus', self.admin, 'Admin'))
        self.assertEqual(log.pesan, f'Menambahkan Sari sebagai panitia di {self.kegiatan.kode}')
        self.assertEqual(log.tautan, f'/admin/kegiatan/{self.kegiatan.kode}/')

    def test_ubah_kegiatan_mencatat_field_yang_berubah(self):
        self.client.post(f'/admin/kegiatan/{self.kegiatan.kode}/edit/', {'judul': 'Kopdar Baru', 'lokasi': 'Ambon', 'jenis_kegiatan': 'Kopdar'})
        self.assertEqual(self.log_terakhir().pesan, f'Mengubah kegiatan {self.kegiatan.kode}: judul, lokasi')

    def test_hapus_kegiatan_tercatat_tanpa_tautan(self):
        kode = self.kegiatan.kode
        self.client.post(f'/admin/kegiatan/{kode}/hapus/')
        log = self.log_terakhir()
        self.assertEqual(log.pesan, f'Menghapus kegiatan {kode} “Kopdar Ambon” beserta 0 riwayat peserta')
        self.assertEqual(log.tautan, '')

    def test_perubahan_peran_anggota_tercatat(self):
        self.client.post(f'/admin/anggota/{self.anggota.pk}/edit/', {'role': 'admin', 'availability': 'aktif',
                                                                     'komunitas': [self.komunitas.pk]})
        self.assertEqual(self.log_terakhir().pesan, 'Mengubah data Sari: peran jadi Admin')

    def test_simpan_anggota_tanpa_perubahan_tidak_dicatat(self):
        self.client.post(f'/admin/anggota/{self.anggota.pk}/edit/', {'role': 'user', 'availability': 'aktif',
                                                                     'komunitas': [self.komunitas.pk]})
        self.assertFalse(LogAktivitas.objects.exists())

    def test_verifikasi_tercatat(self):
        ka = KegiatanAnggota.objects.create(kegiatan=self.kegiatan, member=self.anggota)
        self.client.post(f'/admin/kegiatan/verifikasi/{ka.pk}/', {'action': 'tolak'})
        log = self.log_terakhir()
        self.assertEqual((log.kategori, log.pesan), ('verifikasi', f'Menolak catatan Sari di {self.kegiatan.kode}'))

    def test_aksi_anggota_tercatat(self):
        masuk(self.client, self.anggota)
        self.client.post(f'/kegiatan/{self.kegiatan.kode}/daftar/', {'role': 'peserta'})
        log = self.log_terakhir()
        self.assertEqual((log.kategori, log.pelaku, log.pesan),
                         ('anggota', self.anggota, f'Mendaftar di {self.kegiatan.kode} sebagai peserta, menunggu verifikasi'))

    def test_halaman_log_bisa_disaring(self):
        LogAktivitas.objects.create(kategori='keamanan', pesan='Login gagal: kata sandi salah', ip='10.0.0.1')
        LogAktivitas.objects.create(kategori='pengurus', pesan='Mengubah data komunitas', pelaku_label='Admin')
        resp = self.client.get('/admin/log/', {'kategori': 'keamanan'})
        self.assertEqual([l.pesan for l in resp.context['page_obj']], ['Login gagal: kata sandi salah'])
        resp = self.client.get('/admin/log/', {'q': '10.0.0'})
        self.assertEqual(resp.context['page_obj'].paginator.count, 1)

    def test_log_hanya_untuk_admin(self):
        masuk(self.client, self.anggota)
        self.assertRedirects(self.client.get('/admin/log/'), '/', fetch_redirect_response=False)


class LogLoginTest(TestCase):
    def test_login_gagal_tercatat_dengan_ip(self):
        buat_anggota('Sari', email='sari@contoh.org', password_hash=make_password('rahasia123'))
        self.client.post('/masuk/', {'email': 'sari@contoh.org', 'password': 'salah'}, REMOTE_ADDR='10.1.2.3')
        log = LogAktivitas.objects.get()
        self.assertEqual((log.kategori, log.ip, log.pelaku), ('keamanan', '10.1.2.3', None))
        self.assertIn('kata sandi salah untuk sari@contoh.org', log.pesan)

    def test_login_berhasil_tidak_dicatat(self):
        buat_anggota('Sari', email='sari@contoh.org', password_hash=make_password('rahasia123'))
        self.client.post('/masuk/', {'email': 'sari@contoh.org', 'password': 'rahasia123'})
        self.assertFalse(LogAktivitas.objects.exists())

    def test_blokir_dicatat_sekali(self):
        for i in range(13):
            self.client.post('/masuk/', {'email': f'x{i}@contoh.org', 'password': 'salah'}, REMOTE_ADDR='10.9.9.9')
        pesan = list(LogAktivitas.objects.values_list('pesan', flat=True))
        self.assertEqual(sum('diblokir' in p for p in pesan), 1)
        self.assertEqual(sum('tidak terdaftar' in p for p in pesan), 10)


class LogSinkronTest(TestCase):
    def test_sinkron_otomatis_tercatat_dan_log_lama_dibersihkan(self):
        lama = LogAktivitas.objects.create(kategori='anggota', pesan='lama')
        LogAktivitas.objects.filter(pk=lama.pk).update(waktu=timezone.now() - timedelta(days=200))
        langkah = {'komunitas': mock.Mock(side_effect=ValueError('mati')), 'kegiatan': mock.Mock(return_value={'baru': 2})}
        with mock.patch.dict('directory.management.commands.sinkron.LANGKAH', langkah, clear=True):
            call_command('sinkron', stdout=mock.Mock(), stderr=mock.Mock())
        self.assertEqual(list(LogAktivitas.objects.values_list('pesan', flat=True)),
                         ['Sinkron otomatis: komunitas GAGAL; kegiatan (baru 2)'])
