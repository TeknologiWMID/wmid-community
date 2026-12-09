import json
import logging

import requests
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Exists, OuterRef, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from directory import log_aktivitas as log
from directory.meta_events import sync_peserta_meta
from directory.models import Kegiatan, KegiatanAnggota, Komunitas, Member, SkippedExternalSlug
from ._umum import PERAN_KEGIATAN, angka, khusus_admin, paginate, peserta_terverifikasi, render_admin, saringan_aktif

logger = logging.getLogger(__name__)


def _waktu_formulir(raw):
    """Nilai input datetime-local jadi datetime aware (zona waktu situs), atau None."""
    dt = parse_datetime(raw) if raw else None
    if dt and timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


_LABEL_FIELD = {'judul': 'judul', 'deskripsi': 'deskripsi', 'lokasi': 'lokasi', 'jenis_kegiatan': 'jenis',
                'tanggal_mulai': 'waktu mulai', 'tanggal_selesai': 'waktu selesai'}


def _peserta_menunggu():
    return Count('peserta', filter=Q(peserta__status=KegiatanAnggota.STATUS_MENUNGGU), distinct=True)


def _peserta(kegiatan):
    return (kegiatan.peserta
            .exclude(status=KegiatanAnggota.STATUS_DITOLAK)
            .select_related('member')
            .order_by('role', 'member__display_name'))


@khusus_admin
def admin_kegiatan_data(request, viewer):
    q     = request.GET.get('q', '').strip()
    jenis = request.GET.get('jenis', '')
    kom   = request.GET.get('komunitas', '')
    sort  = request.GET.get('sort', 'terbaru')

    # Kegiatan catatan anggota baru tampil setelah ada peserta yang diverifikasi
    ada_terverifikasi = KegiatanAnggota.objects.filter(
        kegiatan=OuterRef('pk'), status=KegiatanAnggota.STATUS_TERVERIFIKASI)
    qs = (
        Kegiatan.objects
        .filter(Q(sumber__in=[Kegiatan.SUMBER_OTOMATIS, Kegiatan.SUMBER_ADMIN]) | Q(Exists(ada_terverifikasi)))
        .annotate(peserta_count=peserta_terverifikasi(), peserta_menunggu=_peserta_menunggu())
        .prefetch_related('komunitas')
    )
    if q:
        qs = qs.filter(Q(judul__icontains=q) | Q(kode__icontains=q) | Q(lokasi__icontains=q))
    if jenis:
        qs = qs.filter(jenis_kegiatan=jenis)
    if kom:
        qs = qs.filter(komunitas__slug=kom).distinct()

    order_map = {'terlama': 'tanggal_mulai', 'nama': 'judul', 'peserta': '-peserta_count',
                 'menunggu': '-peserta_menunggu'}
    qs = qs.order_by(order_map.get(sort, '-tanggal_mulai'))

    komunitas_all = Komunitas.objects.order_by('nama_komunitas').only('slug', 'nama_komunitas')
    return render_admin(request, viewer, 'admin_kegiatan_data.html', 'kegiatan', {
        **paginate(qs, request),
        **saringan_aktif(request, {
            'q':         f'“{q}”',
            'jenis':     jenis,
            'komunitas': next((k.nama_komunitas for k in komunitas_all if k.slug == kom), kom),
        }),
        'komunitas_all': komunitas_all,
        'q': q, 'jenis': jenis, 'kom': kom, 'sort': sort,
    })


@khusus_admin(json=True)
def admin_kegiatan_export(request, viewer):
    sumber_labels = dict(Kegiatan.SUMBER_CHOICES)
    qs = (
        Kegiatan.objects
        .annotate(
            peserta_count=peserta_terverifikasi(),
            peserta_menunggu=_peserta_menunggu(),
        )
        .prefetch_related('komunitas')
        .order_by('-tanggal_mulai')
    )
    rows = [{
        'kode':             k.kode,
        'judul':            k.judul,
        'jenis_kegiatan':   k.jenis_kegiatan or '',
        'tanggal_mulai':    k.tanggal_mulai.strftime('%d/%m/%Y'),
        'tanggal_selesai':  k.tanggal_selesai.strftime('%d/%m/%Y'),
        'lokasi':           k.lokasi or '',
        'komunitas':        ', '.join(km.nama_komunitas for km in k.komunitas.all()),
        'sumber':           sumber_labels.get(k.sumber, k.sumber),
        'peserta_count':    k.peserta_count,
        'peserta_menunggu': k.peserta_menunggu,
        'deskripsi':        k.deskripsi or '',
    } for k in qs]
    return JsonResponse({'rows': rows})


