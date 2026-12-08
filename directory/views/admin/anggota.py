from django.contrib import messages
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone

from directory.models import Kegiatan, KegiatanAnggota, Komunitas, KomunitasAnggota, Member
from ._umum import PERAN_KEGIATAN, angka, khusus_admin, paginate, peserta_terverifikasi, render_admin


def _riwayat(target):
    return (target.riwayat_kegiatan
            .exclude(status=KegiatanAnggota.STATUS_DITOLAK)
            .select_related('kegiatan')
            .order_by('-kegiatan__tanggal_mulai'))


@khusus_admin
def admin_anggota(request, viewer):
    q     = request.GET.get('q', '').strip()
    avail = request.GET.get('avail', '')
    kom   = request.GET.get('komunitas', '')
    sort  = request.GET.get('sort', 'nama')

    qs = (
        Member.objects
        .annotate(
            kg_verified=peserta_terverifikasi('riwayat_kegiatan'),
            kg_total=Count('riwayat_kegiatan', distinct=True),
        )
        .prefetch_related('keanggotaan__komunitas')
    )
    if q:
        qs = qs.filter(
            Q(display_name__icontains=q) | Q(email__icontains=q) |
            Q(location__icontains=q) | Q(wikimedia_username__icontains=q)
        )
    if avail:
        qs = qs.filter(availability=avail)
    if kom:
        qs = qs.filter(keanggotaan__komunitas__slug=kom).distinct()

    sort_map = {
        'nama':      ('display_name', 'email'),
        'kg-desc':   ('-kg_verified', 'display_name'),
        'kg-asc':    ('kg_verified', 'display_name'),
        'join-desc': ('-created_at',),
    }
    # Akun hasil impor yang belum mendaftar sendiri ditaruh paling bawah
    qs = qs.annotate(
        _is_import=Case(When(auth_method=Member.AUTH_IMPORT, then=Value(1)), default=Value(0),
                        output_field=IntegerField())
    ).order_by('_is_import', *sort_map.get(sort, sort_map['nama']))

    return render_admin(request, viewer, 'admin_anggota.html', 'anggota', {
        **paginate(qs, request, per_page=25),
        'komunitas_all': Komunitas.objects.order_by('nama_komunitas'),
        'q': q, 'avail': avail, 'kom': kom, 'sort': sort,
    })


@khusus_admin(json=True)
def admin_anggota_export(request, viewer):
    avail_labels = dict(Member.AVAIL_CHOICES)
    role_labels  = dict(Member.ROLE_CHOICES)
    qs = (
        Member.objects
        .annotate(kg_verified=peserta_terverifikasi('riwayat_kegiatan'))
        .prefetch_related('keanggotaan__komunitas')
        .order_by('display_name', 'email')
    )
    rows = [{
        'display_name':       m.display_name or '',
        'wikimedia_username': m.wikimedia_username or '',
        'email':              m.email or '',
        'phone':              m.phone or '',
        'role':               role_labels.get(m.role, m.role),
        'availability':       avail_labels.get(m.availability, m.availability),
        'wiki_verified':      'Ya' if m.wiki_verified else 'Tidak',
        'location':           m.location or '',
        'skills':             m.skills or '',
        'joined_wmid_at':     m.joined_wmid_at.strftime('%d/%m/%Y') if m.joined_wmid_at else '',
        'created_at':         m.created_at.strftime('%d/%m/%Y') if m.created_at else '',
        'edit_count':         m.edit_count,
        'kg_verified':        m.kg_verified,
        'komunitas':          ', '.join(ka.komunitas.nama_komunitas for ka in m.keanggotaan.all()),
        'bio':                m.bio or '',
    } for m in qs]
    return JsonResponse({'rows': rows})


@khusus_admin
def admin_anggota_detail(request, viewer, pk):
    target = get_object_or_404(
        Member.objects.prefetch_related(
            'keanggotaan__komunitas',
            'riwayat_kegiatan__kegiatan',
            'riwayat_kegiatan__kegiatan__komunitas',
        ),
        pk=pk,
    )
    return render_admin(request, viewer, 'admin_anggota_detail.html', 'anggota', {
        'target':  target,
        'riwayat': _riwayat(target),
    })


