"""Langkah kedua saat masuk: kode 6 angka dari email. Perangkat bisa diingat 30 hari."""
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.db.models import F
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.http import require_POST

from directory import log_aktivitas as log
from directory import surel
from directory.models import KodeMasuk
from .utils import ip_klien, masuk_sesi

INGAT_HARI = 30
MAKS_KODE_PER_JAM = 5
_SESI = 'kode_masuk'
_SALT_PERANGKAT = 'directory.perangkat-tepercaya'


def _hash_kode(member, kode):
    return salted_hmac('directory.kode-masuk', f'{member.pk}:{kode}').hexdigest()


def _nama_cookie(member):
    return f'perangkat_{member.pk}'


def _nilai_perangkat(member):
    # Ikut berubah saat kata sandi diganti, sehingga semua perangkat yang diingat harus memasukkan kode lagi
    return salted_hmac(_SALT_PERANGKAT, member.password_hash).hexdigest()


def perangkat_diingat(request, member):
    nilai = request.get_signed_cookie(_nama_cookie(member), default=None, salt=_SALT_PERANGKAT,
                                      max_age=INGAT_HARI * 86400)
    return nilai is not None and constant_time_compare(nilai, _nilai_perangkat(member))


def ingat_perangkat(response, member):
    response.set_signed_cookie(_nama_cookie(member), _nilai_perangkat(member), salt=_SALT_PERANGKAT,
                               max_age=INGAT_HARI * 86400, httponly=True, samesite='Lax',
                               secure=settings.SESSION_COOKIE_SECURE)


def selesai_masuk(request, member):
    masuk_sesi(request, member)
    messages.success(request, f'Selamat datang kembali, {member.display_name or member.email}.')
    return redirect('profile')


def _kirim_kode(request, member):
    """Kirim kode baru; kode sebelumnya hangus. False bila sudah terlalu sering dalam 1 jam."""
    sejam_lalu = timezone.now() - timedelta(hours=1)
    if member.kode_masuk.filter(dibuat__gte=sejam_lalu).count() >= MAKS_KODE_PER_JAM:
        log.catat(log.KEAMANAN, f'Kode masuk untuk {member.email} tidak dikirim: lebih dari '
                                f'{MAKS_KODE_PER_JAM} kode dalam 1 jam', objek=member, ip=ip_klien(request))
        return False
    member.kode_masuk.filter(dipakai__isnull=True).update(dipakai=timezone.now())
    kode = f'{secrets.randbelow(10 ** 6):06d}'
    entri = KodeMasuk.objects.create(member=member, kode_hash=_hash_kode(member, kode))
    surel.kirim(f'{kode} adalah kode masuk Sukarelawan Wikimedia Indonesia', 'directory/email/kode_masuk.txt',
                {'nama': member.display_name or member.email, 'kode': kode, 'menit': KodeMasuk.BERLAKU_MENIT},
                member.email)
    request.session[_SESI] = {'member': member.pk, 'kode': entri.pk}
    return True


def mulai(request, member):
    """Dipanggil setelah kata sandi benar."""
    if not settings.EMAIL_AKTIF or perangkat_diingat(request, member):
        return selesai_masuk(request, member)
    if not _kirim_kode(request, member):
        messages.error(request, 'Sudah terlalu banyak kode masuk yang dikirim dalam 1 jam terakhir. '
                                'Pakai kode di email terakhir, atau coba lagi nanti.')
        return redirect('email_login')
    return redirect('kode_masuk')


def _entri_berlaku(request):
    data = request.session.get(_SESI)
    if not data:
        return None
    batas = timezone.now() - timedelta(minutes=KodeMasuk.BERLAKU_MENIT)
    return (KodeMasuk.objects.select_related('member')
            .filter(pk=data['kode'], member_id=data['member'], dipakai__isnull=True, dibuat__gte=batas,
                    salah__lt=KodeMasuk.MAKS_SALAH)
            .first())


def _ulangi_dari_awal(request, pesan):
    request.session.pop(_SESI, None)
    messages.error(request, pesan)
    return redirect('email_login')


def kode_masuk(request):
    entri = _entri_berlaku(request)
    if not entri:
        if request.session.get(_SESI):
            return _ulangi_dari_awal(request, 'Kode masuk sudah kedaluwarsa. Masuk lagi untuk mendapat kode baru.')
        return redirect('email_login')
    member = entri.member

    if request.method == 'POST':
        kode = ''.join(c for c in request.POST.get('kode', '') if c.isdigit())
        if not constant_time_compare(_hash_kode(member, kode), entri.kode_hash):
            KodeMasuk.objects.filter(pk=entri.pk).update(salah=F('salah') + 1)
            entri.refresh_from_db(fields=['salah'])
            sisa = KodeMasuk.MAKS_SALAH - entri.salah
            if sisa <= 0:
                log.catat(log.KEAMANAN, f'Kode masuk untuk {member.email} hangus setelah '
                                        f'{KodeMasuk.MAKS_SALAH} kali salah', objek=member, ip=ip_klien(request))
                return _ulangi_dari_awal(request, 'Kode salah terlalu banyak kali. Masuk lagi untuk mendapat kode baru.')
            messages.error(request, f'Kode tidak cocok. Sisa {sisa} kali percobaan.')
            return render(request, 'directory/kode_masuk.html', {'email': member.email, 'ingat_hari': INGAT_HARI})

        # Hanya satu permintaan yang bisa memakai kode, walau dikirim bersamaan
        if not KodeMasuk.objects.filter(pk=entri.pk, dipakai__isnull=True).update(dipakai=timezone.now()):
            return _ulangi_dari_awal(request, 'Kode masuk sudah dipakai. Masuk lagi untuk mendapat kode baru.')
        request.session.pop(_SESI, None)
        response = selesai_masuk(request, member)
        if request.POST.get('ingat'):
            ingat_perangkat(response, member)
        return response

    return render(request, 'directory/kode_masuk.html', {'email': member.email, 'ingat_hari': INGAT_HARI})


@require_POST
def kode_masuk_kirim_ulang(request):
    data = request.session.get(_SESI)
    entri = KodeMasuk.objects.select_related('member').filter(pk=data['kode']).first() if data else None
    if not entri or entri.member_id != data['member']:
        return redirect('email_login')
    if entri.salah >= KodeMasuk.MAKS_SALAH:
        return _ulangi_dari_awal(request, 'Kode salah terlalu banyak kali. Masuk lagi untuk mendapat kode baru.')
    if _kirim_kode(request, entri.member):
        messages.success(request, f'Kode baru sudah dikirim ke {entri.member.email}.')
    else:
        messages.error(request, 'Sudah terlalu banyak kode yang dikirim dalam 1 jam terakhir. Coba lagi nanti.')
    return redirect('kode_masuk')
