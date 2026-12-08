from django.contrib import messages
from django.shortcuts import redirect
from django.utils import timezone

from directory.models import Kegiatan, KegiatanAnggota, KomunitasAnggota, KomunitasAnggotaPending, Member
from ._umum import PERAN_KEGIATAN, angka, khusus_admin, render_admin


@khusus_admin
def admin_kegiatan_list(request, viewer):
    """Antrean verifikasi: catatan kegiatan anggota dan permintaan gabung/keluar komunitas."""
    pending_kg = (KegiatanAnggota.objects
                  .filter(status=KegiatanAnggota.STATUS_MENUNGGU)
                  .select_related('member', 'kegiatan')
                  .order_by('created_at'))
    pending_kom = KomunitasAnggotaPending.objects.select_related('member', 'komunitas').order_by('created_at')

    return render_admin(request, viewer, 'admin_kegiatan_list.html', 'verifikasi', {
        'pending':       pending_kg,
        'pending_kom':   pending_kom,
        'pending_count': pending_kg.count() + pending_kom.count(),
    })


@khusus_admin
def admin_komunitas_verify(request, viewer, entry_id):
    if request.method != 'POST':
        return redirect('admin_verifikasi')

    entry = KomunitasAnggotaPending.objects.filter(pk=entry_id).select_related('member', 'komunitas').first()
    if not entry:
        messages.error(request, 'Permintaan ini sudah tidak ada. Mungkin sudah diproses pengurus lain.')
        return redirect('admin_verifikasi')

    action = request.POST.get('action', '').strip()
    name   = entry.member.display_label
    kom    = entry.komunitas.nama_komunitas

    if action == 'terima':
        if entry.tipe == KomunitasAnggotaPending.TIPE_GABUNG:
            KomunitasAnggota.objects.get_or_create(member=entry.member, komunitas=entry.komunitas,
                                                   defaults={'added_by': viewer})
            messages.success(request, f'{name} sekarang anggota {kom}.')
        elif entry.tipe == KomunitasAnggotaPending.TIPE_KELUAR:
            KomunitasAnggota.objects.filter(member=entry.member, komunitas=entry.komunitas).delete()
            messages.success(request, f'{name} sudah keluar dari {kom}.')
        entry.delete()
    elif action == 'tolak':
        entry.delete()
        messages.info(request, f'Permintaan {name} ditolak.')

    return redirect('admin_verifikasi')


@khusus_admin
def admin_kegiatan_verify(request, viewer, entry_id):
    if request.method != 'POST':
        return redirect('admin_verifikasi')

    entry = KegiatanAnggota.objects.filter(pk=entry_id).select_related('kegiatan', 'member').first()
    if not entry:
        messages.error(request, 'Permintaan ini sudah tidak ada. Mungkin sudah diproses pengurus lain.')
        return redirect('admin_verifikasi')

    action = request.POST.get('action', '').strip()
    if action == 'terima':
        entry.status, entry.verified_by, entry.verified_at = KegiatanAnggota.STATUS_TERVERIFIKASI, viewer, timezone.now()
        entry.save(update_fields=['status', 'verified_by', 'verified_at'])
        messages.success(request, f'Riwayat {entry.member.display_label} terverifikasi.')
    elif action == 'tolak':
        name = entry.member.display_label
        entry.delete()
        messages.info(request, f'Catatan {name} ditolak dan dihapus.')

    return redirect('admin_verifikasi')


@khusus_admin
def admin_kegiatan_assign(request, viewer, kode):
    """Admin menambahkan anggota ke kegiatan langsung sebagai peserta terverifikasi."""
    if request.method != 'POST':
        return redirect('admin_verifikasi')

    kegiatan = Kegiatan.objects.filter(kode=kode).first()
    if not kegiatan:
        messages.error(request, 'Kegiatan tidak ditemukan.')
        return redirect('admin_verifikasi')

    target = Member.objects.filter(pk=angka(request.POST.get('member_id'))).first()
    if not target:
        messages.error(request, 'Anggota tidak ditemukan.')
        return redirect('kegiatan_detail', kode=kode)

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
        messages.success(request, f'{target.display_label} ditambahkan sebagai {obj.get_role_display().lower()}.')
    else:
        messages.info(request, f'{target.display_label} sudah ada di daftar peserta.')
    return redirect('kegiatan_detail', kode=kode)
