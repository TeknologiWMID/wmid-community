"""Email keluar berisi tautan bertoken (atur ulang sandi, verifikasi pendaftaran)."""
import hashlib
import logging
import secrets
import threading

from django.core.mail import send_mail
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)

MAKS_PERMINTAAN_PER_JAM = 3


def buat_token():
    """Token untuk tautan dan hash-nya; yang disimpan di database hanya hash."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _jalankan_latar(fungsi):
    """Kirim di belakang supaya waktu jawaban halaman tidak bergantung pada SMTP
    (dan tidak membocorkan apakah sebuah email terdaftar)."""
    threading.Thread(target=fungsi, daemon=True).start()


def kirim(subjek, template, konteks, tujuan):
    isi = render_to_string(template, konteks)

    def _kirim():
        try:
            send_mail(subjek, isi, None, [tujuan])
        except Exception:
            logger.exception('Gagal mengirim email "%s"', subjek)

    _jalankan_latar(_kirim)
