import logging

import requests
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count
from django.db.models.functions import ExtractYear, TruncMonth
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from directory import log_aktivitas as log
from directory.models import Kegiatan, KegiatanAnggota
from directory.sinkron import sinkron_kegiatan
from .utils import get_session_member


logger = logging.getLogger(__name__)

def kegiatan_list(request):
    member = get_session_member(request)
    if not member:
        messages.info(request, 'Masuk dulu untuk membuka halaman itu.')
        return redirect('index')

    semua = Kegiatan.objects.filter(sumber__in=[Kegiatan.SUMBER_OTOMATIS, Kegiatan.SUMBER_ADMIN])

    # Daftar dibagi per tahun: default tahun berjalan, atau tahun terbaru yang punya kegiatan
    per_tahun = list(semua.annotate(tahun=ExtractYear('tanggal_mulai'))
                     .values('tahun').annotate(jumlah=Count('id')).order_by('-tahun'))
    ada_tahun = {t['tahun'] for t in per_tahun}
    tahun = request.GET.get('tahun', '')
    tahun = int(tahun) if tahun.isdigit() and int(tahun) in ada_tahun else timezone.localdate().year
    if per_tahun and tahun not in ada_tahun:
        tahun = per_tahun[0]['tahun']

    qs = (semua.filter(tanggal_mulai__year=tahun)
          .prefetch_related('komunitas').order_by('-tanggal_mulai'))
    paginator = Paginator(qs, 24)
    page_obj  = paginator.get_page(request.GET.get('page', 1))

    jumlah_bulan = {b['bulan'].date(): b['jumlah'] for b in
                    qs.order_by().annotate(bulan=TruncMonth('tanggal_mulai')).values('bulan').annotate(jumlah=Count('id'))}
    per_bulan = []
    for k in page_obj:
        bulan = timezone.localtime(k.tanggal_mulai).date().replace(day=1)
        if not per_bulan or per_bulan[-1][0] != bulan:
            per_bulan.append((bulan, jumlah_bulan.get(bulan, 0), []))
        per_bulan[-1][2].append(k)

    return render(request, 'directory/kegiatan_list.html', {
        'member':     member,
        'per_tahun':  per_tahun,
        'tahun':      tahun,
        'per_bulan':  per_bulan,
        'page_obj':   page_obj,
        'paginator':  paginator,
        'page_range': paginator.get_elided_page_range(page_obj.number, on_each_side=2, on_ends=1),
    })


def kegiatan_detail(request, kode):
    member = get_session_member(request)
    if not member:
        messages.info(request, 'Masuk dulu untuk membuka halaman itu.')
        return redirect('index')

    kegiatan = get_object_or_404(Kegiatan, kode=kode)

    return render(request, 'directory/kegiatan_detail.html', {
        'member':   member,
        'kegiatan': kegiatan,
    })


def kegiatan_daftar(request, kode):
    """User mendaftarkan diri ke kegiatan."""
    member = get_session_member(request)
    if not member or request.method != 'POST':
        return redirect('kegiatan_list')

    kegiatan = get_object_or_404(Kegiatan, kode=kode)
    role = request.POST.get('role', 'peserta').strip()
    catatan = request.POST.get('catatan', '').strip()[:200]

    valid_roles = [r[0] for r in KegiatanAnggota.ROLE_CHOICES]
    if role not in valid_roles:
        role = 'peserta'

    status = (KegiatanAnggota.STATUS_TERVERIFIKASI
              if member.is_admin
              else KegiatanAnggota.STATUS_MENUNGGU)

    obj, created = KegiatanAnggota.objects.get_or_create(
        kegiatan=kegiatan, member=member,
        defaults={'role': role, 'catatan': catatan, 'status': status, 'added_by': member},
    )
    if created:
        log.catat(log.ANGGOTA, f'Mendaftar di {kegiatan.kode} sebagai {obj.get_role_display().lower()}'
                               + (', menunggu verifikasi' if status == KegiatanAnggota.STATUS_MENUNGGU else ''),
                  member, kegiatan)
    if not created:
        messages.info(request, 'Kegiatan ini sudah ada di riwayatmu.')
    elif status == KegiatanAnggota.STATUS_MENUNGGU:
        messages.success(request, 'Terkirim. Pengurus akan memverifikasi pendaftaranmu.')
    else:
        messages.success(request, f'Kamu tercatat sebagai {obj.get_role_display().lower()} di kegiatan ini.')

    return redirect('kegiatan_detail', kode=kode)



def sync_kegiatan(request):
    """Admin: sinkronisasi kegiatan dari dashboard wikimedia.or.id."""
    member = get_session_member(request)
    if not member or not member.is_admin or request.method != 'POST':
        return redirect('kegiatan_list')

    try:
        hasil = sinkron_kegiatan()
    except (requests.RequestException, ValueError) as e:
        logger.warning('Sinkronisasi kegiatan gagal: %s', e)
        log.catat(log.SINKRON, 'Sinkron kegiatan dari dashboard gagal', member)
        messages.error(request, 'Data dari situs WMID tidak bisa diambil saat ini. Coba lagi nanti.')
        return redirect('kegiatan_list')

    log.catat(log.SINKRON, f'Sinkron kegiatan dari dashboard: {log.ringkas_hasil(hasil)}', member)
    messages.success(request, f"Sinkronisasi selesai: {hasil['baru']} kegiatan baru, "
                              f"{hasil['diperbarui']} diperbarui, {hasil['tetap']} tidak berubah.")
    return redirect('kegiatan_list')
