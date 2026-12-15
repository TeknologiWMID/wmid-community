import logging
import secrets
from datetime import datetime, timezone as dt_timezone

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.contrib.auth.hashers import check_password

from directory import log_aktivitas as log
from directory.meta_events import gabung_akun_bayangan
from directory.models import Member
from directory.wikimedia import (
    build_authorize_url,
    exchange_code_for_token,
    fetch_profile,
    sync_contributions,
)
from .kode_masuk import mulai as mulai_kode_masuk
from .utils import get_session_member, ip_klien, masuk_sesi, store_sync_result


logger = logging.getLogger(__name__)

_OAUTH_PUTUS = 'Proses menghubungkan akun terputus. Mulai lagi dari tombol Hubungkan akun Wikimedia di profil.'

def _sandi_valid(request, password, password2):
    """Periksa kata sandi baru; pesan kesalahan langsung ditambahkan ke messages."""
    if not password:
        messages.error(request, 'Kata sandi belum diisi.')
        return False
    if len(password) < 8:
        messages.error(request, 'Kata sandi terlalu pendek. Pakai minimal 8 karakter.')
        return False
    if password != password2:
        messages.error(request, 'Kedua kata sandi tidak sama. Ketik ulang dengan teliti.')
        return False
    return True


# Batas percobaan masuk yang gagal: per IP dan per email, supaya tebakan dari banyak IP tetap tertahan
_GAGAL_IP    = (10, 60)        # 10 kali, terkunci 1 menit
_GAGAL_EMAIL = (10, 15 * 60)   # 10 kali, terkunci 15 menit


def _render_login(request, email=''):
    return render(request, 'directory/login.html', {'email': email, 'email_aktif': settings.EMAIL_AKTIF})


def _catat_gagal(kunci_ip, kunci_email):
    for kunci, (_, detik) in ((kunci_ip, _GAGAL_IP), (kunci_email, _GAGAL_EMAIL)):
        cache.set(kunci, cache.get(kunci, 0) + 1, detik)


def email_login(request):
    if get_session_member(request):
        return redirect('profile')

    if request.method == 'POST':
        ip = ip_klien(request)
        email = request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')
        kunci_ip = f'login_gagal:ip:{ip or "-"}'
        kunci_email = f'login_gagal:email:{email}'

        if cache.get(kunci_ip, 0) >= _GAGAL_IP[0]:
            messages.error(request, 'Terlalu banyak percobaan masuk. Tunggu 1 menit, lalu coba lagi.')
            return _render_login(request, email)
        if cache.get(kunci_email, 0) >= _GAGAL_EMAIL[0]:
            messages.error(request, 'Terlalu banyak percobaan masuk untuk email ini. Tunggu 15 menit, '
                                    'atau atur ulang kata sandi.')
            return _render_login(request, email)

        member = Member.objects.filter(email=email, auth_method=Member.AUTH_EMAIL).first() if email else None
        if not member or not check_password(password, member.password_hash):
            _catat_gagal(kunci_ip, kunci_email)
            if member:
                log.catat(log.KEAMANAN, f'Login gagal: kata sandi salah untuk {email}', objek=member, ip=ip)
            else:
                log.catat(log.KEAMANAN, f'Login gagal: email {email or "(kosong)"} tidak terdaftar', ip=ip)
            for kunci, (batas, _), sasaran in ((kunci_ip, _GAGAL_IP, 'IP ini'), (kunci_email, _GAGAL_EMAIL, email)):
                if cache.get(kunci, 0) == batas:
                    log.catat(log.KEAMANAN, f'Login untuk {sasaran} diblokir sementara setelah {batas} '
                                            'percobaan gagal', ip=ip)
            messages.error(request, 'Email atau kata sandi tidak cocok. Periksa lagi, lalu coba masuk.')
            return _render_login(request, email)

        cache.delete_many([kunci_ip, kunci_email])
        return mulai_kode_masuk(request, member)

    return _render_login(request)


def oauth_login(request):
    member = get_session_member(request)
    if not member:
        messages.info(request, 'Masuk dulu, lalu hubungkan akun Wikimedia dari halaman profil.')
        return redirect('email_login')

    state = secrets.token_urlsafe(32)
    request.session['oauth_state'] = state
    request.session['linking_member_id'] = member.pk

    response = redirect(build_authorize_url(state))
    response.set_cookie('oauth_state', state, max_age=600, httponly=True, samesite='Lax')
    return response


