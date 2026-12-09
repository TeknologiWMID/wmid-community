"""Bagian bersama halaman pengurus: cek akses, render, paginasi, dan hitungan yang sering dipakai."""
from functools import wraps

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import redirect, render

from directory.models import Kegiatan, KegiatanAnggota, KomunitasAnggotaPending
from ..utils import get_session_member

PERAN_KEGIATAN = {r[0] for r in KegiatanAnggota.ROLE_CHOICES}


def khusus_admin(view=None, *, json=False):
    """Hanya untuk admin. View menerima admin yang sedang masuk sebagai argumen kedua.
    Dengan json=True penolakannya 403 JSON, untuk halaman yang dipanggil lewat fetch."""
    def dekorator(fn):
        @wraps(fn)
        def wrapper(request, *args, **kwargs):
            viewer = get_session_member(request)
            if not viewer or not viewer.is_admin:
                if json:
                    return JsonResponse({'error': 'forbidden'}, status=403)
                messages.error(request, 'Halaman itu khusus pengurus. Kamu dikembalikan ke beranda.')
                return redirect('index')
            return fn(request, viewer, *args, **kwargs)
        return wrapper
    return dekorator(view) if view else dekorator


def render_admin(request, viewer, template, aktif, konteks):
    """Render halaman pengurus beserta data navigasi admin."""
    if 'pending_count' not in konteks:
        konteks['pending_count'] = jumlah_menunggu()
    return render(request, f'directory/{template}', {'member': viewer, 'active_admin': aktif, **konteks})


BARIS_PER_HALAMAN = (25, 50, 100)


def paginate(qs, request):
    """Satu halaman tabel; jumlah baris dipilih pengguna lewat ?per= (25, 50, atau 100)."""
    per_page = angka(request.GET.get('per'))
    if per_page not in BARIS_PER_HALAMAN:
        per_page = BARIS_PER_HALAMAN[0]
    paginator = Paginator(qs, per_page)
    page_obj  = paginator.get_page(request.GET.get('page'))
    page_range = list(paginator.get_elided_page_range(page_obj.number, on_each_side=2, on_ends=1))
    params = request.GET.copy()
    params.pop('page', None)
    return {'page_obj': page_obj, 'page_range': page_range, 'filter_params': params.urlencode(),
            'per_page': per_page, 'pilihan_per_page': BARIS_PER_HALAMAN}


def saringan_aktif(request, label):
    """Chip saringan yang sedang dipakai, masing-masing dengan tautan untuk melepasnya saja.
    label: {parameter GET: teks chip}. Urutan dan jumlah baris per halaman tetap dibawa."""
    def tanpa(*params):
        sisa = request.GET.copy()
        for p in (*params, 'page'):
            sisa.pop(p, None)
        return f'?{sisa.urlencode()}' if sisa else request.path
    chips = [{'label': teks, 'url': tanpa(p)} for p, teks in label.items()
             if teks and request.GET.get(p, '').strip()]
    return {'saringan': chips, 'url_hapus_semua': tanpa(*label)}


def angka(raw):
    """ID dari formulir, atau None bila bukan angka."""
    raw = (raw or '').strip()
    return int(raw) if raw.isdigit() else None


def jumlah_menunggu():
    return (KegiatanAnggota.objects.filter(status=KegiatanAnggota.STATUS_MENUNGGU).count()
            + KomunitasAnggotaPending.objects.count())


def peserta_terverifikasi(relasi='peserta'):
    return Count(relasi, filter=Q(**{f'{relasi}__status': KegiatanAnggota.STATUS_TERVERIFIKASI}), distinct=True)


def kegiatan_per_jenis():
    """Anotasi jumlah kegiatan komunitas: kg_count dan kg_<jenis> (kg_wikilatih, kg_dana_wiki, ...)."""
    hitungan = {'kg_count': Count('kegiatan', distinct=True)}
    for jenis in Kegiatan.JENIS_VALUES:
        hitungan['kg_' + jenis.lower().replace(' ', '_')] = Count(
            'kegiatan', filter=Q(kegiatan__jenis_kegiatan=jenis), distinct=True)
    return hitungan
