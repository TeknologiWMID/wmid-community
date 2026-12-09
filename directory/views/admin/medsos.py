"""Catatan media sosial komunitas: unggahan per bulan, followers, dan masukan internal untuk sesama staf."""
from datetime import date

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone

from directory import log_aktivitas as log
from directory.models import AkunMedsos, Komunitas, RekapMedsos, UnggahanMedsos
from ._umum import angka, khusus_admin, render_admin

PLATFORM = AkunMedsos.PLATFORM_CHOICES
# Tautan postingan yang ditawarkan bila komunitas belum mendaftarkan akun sama sekali
PLATFORM_BAWAAN = ['instagram', 'facebook']
# Saran awal jenis konten; jenis lain yang pernah dipakai ikut muncul sebagai saran
JENIS_KONTEN_AWAL = ['Hari Penting', 'Dokumentasi Kegiatan', 'Flyer Kegiatan', 'Bahasa', 'Bahasa Daerah', 'Budaya',
                     'Kuis', 'Konten Daerah', 'Konten Proyek', 'Konten Pengetahuan', 'Makanan Khas']


def _geser(bulan, n):
    m = bulan.month - 1 + n
    return date(bulan.year + m // 12, m % 12 + 1, 1)


def _bulan_dari(raw):
    """Bulan dari teks YYYY-MM, bawaannya bulan ini."""
    try:
        y, m = (raw or '').split('-')
        return date(int(y), int(m), 1)
    except ValueError:
        return timezone.localdate().replace(day=1)


def _konteks_bulan(bulan):
    """Bulan terpilih, tetangganya, dan pilihan bulan untuk navigasi (24 bulan ke belakang)."""
    ini = timezone.localdate().replace(day=1)
    pilihan = [_geser(ini, -i) for i in range(-1, 24)]
    if bulan not in pilihan:
        pilihan = sorted(pilihan + [bulan], reverse=True)
    return {'bulan': bulan, 'bulan_lalu': _geser(bulan, -1), 'bulan_depan': _geser(bulan, 1),
            'pilihan_bulan': pilihan}


def _angka_form(raw):
    """Angka dari isian formulir. Kosong atau bukan angka jadi None."""
    raw = (raw or '').strip().replace('.', '').replace(',', '')
    return int(raw) if raw.isdigit() else None


def _kembali_ke_daftar(komunitas_id, bulan):
    return redirect(f"{reverse('admin_medsos')}?bulan={bulan:%Y-%m}#kom-{komunitas_id}")


def _saran_jenis_konten():
    dipakai = (UnggahanMedsos.objects.exclude(jenis_konten='')
               .values_list('jenis_konten', flat=True).distinct())
    return sorted(set(JENIS_KONTEN_AWAL) | set(dipakai), key=str.lower)


@khusus_admin
def admin_medsos(request, viewer):
    bulan    = _bulan_dari(request.GET.get('bulan'))
    q        = request.GET.get('q', '').strip()
    komunitas_id = angka(request.GET.get('komunitas'))

    komunitas_qs = (
        Komunitas.objects.filter(akun_medsos__isnull=False).distinct().order_by('nama_komunitas')
        .prefetch_related(
            'akun_medsos',
            Prefetch('unggahan_medsos', to_attr='unggahan_bulan',
                     queryset=UnggahanMedsos.objects.filter(tanggal__gte=bulan, tanggal__lt=_geser(bulan, 1))),
        )
    )
    if q:
        komunitas_qs = komunitas_qs.filter(Q(nama_komunitas__icontains=q) | Q(akun_medsos__nama_akun__icontains=q))
    if komunitas_id:
        komunitas_qs = komunitas_qs.filter(pk=komunitas_id)
    komunitas_list = list(komunitas_qs)

    ids = [k.pk for k in komunitas_list]
    rekap = {r.komunitas_id: r for r in RekapMedsos.objects.filter(komunitas_id__in=ids, bulan=bulan)}
    # Followers terakhir yang tercatat sebelum bulan ini, untuk menghitung kenaikan
    sebelumnya = {}
    for r in (RekapMedsos.objects.filter(komunitas_id__in=ids, bulan__lt=bulan, followers__isnull=False)
              .order_by('komunitas_id', '-bulan').values('komunitas_id', 'followers')):
        sebelumnya.setdefault(r['komunitas_id'], r['followers'])
    urutan = [p for p, _ in PLATFORM]
    for k in komunitas_list:
        k.akun_urut = sorted(k.akun_medsos.all(), key=lambda a: urutan.index(a.platform))
        k.rekap_bulan = rekap.get(k.pk)
        k.followers = k.rekap_bulan.followers if k.rekap_bulan else None
        lalu = sebelumnya.get(k.pk)
        k.kenaikan = k.followers - lalu if k.followers is not None and lalu is not None else None

    return render_admin(request, viewer, 'admin_medsos.html', 'medsos', {
        'komunitas_list': komunitas_list,
        **_konteks_bulan(bulan),
        'q': q, 'komunitas_id': komunitas_id,
        'komunitas_pilihan': Komunitas.objects.filter(akun_medsos__isnull=False).distinct()
                                              .order_by('nama_komunitas').only('id', 'nama_komunitas'),
    })


@khusus_admin
def admin_medsos_unggahan(request, viewer, pk=None):
    """Tambah unggahan (tanpa pk), atau ubah dan hapus unggahan yang ada."""
    unggahan = get_object_or_404(UnggahanMedsos, pk=pk) if pk else None

    if request.method == 'POST':
        if unggahan and request.POST.get('aksi') == 'hapus':
            komunitas_id, bulan = unggahan.komunitas_id, unggahan.tanggal.replace(day=1)
            unggahan.delete()
            log.catat(log.PENGURUS, f'Menghapus unggahan medsos "{unggahan.judul}" ({unggahan.komunitas})',
                      viewer, unggahan.komunitas)
            messages.success(request, 'Unggahan dihapus.')
            return _kembali_ke_daftar(komunitas_id, bulan)

        unggahan = unggahan or UnggahanMedsos(dibuat_oleh=viewer)
        unggahan.komunitas = Komunitas.objects.filter(pk=angka(request.POST.get('komunitas'))).first()
        try:
            unggahan.tanggal = date.fromisoformat(request.POST.get('tanggal', '').strip())
        except ValueError:
            unggahan.tanggal = None
        unggahan.judul = request.POST.get('judul', '').strip()[:255]
        unggahan.tautan = {p: request.POST.get(f'tautan_{p}', '').strip()[:500]
                           for p, _ in PLATFORM if request.POST.get(f'tautan_{p}', '').strip()}
        unggahan.jenis_konten = request.POST.get('jenis_konten', '').strip()[:100]
        unggahan.likes = _angka_form(request.POST.get('likes')) or 0
        unggahan.komentar = _angka_form(request.POST.get('komentar')) or 0
        unggahan.interaksi_admin = request.POST.get('interaksi_admin', '').strip()[:255]

        if not unggahan.komunitas_id or not unggahan.tanggal or not unggahan.judul:
            messages.error(request, 'Pilih komunitas, lalu isi tanggal dan judul unggahan.')
        else:
            aksi = 'Mengubah' if unggahan.pk else 'Menambahkan'
            unggahan.save()
            log.catat(log.PENGURUS, f'{aksi} unggahan medsos "{unggahan.judul}" ({unggahan.komunitas})',
                      viewer, unggahan.komunitas)
            messages.success(request, 'Unggahan tersimpan.')
            return _kembali_ke_daftar(unggahan.komunitas_id, unggahan.tanggal.replace(day=1))
        komunitas_pilihan = unggahan.komunitas_id
        tanggal = unggahan.tanggal
    elif unggahan:
        komunitas_pilihan, tanggal = unggahan.komunitas_id, unggahan.tanggal
    else:
        # Dari tombol "+ Unggahan" di tabel: komunitas dan bulannya sudah terpilih
        komunitas_pilihan = angka(request.GET.get('komunitas'))
        bulan = _bulan_dari(request.GET.get('bulan'))
        hari_ini = timezone.localdate()
        tanggal = hari_ini if hari_ini.replace(day=1) == bulan else bulan

    komunitas_all = Komunitas.objects.order_by('nama_komunitas').prefetch_related('akun_medsos')
    return render_admin(request, viewer, 'admin_medsos_unggahan.html', 'medsos', {
        'unggahan': unggahan if unggahan and unggahan.pk else None,
        'isian': unggahan,
        'komunitas_all': [
            (k, ' '.join(sorted({a.platform for a in k.akun_medsos.all()})) or ' '.join(PLATFORM_BAWAAN))
            for k in komunitas_all
        ],
        'komunitas_pilihan': komunitas_pilihan,
        'tanggal': tanggal,
        'platform_choices': PLATFORM,
        'platform_bawaan': ' '.join(PLATFORM_BAWAAN),
        'saran_jenis': _saran_jenis_konten(),
    })


@khusus_admin
def admin_medsos_catatan(request, viewer, komunitas_pk):
    """Followers dan catatan konten satu komunitas untuk satu bulan."""
    komunitas = get_object_or_404(Komunitas, pk=komunitas_pk)
    bulan = _bulan_dari(request.GET.get('bulan'))
    rekap = RekapMedsos.objects.filter(komunitas=komunitas, bulan=bulan).first()

    if request.method == 'POST':
        rekap = rekap or RekapMedsos(komunitas=komunitas, bulan=bulan)
        rekap.followers = _angka_form(request.POST.get('followers'))
        rekap.catatan_komunitas = request.POST.get('catatan_komunitas', '').replace('\r\n', '\n').strip()
        rekap.catatan_komunikasi = request.POST.get('catatan_komunikasi', '').replace('\r\n', '\n').strip()
        rekap.diubah_oleh = viewer
        rekap.save()
        log.catat(log.PENGURUS, f'Menyimpan catatan medsos {komunitas.nama_komunitas} bulan {bulan:%m/%Y}',
                  viewer, komunitas)
        messages.success(request, f'Catatan {komunitas.nama_komunitas} tersimpan.')
        return _kembali_ke_daftar(komunitas.pk, bulan)

    return render_admin(request, viewer, 'admin_medsos_catatan.html', 'medsos', {
        'komunitas': komunitas, 'rekap': rekap, 'bulan': bulan,
    })


@khusus_admin
def admin_medsos_akun_daftar(request, viewer):
    return render_admin(request, viewer, 'admin_medsos_akun_daftar.html', 'medsos', {
        'akun_list': AkunMedsos.objects.select_related('komunitas'),
    })


@khusus_admin
def admin_medsos_akun(request, viewer, pk=None):
    """Tambah akun baru (tanpa pk) atau ubah dan hapus akun yang ada."""
    akun = get_object_or_404(AkunMedsos, pk=pk) if pk else None

    if request.method == 'POST':
        if akun and request.POST.get('aksi') == 'hapus':
            nama = str(akun)
            akun.delete()
            log.catat(log.PENGURUS, f'Menghapus akun medsos {nama}', viewer, akun.komunitas)
            messages.success(request, f'Akun {nama} dihapus.')
            return redirect('admin_medsos_akun_daftar')

        komunitas = Komunitas.objects.filter(pk=angka(request.POST.get('komunitas'))).first()
        platform = request.POST.get('platform', '')
        nama_akun = request.POST.get('nama_akun', '').strip()[:100]
        if not komunitas or platform not in dict(PLATFORM) or not nama_akun:
            messages.error(request, 'Pilih komunitas dan platform, lalu isi nama akunnya.')
        else:
            akun = akun or AkunMedsos()
            aksi = 'Mengubah' if akun.pk else 'Menambahkan'
            akun.komunitas, akun.platform, akun.nama_akun = komunitas, platform, nama_akun
            akun.tautan = request.POST.get('tautan', '').strip()[:500]
            try:
                with transaction.atomic():
                    akun.save()
            except IntegrityError:
                messages.error(request, 'Akun dengan platform dan nama itu sudah ada untuk komunitas ini.')
            else:
                log.catat(log.PENGURUS, f'{aksi} akun medsos {akun}', viewer, komunitas)
                messages.success(request, 'Akun media sosial tersimpan.')
                return redirect('admin_medsos_akun_daftar')

    return render_admin(request, viewer, 'admin_medsos_akun.html', 'medsos', {
        'akun': akun,
        'komunitas_all': Komunitas.objects.order_by('nama_komunitas').only('id', 'nama_komunitas'),
        'komunitas_pilihan': akun.komunitas_id if akun else angka(request.GET.get('komunitas')),
        'platform_choices': PLATFORM,
    })