@khusus_admin
def admin_kegiatan_detail(request, viewer, kode):
    kegiatan = get_object_or_404(
        Kegiatan.objects.prefetch_related('komunitas', 'links').annotate(peserta_count=peserta_terverifikasi()),
        kode=kode,
    )
    peserta_paginator = Paginator(_peserta(kegiatan), 50)

    return render_admin(request, viewer, 'admin_kegiatan_detail.html', 'kegiatan', {
        'kegiatan':          kegiatan,
        'peserta_page':      peserta_paginator.get_page(request.GET.get('peserta_page', 1)),
        'peserta_paginator': peserta_paginator,
    })


@khusus_admin
def admin_kegiatan_tambah(request, viewer):
    form = {}
    kom_ids = set()
    if request.method == 'POST':
        form = {k: request.POST.get(k, '').strip() for k in
                ('judul', 'tanggal_mulai', 'tanggal_selesai', 'lokasi', 'jenis_kegiatan', 'deskripsi')}
        kom_ids = {int(i) for i in request.POST.getlist('komunitas') if i.isdigit()}
        mulai, selesai = _waktu_formulir(form['tanggal_mulai']), _waktu_formulir(form['tanggal_selesai'])

        if not form['judul']:
            messages.error(request, 'Judul kegiatan wajib diisi.')
        elif not mulai or not selesai:
            messages.error(request, 'Isi tanggal dan jam mulai serta selesai.')
        elif selesai < mulai:
            messages.error(request, 'Waktu selesai tidak boleh lebih awal dari waktu mulai.')
        else:
            kegiatan = Kegiatan.objects.create(
                judul=form['judul'],
                deskripsi=form['deskripsi'],
                tanggal_mulai=mulai,
                tanggal_selesai=selesai,
                lokasi=form['lokasi'],
                jenis_kegiatan=form['jenis_kegiatan'] if form['jenis_kegiatan'] in Kegiatan.JENIS_VALUES else '',
                sumber=Kegiatan.SUMBER_ADMIN,
                dibuat_oleh=viewer,
            )
            if kom_ids:
                kegiatan.komunitas.set(Komunitas.objects.filter(pk__in=kom_ids))
            log.catat(log.PENGURUS, f'Menambahkan kegiatan {kegiatan.kode} "{kegiatan.judul}"', viewer, kegiatan)
            messages.success(request, f'Kegiatan {kegiatan.kode} ditambahkan. Sekarang kamu bisa menambahkan peserta.')
            return redirect('admin_kegiatan_detail', kode=kegiatan.kode)

    return render_admin(request, viewer, 'admin_kegiatan_tambah.html', 'kegiatan', {
        'form':          form,
        'kom_ids':       kom_ids,
        'jenis_choices': Kegiatan.JENIS_CHOICES,
        'komunitas_all': Komunitas.objects.order_by('nama_komunitas').only('id', 'nama_komunitas', 'kode'),
    })


