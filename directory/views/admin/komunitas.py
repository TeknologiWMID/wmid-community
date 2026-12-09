from django.contrib import messages
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect

from directory import log_aktivitas as log
from directory.models import Kegiatan, Komunitas, KomunitasAnggota, Member
from ._umum import angka, kegiatan_per_jenis, khusus_admin, paginate, peserta_terverifikasi, render_admin, saringan_aktif


@khusus_admin
def admin_komunitas(request, viewer):
    q     = request.GET.get('q', '').strip()
    jenis = request.GET.get('jenis', '')
    sort  = request.GET.get('sort', 'anggota')

    qs = Komunitas.objects.annotate(anggota_count=Count('anggota', distinct=True), **kegiatan_per_jenis())
    if q:
        qs = qs.filter(nama_komunitas__icontains=q)
    if jenis:
        qs = qs.filter(jenis_komunitas=jenis)

    sort_map = {
        'anggota':      ('-anggota_count', 'nama_komunitas'),
        'kegiatan':     ('-kg_count', 'nama_komunitas'),
        'kegiatan-asc': ('kg_count', 'nama_komunitas'),
        'nama':         ('nama_komunitas',),
    }
    qs = qs.order_by(*sort_map.get(sort, sort_map['anggota']))

    return render_admin(request, viewer, 'admin_komunitas.html', 'komunitas', {
        **paginate(qs, request),
        **saringan_aktif(request, {'q': f'“{q}”', 'jenis': dict(Komunitas.JENIS_CHOICES).get(jenis, jenis)}),
        'q': q, 'jenis': jenis, 'sort': sort,
    })


@khusus_admin(json=True)
def admin_komunitas_export(request, viewer):
    jenis_labels = dict(Komunitas.JENIS_CHOICES)
    per_jenis = kegiatan_per_jenis()
    qs = (
        Komunitas.objects
        .select_related('narahubung')
        .annotate(anggota_count=Count('anggota', distinct=True), **per_jenis)
        .order_by('nama_komunitas')
    )
    rows = [{
        'nama_komunitas':    k.nama_komunitas,
        'kode':              k.kode,
        'slug':              k.slug,
        'jenis_komunitas':   jenis_labels.get(k.jenis_komunitas, k.jenis_komunitas or ''),
        'narahubung':        k.narahubung.display_label if k.narahubung else '',
        'status':            'Aktif' if k.is_active else 'Tidak aktif',
        'deskripsi':         k.deskripsi or '',
        'pranala_informasi': k.pranala_informasi or '',
        'anggota_count':     k.anggota_count,
        **{kolom: getattr(k, kolom) for kolom in per_jenis},
    } for k in qs]
    return JsonResponse({'rows': rows})


@khusus_admin
def admin_komunitas_detail(request, viewer, slug):
    komunitas = get_object_or_404(Komunitas.objects.select_related('narahubung'), slug=slug)
    anggota_qs = (
        komunitas.anggota
        .select_related('member')
        .annotate(kg_verified=peserta_terverifikasi('member__riwayat_kegiatan'))
        .order_by('member__display_name', 'member__email')
    )
    kegiatan_qs = (
        Kegiatan.objects
        .filter(komunitas=komunitas)
        .annotate(peserta_count=peserta_terverifikasi())
        .order_by('-tanggal_mulai')
    )
    per_jenis = dict(Kegiatan.objects.filter(komunitas=komunitas)
                     .values_list('jenis_kegiatan').annotate(n=Count('id')).order_by())

    return render_admin(request, viewer, 'admin_komunitas_detail.html', 'komunitas', {
        'komunitas':     komunitas,
        'anggota_qs':    anggota_qs,
        'kegiatan_qs':   kegiatan_qs,
        'jenis_summary': {label: per_jenis[nilai] for nilai, label in Kegiatan.JENIS_CHOICES if per_jenis.get(nilai)},
    })