@khusus_admin
def admin_anggota_edit(request, viewer, pk):
    target = get_object_or_404(Member, pk=pk)

    if request.method == 'POST':
        # Hapus satu riwayat
        if request.POST.get('hapus_riwayat', '').strip():
            KegiatanAnggota.objects.filter(pk=angka(request.POST['hapus_riwayat']), member=target).delete()
            return redirect('admin_anggota_edit', pk=target.pk)

        # Tambah riwayat
        if '_add_kegiatan' in request.POST:
            kg = Kegiatan.objects.filter(pk=angka(request.POST.get('new_kegiatan_id'))).first()
            role = request.POST.get('new_kegiatan_role', 'peserta')
            if kg:
                KegiatanAnggota.objects.get_or_create(
                    kegiatan=kg, member=target,
                    defaults={
                        'role':        role if role in PERAN_KEGIATAN else 'peserta',
                        'status':      KegiatanAnggota.STATUS_TERVERIFIKASI,
                        'added_by':    viewer,
                        'verified_by': viewer,
                        'verified_at': timezone.now(),
                    },
                )
            return redirect('admin_anggota_edit', pk=target.pk)

        # Simpan utama
        new_role = request.POST.get('role', '')
        if new_role in (Member.ROLE_USER, Member.ROLE_ADMIN):
            if target.pk == viewer.pk and new_role != Member.ROLE_ADMIN:
                messages.error(request, 'Kamu tidak bisa mengubah peranmu sendiri. Minta pengurus lain untuk mengubahnya.')
                return redirect('admin_anggota_edit', pk=target.pk)
            target.role = new_role

        new_avail = request.POST.get('availability', '')
        if new_avail in dict(Member.AVAIL_CHOICES):
            target.availability = new_avail
        target.save(update_fields=['role', 'availability'])

        kom_ids = {int(k) for k in request.POST.getlist('komunitas') if k.isdigit()}
        current_koms = set(target.keanggotaan.values_list('komunitas_id', flat=True))
        for kid in kom_ids - current_koms:
            KomunitasAnggota.objects.get_or_create(member=target, komunitas_id=kid, defaults={'added_by': viewer})
        KomunitasAnggota.objects.filter(member=target, komunitas_id__in=current_koms - kom_ids).delete()

        for r in target.riwayat_kegiatan.exclude(status=KegiatanAnggota.STATUS_DITOLAK):
            new_status = request.POST.get(f'riwayat_{r.pk}_status', '')
            new_r_role = request.POST.get(f'riwayat_{r.pk}_role', '')
            changed = []
            if (new_status in (KegiatanAnggota.STATUS_MENUNGGU, KegiatanAnggota.STATUS_TERVERIFIKASI)
                    and new_status != r.status):
                r.status = new_status
                if new_status == KegiatanAnggota.STATUS_TERVERIFIKASI:
                    r.verified_by = viewer
                    r.verified_at = timezone.now()
                changed += ['status', 'verified_by', 'verified_at']
            if new_r_role in PERAN_KEGIATAN and new_r_role != r.role:
                r.role = new_r_role
                changed.append('role')
            if changed:
                r.save(update_fields=changed)

        messages.success(request, 'Perubahan data anggota tersimpan.')
        return redirect('admin_anggota_detail', pk=target.pk)

    return render_admin(request, viewer, 'admin_anggota_edit.html', 'anggota', {
        'target':            target,
        'riwayat':           _riwayat(target),
        'komunitas_all':     Komunitas.objects.order_by('nama_komunitas'),
        'member_kom_ids':    set(target.keanggotaan.values_list('komunitas_id', flat=True)),
        'kegiatan_tersedia': (Kegiatan.objects.exclude(peserta__member=target).order_by('-tanggal_mulai')
                              .values('id', 'judul', 'kode', 'tanggal_mulai')),
    })
