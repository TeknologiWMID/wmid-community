from datetime import date
from unittest import mock

from django.test import TestCase, override_settings

from directory.models import Kegiatan, Komunitas, SkippedExternalSlug
from directory.sinkron import sinkron_kegiatan, sinkron_komunitas

from .utils import buat_kegiatan, respons_json, waktu


def item_kegiatan(slug='kopdar-ambon', **kwargs):
    item = {
        'slug': slug,
        'judul': 'Kopdar Ambon',
        'deskripsi': 'Kopdar sukarelawan',
        'tanggal_mulai': '2026-03-01T02:00:00.000000Z',
        'tanggal_selesai': '2026-03-01T06:00:00.000000Z',
        'lokasi': 'Ambon',
        'jenis_kegiatan': 'Kopdar',
        'komunitas_terkait': [],
        'links': [],
        'meta_event_id': None,
    }
    item.update(kwargs)
    return item


class SinkronKegiatanTest(TestCase):
    def sinkron(self, *items):
        with mock.patch('directory.sinkron.requests.get',
                        return_value=respons_json({'success': True, 'data': list(items)})):
            return sinkron_kegiatan()

    def test_kegiatan_baru_dibuat_lengkap(self):
        kom = Komunitas.objects.create(slug='wiki-ambon', nama_komunitas='Wiki Ambon')
        hasil = self.sinkron(item_kegiatan(
            komunitas_terkait=['wiki-ambon'], meta_event_id=5194,
            links=[{'judul_link': 'Dokumentasi', 'url': 'https://contoh.org'}],
        ))

        self.assertEqual(hasil['baru'], 1)
        kg = Kegiatan.objects.get(external_slug='kopdar-ambon')
        self.assertEqual(kg.sumber, Kegiatan.SUMBER_OTOMATIS)
        self.assertEqual(kg.tanggal_mulai, waktu(2026, 3, 1, 9))
        self.assertEqual(kg.meta_event_id, 5194)
        self.assertEqual(list(kg.komunitas.all()), [kom])
        self.assertEqual([(l.judul_link, l.url) for l in kg.links.all()], [('Dokumentasi', 'https://contoh.org')])

    def test_jenis_tidak_dikenal_jadi_lainnya(self):
        self.sinkron(item_kegiatan(jenis_kegiatan='Lomba'))
        self.assertEqual(Kegiatan.objects.get().jenis_kegiatan, Kegiatan.JENIS_LAINNYA)

    def test_perubahan_di_dashboard_diikuti(self):
        self.sinkron(item_kegiatan())
        hasil = self.sinkron(item_kegiatan(judul='Kopdar Ambon (diundur)', tanggal_mulai='2026-03-08T02:00:00Z'))

        self.assertEqual(hasil['diperbarui'], 1)
        kg = Kegiatan.objects.get()
        self.assertEqual(kg.judul, 'Kopdar Ambon (diundur)')
        self.assertEqual(kg.tanggal_mulai, waktu(2026, 3, 8, 9))

    def test_sinkron_ulang_tanpa_perubahan(self):
        self.sinkron(item_kegiatan())
        hasil = self.sinkron(item_kegiatan())
        self.assertEqual(hasil, {'baru': 0, 'diperbarui': 0, 'tetap': 1})

    def test_field_dikunci_tidak_ditimpa_field_lain_tetap_diikuti(self):
        self.sinkron(item_kegiatan())
        kg = Kegiatan.objects.get()
        kg.lokasi = 'Gedung Siwalima, Ambon'
        kg.save()
        kg.kunci_field('lokasi')

        self.sinkron(item_kegiatan(judul='Kopdar Ambon Baru', lokasi='Ambon'))

        kg.refresh_from_db()
        self.assertEqual(kg.lokasi, 'Gedung Siwalima, Ambon')
        self.assertEqual(kg.judul, 'Kopdar Ambon Baru')

    def test_komunitas_dikunci_tidak_ditimpa(self):
        Komunitas.objects.create(slug='a', nama_komunitas='A')
        b = Komunitas.objects.create(slug='b', nama_komunitas='B')
        self.sinkron(item_kegiatan(komunitas_terkait=['a']))
        kg = Kegiatan.objects.get()
        kg.komunitas.set([b])
        kg.kunci_field('komunitas')

        self.sinkron(item_kegiatan(komunitas_terkait=['a']))
        self.assertEqual(list(kg.komunitas.all()), [b])

    def test_isi_kosong_dari_dashboard_tidak_menghapus_isi_di_sini(self):
        kom = Komunitas.objects.create(slug='wiki-ambon', nama_komunitas='Wiki Ambon')
        self.sinkron(item_kegiatan(jenis_kegiatan='', lokasi=''))
        kg = Kegiatan.objects.get()
        # Dilengkapi di sini tanpa dikunci, seperti data lama yang dilengkapi massal
        kg.jenis_kegiatan, kg.lokasi = 'Kopdar', 'Ambon'
        kg.save()
        kg.komunitas.set([kom])

        self.sinkron(item_kegiatan(jenis_kegiatan='', lokasi='', komunitas_terkait=[]))

        kg.refresh_from_db()
        self.assertEqual((kg.jenis_kegiatan, kg.lokasi), ('Kopdar', 'Ambon'))
        self.assertEqual(list(kg.komunitas.all()), [kom])

    def test_dashboard_mengisi_field_yang_kosong_di_sini(self):
        self.sinkron(item_kegiatan(jenis_kegiatan=''))
        self.sinkron(item_kegiatan(jenis_kegiatan='WikiLatih'))
        self.assertEqual(Kegiatan.objects.get().jenis_kegiatan, 'WikiLatih')

    @override_settings(KEGIATAN_MULAI=date(2026, 1, 1))
    def test_kegiatan_sebelum_kegiatan_mulai_tidak_diambil_menurut_tanggal_lokal(self):
        self.sinkron(
            # 31 Des 23.00 WIB: sebelum batas
            item_kegiatan('akhir-2025', tanggal_mulai='2025-12-31T16:00:00Z', tanggal_selesai='2025-12-31T17:00:00Z'),
            # 1 Jan 01.00 WIB walau di UTC masih 31 Des: sesudah batas
            item_kegiatan('awal-2026', tanggal_mulai='2025-12-31T18:00:00Z', tanggal_selesai='2025-12-31T19:00:00Z'),
        )
        self.assertEqual(list(Kegiatan.objects.values_list('external_slug', flat=True)), ['awal-2026'])

    def test_slug_yang_dihapus_manual_tidak_ditarik_ulang(self):
        SkippedExternalSlug.objects.create(slug='kopdar-ambon')
        SkippedExternalSlug.objects.create(slug='sudah-hilang-dari-dashboard')

        self.sinkron(item_kegiatan())

        self.assertFalse(Kegiatan.objects.exists())
        self.assertEqual(list(SkippedExternalSlug.objects.values_list('slug', flat=True)), ['kopdar-ambon'])

    def test_event_meta_yang_dipindah_dilepas_dari_kegiatan_lama(self):
        lama = buat_kegiatan(external_slug='lama', sumber=Kegiatan.SUMBER_OTOMATIS, meta_event_id=5194)

        self.sinkron(item_kegiatan('baru', meta_event_id=5194), item_kegiatan('lama', meta_event_id=None))

        lama.refresh_from_db()
        self.assertIsNone(lama.meta_event_id)
        self.assertEqual(Kegiatan.objects.get(external_slug='baru').meta_event_id, 5194)

    def test_api_gagal_melempar_error(self):
        with mock.patch('directory.sinkron.requests.get', return_value=respons_json({'success': False})):
            with self.assertRaises(ValueError):
                sinkron_kegiatan()


class SinkronKomunitasTest(TestCase):
    def test_hanya_menambah_komunitas_baru(self):
        Komunitas.objects.create(slug='wiki-ambon', nama_komunitas='Nama diubah admin')
        data = [
            {'slug': 'wiki-ambon', 'nama_komunitas': 'Wiki Ambon'},
            {'slug': 'wiki-medan', 'nama_komunitas': 'Wiki Medan', 'latitude': '3.59', 'longitude': '98.67'},
        ]
        with mock.patch('directory.sinkron.requests.get', return_value=respons_json({'success': True, 'data': data})):
            hasil = sinkron_komunitas()

        self.assertEqual(hasil, {'baru': 1, 'sudah_ada': 1})
        self.assertEqual(Komunitas.objects.get(slug='wiki-ambon').nama_komunitas, 'Nama diubah admin')
        self.assertEqual(Komunitas.objects.get(slug='wiki-medan').latitude, 3.59)
