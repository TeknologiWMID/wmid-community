from django.contrib import messages
from django.shortcuts import redirect
from django.utils import timezone

from directory import log_aktivitas as log
from directory.models import KegiatanAnggota, KomunitasAnggota, KomunitasAnggotaPending
from ._umum import khusus_admin, render_admin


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
            log.catat(log.VERIFIKASI, f'Menerima {name} bergabung dengan {kom}', viewer, entry.komunitas)
            messages.success(request, f'{name} sekarang anggota {kom}.')
        elif entry.tipe == KomunitasAnggotaPending.TIPE_KELUAR:
            KomunitasAnggota.objects.filter(member=entry.member, komunitas=entry.komunitas).delete()
            log.catat(log.VERIFIKASI, f'Menerima {name} keluar dari {kom}', viewer, entry.komunitas)
            messages.success(request, f'{name} sudah keluar dari {kom}.')
        entry.delete()
    elif action == 'tolak':
        entry.delete()
        arah = 'bergabung dengan' if entry.tipe == KomunitasAnggotaPending.TIPE_GABUNG else 'keluar dari'
        log.catat(log.VERIFIKASI, f'Menolak permintaan {name} {arah} {kom}', viewer, entry.komunitas)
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
        log.catat(log.VERIFIKASI, f'Memverifikasi riwayat {entry.member.display_label} di {entry.kegiatan.kode}',
                  viewer, entry.kegiatan)
        messages.success(request, f'Riwayat {entry.member.display_label} terverifikasi.')
    elif action == 'tolak':
        name = entry.member.display_label
        entry.delete()
        log.catat(log.VERIFIKASI, f'Menolak catatan {name} di {entry.kegiatan.kode}', viewer, entry.kegiatan)
        messages.info(request, f'Catatan {name} ditolak dan dihapus.')

    return redirect('admin_verifikasi')

