"""Pendaftaran akun dengan email. Bila SMTP tersedia, email harus diverifikasi lewat tautan sebelum akun dibuat."""
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from directory import log_aktivitas as log
from directory import surel
from directory.models import Member, PendaftaranTertunda
from .auth import _get_client_ip, _ip_valid, _sandi_valid
from .utils import get_session_member, masuk_sesi

_TERLALU_SERING = ('Email verifikasi sudah dikirim beberapa kali dalam 1 jam terakhir. '
                   'Periksa kotak masuk dan folder spam, atau coba lagi nanti.')


def _cek_isian(request, email, display_name, password, password2):
    """True bila isian formulir daftar bisa diproses. Pesan kesalahan langsung ditambahkan ke messages."""
    ok = True
    if not display_name:
        messages.error(request, 'Nama lengkap belum diisi.')
        ok = False
    if not email:
        messages.error(request, 'Email belum diisi.')
        ok = False
    if not _sandi_valid(request, password, password2):
        ok = False
    if email and Member.objects.filter(email=email).exclude(auth_method=Member.AUTH_IMPORT).exists():
        messages.error(request, 'Email ini sudah punya akun. Masuk dengan email tersebut.')
        ok = False
    return ok


def _selesaikan_pendaftaran(request, email, display_name, password_hash):
    """Buat akun, atau klaim akun hasil impor dengan email yang sama, lalu masuk."""
    shadow = Member.objects.filter(email=email, auth_method=Member.AUTH_IMPORT).first()
    if shadow:
        shadow.display_name = display_name
        shadow.password_hash = password_hash
        shadow.auth_method = Member.AUTH_EMAIL
        shadow.save(update_fields=['display_name', 'password_hash', 'auth_method'])
        log.catat(log.ANGGOTA, 'Mendaftar dan mengklaim akun hasil impor', shadow, shadow)
        member = shadow
    else:
        member = Member.objects.create(email=email, display_name=display_name, password_hash=password_hash,
                                       auth_method=Member.AUTH_EMAIL, wiki_verified=False)
        log.catat(log.ANGGOTA, 'Mendaftar akun baru', member, member)

    masuk_sesi(request, member)
    pesan = 'Akunmu sudah jadi. Selamat datang di Direktori Sukarelawan WMID.'
    if shadow:
        riwayat = shadow.riwayat_kegiatan.filter(status='terverifikasi').count()
        if riwayat:
            pesan += f' {riwayat} riwayat kegiatanmu yang lama sudah tersambung ke akun ini.'
    messages.success(request, pesan)
    return redirect('profile')


def _terlalu_sering(email):
    sejam_lalu = timezone.now() - timedelta(hours=1)
    return PendaftaranTertunda.objects.filter(email=email, dibuat__gte=sejam_lalu).count() \
        >= surel.MAKS_PERMINTAAN_PER_JAM


def _kirim_verifikasi(request, email, display_name, password_hash):
    token, token_hash = surel.buat_token()
    PendaftaranTertunda.objects.create(email=email, display_name=display_name,
                                       password_hash=password_hash, token_hash=token_hash)
    surel.kirim('Verifikasi email untuk Sukarelawan Wikimedia Indonesia', 'directory/email/verifikasi_daftar.txt',
                {'nama': display_name,
                 'tautan': request.build_absolute_uri(reverse('daftar_verifikasi', args=[token])),
                 'jam': PendaftaranTertunda.BERLAKU_JAM},
                email)
    request.session['daftar_email'] = email


def register(request):
    if get_session_member(request):
        return redirect('profile')

    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        display_name = request.POST.get('display_name', '').strip()[:200]
        password = request.POST.get('password', '')

        if not _cek_isian(request, email, display_name, password, request.POST.get('password2', '')):
            return render(request, 'directory/register.html', {'email': email, 'display_name': display_name})

        if not settings.EMAIL_AKTIF:
            return _selesaikan_pendaftaran(request, email, display_name, make_password(password))

        if _terlalu_sering(email):
            log.catat(log.KEAMANAN, f'Pendaftaran dengan email {email} ditolak: lebih dari '
                                    f'{surel.MAKS_PERMINTAAN_PER_JAM} email verifikasi dalam 1 jam',
                      ip=_ip_valid(_get_client_ip(request)))
            messages.error(request, _TERLALU_SERING)
            return render(request, 'directory/register.html', {'email': email, 'display_name': display_name})

        _kirim_verifikasi(request, email, display_name, make_password(password))
        return redirect('daftar_cek_email')

    return render(request, 'directory/register.html', {})


def daftar_cek_email(request):
    email = request.session.get('daftar_email')
    if not email or get_session_member(request):
        return redirect('register')
    return render(request, 'directory/daftar_cek_email.html', {'email': email,
                                                               'jam': PendaftaranTertunda.BERLAKU_JAM})


@require_POST
def daftar_kirim_ulang(request):
    email = request.session.get('daftar_email')
    batas = timezone.now() - timedelta(hours=PendaftaranTertunda.BERLAKU_JAM)
    terakhir = PendaftaranTertunda.objects.filter(email=email, dibuat__gte=batas).first() if email else None
    if not terakhir:
        messages.error(request, 'Pendaftaranmu sudah kedaluwarsa. Isi formulir daftar sekali lagi.')
        return redirect('register')
    if _terlalu_sering(email):
        messages.error(request, _TERLALU_SERING)
    else:
        _kirim_verifikasi(request, email, terakhir.display_name, terakhir.password_hash)
        messages.success(request, f'Email verifikasi sudah dikirim ulang ke {email}.')
    return redirect('daftar_cek_email')


def daftar_verifikasi(request, token):
    batas = timezone.now() - timedelta(hours=PendaftaranTertunda.BERLAKU_JAM)
    entri = PendaftaranTertunda.objects.filter(token_hash=surel.hash_token(token), dibuat__gte=batas).first()
    if not entri:
        messages.error(request, 'Tautan verifikasi ini sudah dipakai atau kedaluwarsa. '
                                'Kalau akunmu sudah jadi, langsung masuk. Kalau belum, daftar sekali lagi.')
        return redirect('email_login')

    with transaction.atomic():
        # Kunci semua pendaftaran untuk email ini supaya dua tautan yang diklik bersamaan tidak membuat dua akun
        semua = PendaftaranTertunda.objects.select_for_update().filter(email=entri.email)
        if not semua.filter(pk=entri.pk).exists():
            return redirect('email_login')
        semua.delete()
        if Member.objects.filter(email=entri.email).exclude(auth_method=Member.AUTH_IMPORT).exists():
            messages.info(request, 'Email ini sudah punya akun. Masuk dengan email tersebut.')
            return redirect('email_login')
        request.session.pop('daftar_email', None)
        return _selesaikan_pendaftaran(request, entri.email, entri.display_name, entri.password_hash)