@khusus_admin
def admin_kegiatan_edit(request, viewer, kode):
    kegiatan = get_object_or_404(Kegiatan, kode=kode)

    if request.method == 'POST':
        if request.POST.get('hapus_peserta', '').strip():
            ka = (KegiatanAnggota.objects.filter(pk=angka(request.POST['hapus_peserta']), kegiatan=kegiatan)
                  .select_related('member').first())
            if ka:
                ka.delete()
                log.catat(log.PENGURUS, f'Menghapus {ka.member.display_label} dari peserta {kegiatan.kode}',
                          viewer, kegiatan)
            messages.success(request, 'Peserta dihapus dari kegiatan.')
            return redirect('admin_kegiatan_edit', kode=kegiatan.kode)

        if request.POST.get('hapus_komunitas', '').strip():
            kom = Komunitas.objects.filter(pk=angka(request.POST['hapus_komunitas'])).first()
            if kom:
                kegiatan.komunitas.remove(kom)
                kegiatan.kunci_field('komunitas')
                log.catat(log.PENGURUS, f'Melepas {kom.nama_komunitas} dari kegiatan {kegiatan.kode}', viewer, kegiatan)
            return redirect('admin_kegiatan_edit', kode=kegiatan.kode)

        if '_add_komunitas' in request.POST:
            kom = Komunitas.objects.filter(pk=angka(request.POST.get('new_komunitas_id'))).first()
            if kom:
                kegiatan.komunitas.add(kom)
                kegiatan.kunci_field('komunitas')
                log.catat(log.PENGURUS, f'Mengaitkan {kom.nama_komunitas} ke kegiatan {kegiatan.kode}', viewer, kegiatan)
            return redirect('admin_kegiatan_edit', kode=kegiatan.kode)

        if '_add_peserta' in request.POST:
            target = Member.objects.filter(pk=angka(request.POST.get('new_member_id'))).first()
            if not target:
                messages.error(request, 'Pilih anggota dari daftar pencarian.')
                return redirect('admin_kegiatan_edit', kode=kegiatan.kode)
            role = request.POST.get('role', 'peserta').strip()
            obj, created = KegiatanAnggota.objects.get_or_create(
                kegiatan=kegiatan, member=target,
                defaults={
                    'role':        role if role in PERAN_KEGIATAN else 'peserta',
                    'catatan':     request.POST.get('catatan', '').strip()[:200],
                    'status':      KegiatanAnggota.STATUS_TERVERIFIKASI,
                    'added_by':    viewer,
                    'verified_by': viewer,
                    'verified_at': timezone.now(),
                },
            )
            if created:
                log.catat(log.PENGURUS, f'Menambahkan {target.display_label} sebagai '
                                        f'{obj.get_role_display().lower()} di {kegiatan.kode}', viewer, kegiatan)
                messages.success(request, f'{target.display_label} ditambahkan sebagai {obj.get_role_display().lower()}.')
            else:
                messages.info(request, f'{target.display_label} sudah ada di daftar peserta.')
            return redirect('admin_kegiatan_edit', kode=kegiatan.kode)

        # Simpan utama
        lama = {f: getattr(kegiatan, f) for f in
                ('judul', 'deskripsi', 'lokasi', 'jenis_kegiatan', 'tanggal_mulai', 'tanggal_selesai')}
        judul = request.POST.get('judul', '').strip()
        if judul:
            kegiatan.judul = judul
        kegiatan.deskripsi = request.POST.get('deskripsi', '').replace('\r\n', '\n').strip()
        kegiatan.lokasi    = request.POST.get('lokasi', '').strip()

        new_jenis = request.POST.get('jenis_kegiatan', '')
        if new_jenis in Kegiatan.JENIS_VALUES or new_jenis == '':
            kegiatan.jenis_kegiatan = new_jenis

        for field in ('tanggal_mulai', 'tanggal_selesai'):
            dt = _waktu_formulir(request.POST.get(field, '').strip())
            # Formulir hanya sampai menit: detik yang tersimpan bukan perubahan
            if dt and dt != getattr(kegiatan, field).replace(second=0, microsecond=0):
                setattr(kegiatan, field, dt)

        # Hanya field yang benar-benar diubah yang dikunci dari sinkron dashboard
        diubah = [f for f, v in lama.items() if getattr(kegiatan, f) != v]
        if not diubah:
            messages.info(request, 'Tidak ada yang berubah.')
            return redirect('admin_kegiatan_detail', kode=kegiatan.kode)
        kegiatan.field_dikunci = kegiatan.field_dikunci + [f for f in diubah if f not in kegiatan.field_dikunci]
        kegiatan.save(update_fields=diubah + ['field_dikunci', 'updated_at'])
        log.catat(log.PENGURUS, f'Mengubah kegiatan {kegiatan.kode}: {", ".join(_LABEL_FIELD[f] for f in diubah)}',
                  viewer, kegiatan)
        messages.success(request, 'Perubahan kegiatan tersimpan.')
        return redirect('admin_kegiatan_detail', kode=kegiatan.kode)

    komunitas_terpilih = kegiatan.komunitas.all()
    komunitas_tersedia = (Komunitas.objects.exclude(pk__in=komunitas_terpilih.values('id'))
                          .order_by('nama_komunitas').values('id', 'nama_komunitas', 'kode'))
    # Yang pernah ditolak juga dikecualikan: satu anggota hanya punya satu catatan per kegiatan
    anggota_tersedia = (Member.objects.exclude(pk__in=kegiatan.peserta.values('member_id'))
                        .order_by('display_name', 'wikimedia_username', 'email'))
    return render_admin(request, viewer, 'admin_kegiatan_edit.html', 'kegiatan', {
        'kegiatan':           kegiatan,
        'komunitas_terpilih': komunitas_terpilih,
        'komunitas_data':     [{'id': k['id'], 'nama': k['nama_komunitas'], 'sub': k['kode'] or ''}
                               for k in komunitas_tersedia],
        'anggota_data':       [{'id': m.pk, 'nama': m.display_label, 'sub': m.wikimedia_username or m.email}
                               for m in anggota_tersedia],
        'role_choices':       KegiatanAnggota.ROLE_CHOICES,
        'peserta_qs':         _peserta(kegiatan),
        'jumlah_riwayat':     kegiatan.peserta.count(),
        'jumlah_terverifikasi': kegiatan.peserta.filter(status=KegiatanAnggota.STATUS_TERVERIFIKASI).count(),
    })