@khusus_admin
def admin_komunitas_edit(request, viewer, slug):
    komunitas = get_object_or_404(Komunitas, slug=slug)

    if request.method == 'POST':
        if request.POST.get('hapus_anggota', '').strip():
            ka = (KomunitasAnggota.objects.filter(pk=angka(request.POST['hapus_anggota']), komunitas=komunitas)
                  .select_related('member').first())
            if ka:
                ka.delete()
                log.catat(log.PENGURUS, f'Mengeluarkan {ka.member.display_label} dari {komunitas.nama_komunitas}',
                          viewer, komunitas)
            return redirect('admin_komunitas_edit', slug=komunitas.slug)

        if request.POST.get('hapus_kegiatan', '').strip():
            kg = Kegiatan.objects.filter(pk=angka(request.POST['hapus_kegiatan'])).first()
            if kg:
                komunitas.kegiatan.remove(kg)
                kg.kunci_field('komunitas')
                log.catat(log.PENGURUS, f'Melepas kegiatan {kg.kode} dari {komunitas.nama_komunitas}', viewer, komunitas)
            return redirect('admin_komunitas_edit', slug=komunitas.slug)

        if '_add_anggota' in request.POST:
            m = Member.objects.filter(pk=angka(request.POST.get('new_member_id'))).first()
            if m:
                _, dibuat = KomunitasAnggota.objects.get_or_create(member=m, komunitas=komunitas,
                                                                   defaults={'added_by': viewer})
                if dibuat:
                    log.catat(log.PENGURUS, f'Menambahkan {m.display_label} ke {komunitas.nama_komunitas}',
                              viewer, komunitas)
            return redirect('admin_komunitas_edit', slug=komunitas.slug)

        if '_add_kegiatan' in request.POST:
            kg = Kegiatan.objects.filter(pk=angka(request.POST.get('new_kegiatan_id'))).first()
            if kg:
                komunitas.kegiatan.add(kg)
                kg.kunci_field('komunitas')
                log.catat(log.PENGURUS, f'Mengaitkan kegiatan {kg.kode} ke {komunitas.nama_komunitas}', viewer, komunitas)
            return redirect('admin_komunitas_edit', slug=komunitas.slug)

        # Simpan utama
        nama = request.POST.get('nama_komunitas', '').strip()
        if nama:
            komunitas.nama_komunitas = nama
        new_jenis = request.POST.get('jenis_komunitas', '')
        if new_jenis in dict(Komunitas.JENIS_CHOICES) or new_jenis == '':
            komunitas.jenis_komunitas = new_jenis
        komunitas.deskripsi         = request.POST.get('deskripsi', '')
        komunitas.pranala_informasi = request.POST.get('pranala_informasi', '').strip()
        komunitas.logo              = request.POST.get('logo', '').strip()
        komunitas.is_active         = 'is_active' in request.POST

        narahubung_id = request.POST.get('narahubung_id', '').strip()
        if not narahubung_id:
            komunitas.narahubung = None
        else:
            komunitas.narahubung = Member.objects.filter(pk=angka(narahubung_id)).first() or komunitas.narahubung

        komunitas.save(update_fields=['nama_komunitas', 'jenis_komunitas', 'deskripsi', 'pranala_informasi',
                                      'logo', 'is_active', 'narahubung'])
        log.catat(log.PENGURUS, f'Mengubah data komunitas {komunitas.nama_komunitas}', viewer, komunitas)
        messages.success(request, 'Perubahan data komunitas tersimpan.')
        return redirect('admin_komunitas_detail', slug=komunitas.slug)

    anggota_qs  = komunitas.anggota.select_related('member').order_by('member__display_name', 'member__email')
    kegiatan_qs = komunitas.kegiatan.order_by('-tanggal_mulai')

    return render_admin(request, viewer, 'admin_komunitas_edit.html', 'komunitas', {
        'komunitas':         komunitas,
        'anggota_qs':        anggota_qs,
        'kegiatan_qs':       kegiatan_qs,
        'anggota_tersedia':  (Member.objects.exclude(pk__in=anggota_qs.values('member_id'))
                              .order_by('display_name', 'email')
                              .values('id', 'display_name', 'wikimedia_username', 'email')),
        'kegiatan_tersedia': (Kegiatan.objects.exclude(pk__in=kegiatan_qs.values('id'))
                              .order_by('-tanggal_mulai').values('id', 'judul', 'kode', 'tanggal_mulai')),
    })
