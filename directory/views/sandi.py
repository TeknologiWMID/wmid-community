"""Lupa kata sandi: tautan atur ulang lewat email, berlaku 1 jam dan sekali pakai."""
import hashlib
import logging
import secrets
import threading
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.hashers import make_password
from django.core.mail import send_mail
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from directory import log_aktivitas as log
from directory.models import Member, TokenResetSandi
from .auth import _get_client_ip, _ip_valid, _sandi_valid
from .utils import get_session_member

logger = logging.getLogger(__name__)

MAKS_PERMINTAAN_PER_JAM = 3

_PESAN_TERKIRIM = ('Kalau email itu terdaftar, tautan untuk mengatur ulang kata sandi sudah dikirim ke sana. '
                   'Periksa kotak masuk dan folder spam. Tautannya berlaku 1 jam.')
_TAUTAN_TIDAK_BERLAKU = 'Tautan ini sudah tidak berlaku. Minta tautan baru di bawah.'


def _hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _jalankan_latar(fungsi):
    """Kirim email di belakang supaya waktu jawaban sama untuk email terdaftar maupun tidak."""
    threading.Thread(target=fungsi, daemon=True).start()


def _kirim_email(member, tautan):
    subjek = 'Atur ulang kata sandi Sukarelawan Wikimedia Indonesia'
    isi = render_to_string('directory/email/reset_sandi.txt', {
        'nama': member.display_name or member.email,
        'tautan': tautan,
        'menit': TokenResetSandi.BERLAKU_MENIT,
    })

    def kirim():
        try:
            send_mail(subjek, isi, None, [member.email])
        except Exception:
            logger.exception('Gagal mengirim email atur ulang kata sandi ke anggota %s', member.pk)

    _jalankan_latar(kirim)


def _pastikan_email_aktif():
    if not settings.EMAIL_AKTIF:
        raise Http404


def lupa_sandi(request):
    _pastikan_email_aktif()
    if get_session_member(request):
        return redirect('profile')

    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        member = (Member.objects
                  .filter(email=email, auth_method__in=[Member.AUTH_EMAIL, Member.AUTH_IMPORT])
                  .first()) if email else None

        if member:
            sejam_lalu = timezone.now() - timedelta(hours=1)
            if member.token_reset_sandi.filter(dibuat__gte=sejam_lalu).count() >= MAKS_PERMINTAAN_PER_JAM:
                log.catat(log.KEAMANAN, f'Permintaan atur ulang kata sandi untuk {email} ditolak: '
                                        f'lebih dari {MAKS_PERMINTAAN_PER_JAM} kali dalam 1 jam',
                          objek=member, ip=_ip_valid(_get_client_ip(request)))
            else:
                token = secrets.token_urlsafe(32)
                TokenResetSandi.objects.create(member=member, token_hash=_hash_token(token))
                tautan = request.build_absolute_uri(reverse('reset_sandi', args=[token]))
                _kirim_email(member, tautan)
                log.catat(log.ANGGOTA, 'Meminta tautan atur ulang kata sandi', objek=member,
                          ip=_ip_valid(_get_client_ip(request)))

        # Jawaban selalu sama, supaya halaman ini tidak bisa dipakai menebak email yang terdaftar
        messages.success(request, _PESAN_TERKIRIM)
        return redirect('email_login')

    return render(request, 'directory/lupa_sandi.html', {})


def _token_berlaku(token):
    batas = timezone.now() - timedelta(minutes=TokenResetSandi.BERLAKU_MENIT)
    return (TokenResetSandi.objects.select_related('member')
            .filter(token_hash=_hash_token(token), dipakai__isnull=True, dibuat__gte=batas)
            .first())


def reset_sandi(request, token):
    _pastikan_email_aktif()
    entri = _token_berlaku(token)
    if not entri:
        messages.error(request, _TAUTAN_TIDAK_BERLAKU)
        return redirect('lupa_sandi')

    # Token baru dipakai saat formulir dikirim, jadi pratinjau tautan oleh aplikasi email tidak menghabiskannya
    if request.method == 'POST':
        password = request.POST.get('password', '')
        if not _sandi_valid(request, password, request.POST.get('password2', '')):
            return render(request, 'directory/reset_sandi.html', {'email': entri.member.email})

        with transaction.atomic():
            entri = (TokenResetSandi.objects.select_for_update().select_related('member')
                     .filter(pk=entri.pk, dipakai__isnull=True).first())
            if not entri:
                messages.error(request, _TAUTAN_TIDAK_BERLAKU)
                return redirect('lupa_sandi')
            member = entri.member
            dari_impor = member.auth_method == Member.AUTH_IMPORT
            member.password_hash = make_password(password)
            member.auth_method = Member.AUTH_EMAIL
            member.save(update_fields=['password_hash', 'auth_method'])
            # Semua tautan lain milik anggota ini ikut hangus
            member.token_reset_sandi.filter(dipakai__isnull=True).update(dipakai=timezone.now())

        log.catat(log.ANGGOTA, 'Mengatur ulang kata sandi lewat email'
                               + (' dan mengklaim akun hasil impor' if dari_impor else ''),
                  member, member, ip=_ip_valid(_get_client_ip(request)))
        # Sesi yang dibuka dengan kata sandi lama otomatis keluar karena sidik sandinya berubah
        request.session.flush()
        messages.success(request, 'Kata sandi sudah diganti. Masuk dengan kata sandi baru. '
                                  'Perangkat lain yang masih masuk dengan sandi lama sudah dikeluarkan.')
        return redirect('email_login')

    return render(request, 'directory/reset_sandi.html', {'email': entri.member.email})