def oauth_callback(request):
    error = request.GET.get('error')
    if error:
        logger.warning('OAuth ditolak: %s', request.GET.get('error_description', error))
        messages.error(request, 'Wikimedia tidak memberi izin, jadi akun belum terhubung. Coba hubungkan lagi dari profil.')
        return redirect('profile')

    code = request.GET.get('code')
    state = request.GET.get('state')
    saved_state = request.session.pop('oauth_state', None) or request.COOKIES.get('oauth_state')

    if not code:
        logger.warning('OAuth callback tanpa parameter code')
        messages.error(request, _OAUTH_PUTUS)
        return redirect('profile')

    if state != saved_state:
        logger.warning('OAuth state tidak cocok')
        messages.error(request, _OAUTH_PUTUS)
        return redirect('profile')

    linking_member_id = request.session.pop('linking_member_id', None)
    if not linking_member_id:
        logger.warning('OAuth callback tanpa linking_member_id di sesi')
        messages.error(request, _OAUTH_PUTUS)
        return redirect('profile')

    try:
        token_data = exchange_code_for_token(code)
    except Exception as e:
        logger.warning('OAuth gagal menukar token: %s', e)
        messages.error(request, 'Wikimedia sedang tidak bisa dihubungi. Coba lagi beberapa menit lagi.')
        return redirect('profile')

    try:
        profile = fetch_profile(token_data['access_token'])
    except Exception as e:
        logger.warning('OAuth gagal mengambil profil: %s', e)
        messages.error(request, 'Wikimedia sedang tidak bisa dihubungi. Coba lagi beberapa menit lagi.')
        return redirect('profile')

    return _handle_account_link(request, profile, linking_member_id)


def _handle_account_link(request, profile, linking_member_id):
    try:
        member = Member.objects.get(pk=linking_member_id)
    except Member.DoesNotExist:
        logger.warning('Sesi penautan akun tidak valid')
        messages.error(request, _OAUTH_PUTUS)
        return redirect('index')

    wiki_userid = str(profile.get('sub', ''))
    wiki_username = profile.get('username', '')

    if Member.objects.filter(wikimedia_userid=wiki_userid).exclude(pk=linking_member_id).exists():
        messages.error(request, f'Akun Wikimedia {wiki_username} sudah dipakai oleh anggota lain di direktori ini. Kalau itu akunmu, hubungi pengurus.')
        return redirect('profile')

    registered_at = None
    registered_raw = profile.get('registered')
    if registered_raw:
        for fmt in ('%Y%m%d%H%M%S', '%Y-%m-%dT%H:%M:%SZ', '%Y-%m-%dT%H:%M:%S%z'):
            try:
                registered_at = datetime.strptime(str(registered_raw), fmt)
                # Waktu dari MediaWiki selalu UTC
                if registered_at.tzinfo is None:
                    registered_at = registered_at.replace(tzinfo=dt_timezone.utc)
                break
            except (ValueError, TypeError):
                continue

    # Riwayat dari pendaftaran Event Meta (akun bayangan) pindah ke akun ini sebelum username dipakai
    dari_meta = gabung_akun_bayangan(member, wiki_username)

    member.wikimedia_username = wiki_username
    member.wikimedia_userid = wiki_userid
    member.wiki_verified = True
    member.edit_count = profile.get('editcount', 0)
    member.groups = profile.get('groups', [])
    member.registered_at = registered_at
    if not member.email:
        member.email = profile.get('email', '')
    member.save()

    try:
        store_sync_result(request, sync_contributions(member))
    except Exception as e:
        logger.warning('Sinkronisasi setelah OAuth gagal: %s', e)
        messages.warning(request, 'Akun Wikimedia sudah terhubung, tapi suntinganmu belum bisa ditarik. Coba Sinkronkan suntingan dari profil.')

    log.catat(log.ANGGOTA, f'Menghubungkan akun Wikimedia {wiki_username}'
                           + (f', {dari_meta} kegiatan Event Meta digabungkan' if dari_meta else ''), member, member)
    if dari_meta:
        messages.info(request, f'{dari_meta} kegiatan dari pendaftaran Event Meta ditambahkan ke riwayatmu.')

    messages.success(request, f'Akun Wikimedia {wiki_username} sudah terhubung.')
    masuk_sesi(request, member)
    return redirect('profile')


def logout(request):
    request.session.flush()
    messages.success(request, 'Kamu sudah keluar dari akun.')
    return redirect('index')