@khusus_admin
def admin_kegiatan_hapus(request, viewer, kode):
    """Hapus kegiatan yang salah dibuat, beserta riwayat pesertanya."""
    kegiatan = get_object_or_404(Kegiatan, kode=kode)
    if request.method != 'POST':
        return redirect('admin_kegiatan_edit', kode=kode)

    jumlah = kegiatan.peserta.count()
    # Kegiatan dari situs WMID tidak ditarik lagi oleh sinkron berikutnya
    if kegiatan.external_slug:
        SkippedExternalSlug.objects.get_or_create(slug=kegiatan.external_slug)
    kegiatan.delete()

    log.catat(log.PENGURUS, f'Menghapus kegiatan {kegiatan.kode} “{kegiatan.judul}” beserta {jumlah} riwayat peserta',
              viewer)
    messages.success(request, f'Kegiatan {kegiatan.kode} dihapus.')
    return redirect('admin_kegiatan_data')


@khusus_admin
def admin_kegiatan_sync_meta(request, viewer, kode):
    """Ambil pendaftar Event Meta kegiatan ini dan samakan dengan daftar peserta."""
    kegiatan = get_object_or_404(Kegiatan, kode=kode)
    if request.method != 'POST' or not kegiatan.meta_event_id:
        return redirect('admin_kegiatan_detail', kode=kode)

    try:
        hasil = sync_peserta_meta(kegiatan, viewer)
    except (requests.RequestException, ValueError, KeyError) as e:
        logger.warning('Ambil peserta Event Meta %s gagal: %s', kegiatan.meta_event_id, e)
        log.catat(log.SINKRON, f'Sinkron peserta Event Meta {kegiatan.kode} gagal', viewer, kegiatan)
        messages.error(request, 'Data peserta dari Meta-Wiki tidak bisa diambil saat ini. Coba lagi nanti.')
        return redirect('admin_kegiatan_detail', kode=kode)

    log.catat(log.SINKRON, f'Sinkron peserta Event Meta {kegiatan.kode}: {log.ringkas_hasil(hasil)}', viewer, kegiatan)
    pesan = (f"{hasil['total_meta']} pendaftar publik di Event Meta: {hasil['baru']} peserta baru, "
             f"{hasil['diverifikasi']} diverifikasi, {hasil['belum_terhubung']} belum terhubung ke akun di sini")
    if hasil['dihapus']:
        pesan += f", {hasil['dihapus']} dihapus karena batal di Meta"
    pesan += '.'
    if hasil['privat']:
        pesan += f" {hasil['privat']} pendaftar memilih privat dan tidak bisa diambil: tambahkan manual."
    messages.success(request, pesan)
    return redirect('admin_kegiatan_detail', kode=kode)


@khusus_admin(json=True)
def admin_kegiatan_import(request, viewer, kode):
    if request.method != 'POST':
        return JsonResponse({'error': 'method_not_allowed'}, status=405)

    kegiatan = get_object_or_404(Kegiatan, kode=kode)
    try:
        rows = json.loads(request.body).get('rows', [])
        if not isinstance(rows, list):
            raise ValueError
    except (json.JSONDecodeError, ValueError, AttributeError):
        return JsonResponse({'error': 'invalid_payload'}, status=400)

    imported = skipped_dup = skipped_no_data = 0
    for item in rows:
        email = (item.get('email') or '').strip().lower()
        if not email:
            skipped_no_data += 1
            continue

        nama = (item.get('nama') or '').strip()[:200]
        role = item.get('role', 'peserta')
        member = Member.objects.filter(email=email).first() or Member.objects.create(
            email=email,
            display_name=nama or email.split('@')[0],
            auth_method=Member.AUTH_IMPORT,
            phone=(item.get('hp') or '').strip()[:20],
        )
        _, created = KegiatanAnggota.objects.get_or_create(
            kegiatan=kegiatan, member=member,
            defaults={
                'role':     role if role in PERAN_KEGIATAN else 'peserta',
                'status':   KegiatanAnggota.STATUS_TERVERIFIKASI,
                'added_by': viewer,
            },
        )
        if created:
            imported += 1
        else:
            skipped_dup += 1

    log.catat(log.PENGURUS, f'Mengimpor peserta {kegiatan.kode}: {imported} baru, {skipped_dup} sudah ada, '
                            f'{skipped_no_data} tanpa email', viewer, kegiatan)
    return JsonResponse({
        'ok': True,
        'imported': imported,
        'skipped_duplicate': skipped_dup,
        'skipped_no_data': skipped_no_data,
    })
