from .anggota import (
    admin_anggota, admin_anggota_detail, admin_anggota_edit, admin_anggota_export, admin_anggota_hapus,
)
from .kegiatan import (
    admin_kegiatan_data,
    admin_kegiatan_detail,
    admin_kegiatan_edit,
    admin_kegiatan_export,
    admin_kegiatan_hapus,
    admin_kegiatan_import,
    admin_kegiatan_sync_meta,
    admin_kegiatan_tambah,
)
from .komunitas import admin_komunitas, admin_komunitas_detail, admin_komunitas_edit, admin_komunitas_export
from .log import admin_log
from .medsos import (
    admin_medsos,
    admin_medsos_akun,
    admin_medsos_akun_daftar,
    admin_medsos_catatan,
    admin_medsos_unggahan,
)
from .ringkasan import admin_dashboard
from .verifikasi import admin_kegiatan_list, admin_kegiatan_verify, admin_komunitas_verify
