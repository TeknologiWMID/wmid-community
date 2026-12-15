"""Kata sandi: ganti dari profil, atau atur ulang lewat tautan email (berlaku 1 jam, sekali pakai)."""
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from directory import log_aktivitas as log
from directory import surel
from directory.models import Member, TokenResetSandi
from .kode_masuk import ingat_perangkat, perangkat_diingat
from .auth import _sandi_valid
from .utils import get_session_member, ip_klien, masuk_sesi

_PESAN_TERKIRIM = ('Kalau email itu terdaftar, tautan untuk mengatur ulang kata sandi sudah dikirim ke sana. '
                   'Periksa kotak masuk dan folder spam. Tautannya berlaku 1 jam.')
_TAUTAN_TIDAK_BERLAKU = 'Tautan ini sudah tidak berlaku. Minta tautan baru di bawah.'


def _kirim_email(member, tautan):
    surel.kirim('Atur ulang kata sandi Sukarelawan Wikimedia Indonesia', 'directory/email/reset_sandi.txt',
                {'nama': member.display_name or member.email, 'tautan': tautan,
                 'menit': TokenResetSandi.BERLAKU_MENIT},
                member.email)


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
            if member.token_reset_sandi.filter(dibuat__gte=sejam_lalu).count() >= surel.MAKS_PERMINTAAN_PER_JAM:
                log.catat(log.KEAMANAN, f'Permintaan atur ulang kata sandi untuk {email} ditolak: '
                                        f'lebih dari {surel.MAKS_PERMINTAAN_PER_JAM} kali dalam 1 jam',
                          objek=member, ip=ip_klien(request))
            else:
                token, token_hash = surel.buat_token()
                TokenResetSandi.objects.create(member=member, token_hash=token_hash)
                tautan = request.build_absolute_uri(reverse('reset_sandi', args=[token]))
                _kirim_email(member, tautan)
                log.catat(log.ANGGOTA, 'Meminta tautan atur ulang kata sandi', objek=member,
                          ip=ip_klien(request))

        # Jawaban selalu sama, supaya halaman ini tidak bisa dipakai menebak email yang terdaftar
        messages.success(request, _PESAN_TERKIRIM)
        return redirect('email_login')

    return render(request, 'directory/lupa_sandi.html', {})


def _token_berlaku(token):
    batas = timezone.now() - timedelta(minutes=TokenResetSandi.BERLAKU_MENIT)
    return (TokenResetSandi.objects.select_related('member')
            .filter(token_hash=surel.hash_token(token), dipakai__isnull=True, dibuat__gte=batas)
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
                  member, member, ip=ip_klien(request))
        # Sesi yang dibuka dengan kata sandi lama otomatis keluar karena sidik sandinya berubah
        request.session.flush()
        messages.success(request, 'Kata sandi sudah diganti. Masuk dengan kata sandi baru. '
                                  'Perangkat lain yang masih masuk dengan sandi lama sudah dikeluarkan.')
        return redirect('email_login')

    return render(request, 'directory/reset_sandi.html', {'email': entri.member.email})



_SALAH_SANDI_LAMA = (5, 15 * 60)  # 5 kali salah, terkunci 15 menit


def ganti_sandi(request):
    member = get_session_member(request)
    if not member:
        messages.info(request, 'Masuk dulu untuk membuka halaman itu.')
        return redirect('email_login')

    if request.method == 'POST':
        kunci = f'ganti_sandi_salah:{member.pk}'
        if cache.get(kunci, 0) >= _SALAH_SANDI_LAMA[0]:
            messages.error(request, 'Kata sandi lama salah terlalu banyak kali. Tunggu 15 menit, lalu coba lagi.')
            return render(request, 'directory/ganti_sandi.html', {'member': member})
        if not check_password(request.POST.get('sandi_lama', ''), member.password_hash):
            cache.set(kunci, cache.get(kunci, 0) + 1, _SALAH_SANDI_LAMA[1])
            log.catat(log.KEAMANAN, 'Ganti kata sandi gagal: kata sandi lama salah', member, member,
                      ip=ip_klien(request))
            messages.error(request, 'Kata sandi lama tidak cocok.')
            return render(request, 'directory/ganti_sandi.html', {'member': member})
        password = request.POST.get('password', '')
        if not _sandi_valid(request, password, request.POST.get('password2', '')):
            return render(request, 'directory/ganti_sandi.html', {'member': member})

        diingat = perangkat_diingat(request, member)
        cache.delete(kunci)
        member.password_hash = make_password(password)
        member.save(update_fields=['password_hash'])
        member.token_reset_sandi.filter(dipakai__isnull=True).update(dipakai=timezone.now())
        # Sesi ini tetap masuk dengan sidik sandi yang baru; sesi lain otomatis keluar
        masuk_sesi(request, member)
        log.catat(log.ANGGOTA, 'Mengganti kata sandi', member, member, ip=ip_klien(request))
        messages.success(request, 'Kata sandi sudah diganti. Perangkat lain yang masih masuk sudah dikeluarkan.')
        response = redirect('profile_edit')
        if diingat:
            ingat_perangkat(response, member)
        return response

    return render(request, 'directory/ganti_sandi.html', {'member': member})
