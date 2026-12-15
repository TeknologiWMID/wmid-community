from django.urls import reverse
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme

from directory.models import Member


def _sidik_sandi(member):
    """Berubah setiap kata sandi diganti, sehingga sesi yang dibuka dengan sandi lama tidak berlaku lagi."""
    return salted_hmac('directory.sesi', member.password_hash).hexdigest()


def masuk_sesi(request, member):
    request.session.cycle_key()
    request.session['member_id'] = member.pk
    request.session['sidik_sandi'] = _sidik_sandi(member)


def get_session_member(request):
    member_id = request.session.get('member_id')
    if not member_id:
        return None
    try:
        member = Member.objects.get(pk=member_id)
    except Member.DoesNotExist:
        request.session.pop('member_id', None)
        return None
    sidik = request.session.get('sidik_sandi')
    if sidik is None:
        # Sesi yang dibuka sebelum sidik dicatat: catat sekarang supaya tidak semua orang keluar saat rilis
        request.session['sidik_sandi'] = _sidik_sandi(member)
    elif not constant_time_compare(sidik, _sidik_sandi(member)):
        request.session.flush()
        return None
    return member


def tujuan_kembali(request, default):
    """Alamat dari field `next` bila mengarah ke situs ini sendiri, selain itu halaman default (nama URL)."""
    tujuan = request.POST.get('next', '')
    if tujuan and url_has_allowed_host_and_scheme(tujuan, allowed_hosts={request.get_host()},
                                                  require_https=request.is_secure()):
        return tujuan
    return reverse(default)


def store_sync_result(request, result: dict):
    request.session['last_sync_result'] = {
        'saved':        result['saved'],
        'wikis_synced': result['wikis_synced'],
        'wikis_found':  result['wikis_found'],
        'errors':       result['errors'],
        'fallback':     result.get('fallback', False),
    }
