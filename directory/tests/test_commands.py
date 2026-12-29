from datetime import date
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from directory.models import Kegiatan, KegiatanAnggota, Member

from .utils import buat_admin, buat_anggota, buat_bayangan, buat_kegiatan, waktu

LANGKAH = 'directory.management.commands.sinkron.LANGKAH'


class SinkronCommandTest(TestCase):
    def jalankan(self, **opsi):
        out, err = StringIO(), StringIO()
        call_command('sinkron', stdout=out, stderr=err, **opsi)
        return out.getvalue(), err.getvalue()

    def test_semua_langkah_berurutan(self):
        urutan = []
        langkah = {nama: mock.Mock(side_effect=lambda n=nama: urutan.append(n) or {'ok': 1})
                   for nama in ('komunitas', 'kegiatan', 'meta', 'suntingan')}
        with mock.patch.dict(LANGKAH, langkah):
            self.jalankan()
        self.assertEqual(urutan, ['komunitas', 'kegiatan', 'meta', 'suntingan'])

    def test_hanya_langkah_tertentu(self):
        langkah = {nama: mock.Mock(return_value={}) for nama in ('komunitas', 'kegiatan', 'meta', 'suntingan')}
        with mock.patch.dict(LANGKAH, langkah):
            self.jalankan(hanya=['meta'])
        langkah['meta'].assert_called_once()
        langkah['kegiatan'].assert_not_called()

    def test_satu_langkah_gagal_yang_lain_tetap_jalan(self):
        langkah = {
            'komunitas': mock.Mock(side_effect=ValueError('dashboard mati')),
            'kegiatan':  mock.Mock(return_value={'baru': 1}),
            'meta':      mock.Mock(return_value={}),
            'suntingan': mock.Mock(return_value={}),
        }
        with mock.patch.dict(LANGKAH, langkah):
            out, err = self.jalankan()
        self.assertIn('komunitas: gagal (dashboard mati)', err)
        self.assertIn('kegiatan: baru 1', out)
        langkah['suntingan'].assert_called_once()

    def test_format_jadwal_salah(self):
        with self.assertRaises(CommandError):
            self.jalankan(jadwal='jam dua')


@override_settings(KEGIATAN_MULAI=date(2026, 1, 1))
class KosongkanKegiatanTest(TestCase):
    def setUp(self):
        self.lama = buat_kegiatan('Lama', mulai=waktu(2025, 12, 31, 23))
        self.baru = buat_kegiatan('Baru', mulai=waktu(2026, 1, 1, 0))
        self.admin = buat_admin()
        self.anggota = buat_anggota('Daftar sendiri', email='a@contoh.org')
        self.bayangan_lama = buat_bayangan('HanyaLama')
        self.bayangan_baru = buat_bayangan('IkutBaru')
        for kg, m in [(self.lama, self.anggota), (self.lama, self.bayangan_lama),
                      (self.lama, self.bayangan_baru), (self.baru, self.bayangan_baru), (self.baru, self.anggota)]:
            KegiatanAnggota.objects.create(kegiatan=kg, member=m)

    def jalankan(self, *args):
        call_command('kosongkan_kegiatan', *args, stdout=StringIO())

    def test_tanpa_ya_tidak_menghapus_apa_pun(self):
        self.jalankan()
        self.assertEqual(Kegiatan.objects.count(), 2)
        self.assertEqual(KegiatanAnggota.objects.count(), 5)

    def test_hapus_kegiatan_sebelum_batas(self):
        self.jalankan('--ya')

        self.assertEqual(list(Kegiatan.objects.all()), [self.baru])
        self.assertEqual(KegiatanAnggota.objects.count(), 2)
        sisa = set(Member.objects.values_list('pk', flat=True))
        self.assertEqual(sisa, {self.admin.pk, self.anggota.pk, self.bayangan_baru.pk})

    @override_settings(KEGIATAN_MULAI=None)
    def test_tanpa_kegiatan_mulai_ditolak(self):
        with self.assertRaises(CommandError):
            self.jalankan('--ya')
        self.assertEqual(Kegiatan.objects.count(), 2)


class HapusAkunDummyTest(TestCase):
    def setUp(self):
        self.asli = buat_anggota('Asli', email='asli@gmail.com')
        self.dummy = buat_anggota('Dummy', email='dummy1@Example.com')
        self.admin_dummy = Member.objects.create(role=Member.ROLE_ADMIN, email='admin@example.com')
        self.resmi = buat_kegiatan('Resmi', sumber=Kegiatan.SUMBER_OTOMATIS, dibuat_oleh=self.dummy)
        self.buatan_dummy = buat_kegiatan('Buatan dummy', sumber=Kegiatan.SUMBER_ANGGOTA, dibuat_oleh=self.dummy)
        self.buatan_bersama = buat_kegiatan('Bersama', sumber=Kegiatan.SUMBER_ANGGOTA, dibuat_oleh=self.dummy)
        for kg, m in [(self.resmi, self.asli), (self.resmi, self.dummy), (self.buatan_dummy, self.dummy),
                      (self.buatan_bersama, self.dummy), (self.buatan_bersama, self.asli)]:
            KegiatanAnggota.objects.create(kegiatan=kg, member=m)

    def jalankan(self, *args):
        call_command('hapus_akun_dummy', *args, stdout=StringIO())

    def test_tanpa_ya_tidak_menghapus_apa_pun(self):
        self.jalankan()
        self.assertEqual(Member.objects.count(), 3)
        self.assertEqual(KegiatanAnggota.objects.count(), 5)

    def test_hanya_akun_dummy_dan_jejaknya_yang_terhapus(self):
        self.jalankan('--ya')

        self.assertEqual(set(Member.objects.values_list('pk', flat=True)), {self.asli.pk, self.admin_dummy.pk})
        self.assertEqual(set(Kegiatan.objects.values_list('pk', flat=True)),
                         {self.resmi.pk, self.buatan_bersama.pk})
        self.assertEqual(set(KegiatanAnggota.objects.values_list('kegiatan_id', 'member_id')),
                         {(self.resmi.pk, self.asli.pk), (self.buatan_bersama.pk, self.asli.pk)})
