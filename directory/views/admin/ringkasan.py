from datetime import date, datetime, time

from django.db.models import Count, Q
from django.db.models.functions import TruncMonth
from django.utils import timezone

from directory.models import Kegiatan, KegiatanAnggota, Komunitas, KomunitasAnggotaPending, Member
from ._umum import khusus_admin, peserta_terverifikasi, render_admin

_BULAN = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des']


def _dua_belas_bulan_terakhir():
    hari_ini = timezone.localdate()
    bulan = []
    for i in range(11, -1, -1):
        m, y = hari_ini.month - i, hari_ini.year
        if m <= 0:
            m, y = m + 12, y - 1
        bulan.append(date(y, m, 1))
    return bulan


def _per_bulan(qs, field, sejak):
    rows = (qs.filter(**{f'{field}__gte': sejak})
            .annotate(bulan=TruncMonth(field)).values('bulan').annotate(n=Count('id')).order_by())
    return {row['bulan'].strftime('%Y-%m'): row['n'] for row in rows}


@khusus_admin
def admin_dashboard(request, viewer):
    sekarang = timezone.now()
    awal_tahun = timezone.make_aware(datetime(timezone.localdate().year, 1, 1))

    # Akun hasil impor atau Event Meta belum tentu orangnya sudah mendaftar: dihitung terpisah
    sukarelawan = Member.objects.exclude(auth_method=Member.AUTH_IMPORT)
    kegiatan_resmi = Kegiatan.objects.exclude(sumber=Kegiatan.SUMBER_ANGGOTA)
    kegiatan_tahun_ini = kegiatan_resmi.filter(tanggal_mulai__gte=awal_tahun)
    terverifikasi = KegiatanAnggota.objects.filter(status=KegiatanAnggota.STATUS_TERVERIFIKASI)

    menunggu_kegiatan = KegiatanAnggota.objects.filter(status=KegiatanAnggota.STATUS_MENUNGGU).count()
    menunggu_komunitas = KomunitasAnggotaPending.objects.count()

    avail = dict(sukarelawan.values_list('availability').annotate(n=Count('id')).order_by())
    avail_aktif = avail.get(Member.AVAIL_AKTIF, 0)
    avail_sibuk = avail.get(Member.AVAIL_SIBUK, 0)
    avail_tidak = avail.get(Member.AVAIL_TIDAK_AKTIF, 0)

    label_jenis = dict(Kegiatan.JENIS_CHOICES)
    per_jenis = [
        {'label': label_jenis.get(row['jenis_kegiatan']) or 'Belum ditentukan', 'n': row['n']}
        for row in kegiatan_tahun_ini.values('jenis_kegiatan').annotate(n=Count('id')).order_by('-n')
    ]

    bulan = _dua_belas_bulan_terakhir()
    sejak = timezone.make_aware(datetime.combine(bulan[0], time.min))
    member_map   = _per_bulan(sukarelawan, 'created_at', sejak)
    kegiatan_map = _per_bulan(kegiatan_resmi, 'tanggal_mulai', sejak)

    return render_admin(request, viewer, 'admin_dashboard.html', 'dashboard', {
        'pending_count':       menunggu_kegiatan + menunggu_komunitas,
        'menunggu_kegiatan':   menunggu_kegiatan,
        'menunggu_komunitas':  menunggu_komunitas,

        'total_sukarelawan':   sukarelawan.count(),
        'total_impor':         Member.objects.filter(auth_method=Member.AUTH_IMPORT).count(),
        'komunitas_aktif':     Komunitas.objects.filter(is_active=True).count(),
        'kegiatan_tahun_ini':  kegiatan_tahun_ini.count(),
        'total_kegiatan':      kegiatan_resmi.count(),
        'total_terverifikasi': terverifikasi.count(),
        'terverifikasi_tahun_ini': terverifikasi.filter(kegiatan__tanggal_mulai__gte=awal_tahun).count(),
        'tahun':               timezone.localdate().year,

        'avail_aktif':         avail_aktif,
        'avail_sibuk':         avail_sibuk,
        'avail_tidak':         avail_tidak,
        'per_jenis':           per_jenis,
        'jenis_maks':          per_jenis[0]['n'] if per_jenis else 0,

        'baru_selesai': (kegiatan_resmi.filter(tanggal_selesai__lt=sekarang)
                         .annotate(peserta_count=peserta_terverifikasi()).order_by('-tanggal_selesai')[:5]),
        'komunitas_teraktif': (Komunitas.objects
                               .annotate(kg_tahun=Count('kegiatan', filter=Q(kegiatan__tanggal_mulai__gte=awal_tahun),
                                                        distinct=True),
                                         anggota_count=Count('anggota', distinct=True))
                               .filter(kg_tahun__gt=0).order_by('-kg_tahun', '-anggota_count')[:5]),

        'chart_labels':   [f"{_BULAN[b.month - 1]} '{str(b.year)[2:]}" for b in bulan],
        'chart_members':  [member_map.get(b.strftime('%Y-%m'), 0) for b in bulan],
        'chart_kegiatan': [kegiatan_map.get(b.strftime('%Y-%m'), 0) for b in bulan],
    })
