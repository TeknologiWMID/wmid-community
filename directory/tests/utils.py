from datetime import datetime
from unittest import mock

from django.utils import timezone

from directory.models import Kegiatan, Member


def waktu(*args):
    """Waktu lokal (Asia/Jakarta) yang sudah aware."""
    return timezone.make_aware(datetime(*args))


def buat_admin():
    return Member.objects.create(role=Member.ROLE_ADMIN, display_name='Admin', email='admin@contoh.org')


def buat_anggota(nama='Anggota', **kwargs):
    return Member.objects.create(display_name=nama, **kwargs)


def buat_bayangan(username):
    """Akun bayangan seperti yang dibuat sinkron Event Meta."""
    return Member.objects.create(wikimedia_username=username, display_name=username,
                                 auth_method=Member.AUTH_IMPORT)


def buat_kegiatan(judul='Kegiatan uji', mulai=None, selesai=None, **kwargs):
    mulai = mulai or waktu(2026, 3, 1, 9)
    return Kegiatan.objects.create(judul=judul, tanggal_mulai=mulai, tanggal_selesai=selesai or mulai, **kwargs)


def masuk(client, member):
    session = client.session
    session['member_id'] = member.pk
    session.save()


def respons_json(data):
    resp = mock.Mock()
    resp.json.return_value = data
    resp.raise_for_status.return_value = None
    return resp
