from datetime import date, datetime, time

from django.db.models import Count
from django.db.models.functions import TruncMonth
from django.utils import timezone

from directory.models import Kegiatan, Komunitas, Member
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
    kegiatan_resmi = Kegiatan.objects.exclude(sumber=Kegiatan.SUMBER_ANGGOTA)
    avail = dict(Member.objects.values_list('availability').annotate(n=Count('id')).order_by())
    avail_aktif = avail.get(Member.AVAIL_AKTIF, 0)
    avail_sibuk = avail.get(Member.AVAIL_SIBUK, 0)
    avail_tidak = avail.get(Member.AVAIL_TIDAK_AKTIF, 0)

    bulan = _dua_belas_bulan_terakhir()
    sejak = timezone.make_aware(datetime.combine(bulan[0], time.min))
    member_map   = _per_bulan(Member.objects, 'created_at', sejak)
    kegiatan_map = _per_bulan(kegiatan_resmi, 'tanggal_mulai', sejak)

    return render_admin(request, viewer, 'admin_dashboard.html', 'dashboard', {
        'total_anggota':   Member.objects.count(),
        'total_komunitas': Komunitas.objects.count(),
        'total_kegiatan':  kegiatan_resmi.count(),
        'avail_aktif':     avail_aktif,
        'avail_sibuk':     avail_sibuk,
        'avail_tidak':     avail_tidak,
        'recent_kegiatan': kegiatan_resmi.annotate(peserta_count=peserta_terverifikasi()).order_by('-tanggal_mulai')[:5],
        'komunitas_top':   Komunitas.objects.annotate(anggota_count=Count('anggota', distinct=True))
                                            .order_by('-anggota_count')[:5],
        'chart_labels':    [f"{_BULAN[b.month - 1]} '{str(b.year)[2:]}" for b in bulan],
        'chart_members':   [member_map.get(b.strftime('%Y-%m'), 0) for b in bulan],
        'chart_kegiatan':  [kegiatan_map.get(b.strftime('%Y-%m'), 0) for b in bulan],
        'chart_avail':     [avail_aktif, avail_sibuk, avail_tidak],
    })
