from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from directory.log_aktivitas import SIMPAN_HARI
from directory.models import LogAktivitas
from ._umum import khusus_admin, paginate, render_admin, saringan_aktif

PERIODE = {'hari-ini': 'Hari ini', '7-hari': '7 hari terakhir', '30-hari': '30 hari terakhir'}


@khusus_admin
def admin_log(request, viewer):
    q        = request.GET.get('q', '').strip()
    kategori = request.GET.get('kategori', '')
    periode  = request.GET.get('periode', '')

    qs = LogAktivitas.objects.all()
    if q:
        qs = qs.filter(Q(pesan__icontains=q) | Q(pelaku_label__icontains=q) | Q(ip__icontains=q))
    if kategori in dict(LogAktivitas.KATEGORI_CHOICES):
        qs = qs.filter(kategori=kategori)
    if periode == 'hari-ini':
        qs = qs.filter(waktu__date=timezone.localdate())
    elif periode in PERIODE:
        qs = qs.filter(waktu__gte=timezone.now() - timedelta(days=int(periode.split('-')[0])))

    return render_admin(request, viewer, 'admin_log.html', 'log', {
        **paginate(qs, request),
        **saringan_aktif(request, {
            'q':        f'“{q}”',
            'kategori': dict(LogAktivitas.KATEGORI_CHOICES).get(kategori, ''),
            'periode':  PERIODE.get(periode, ''),
        }),
        'q': q, 'kategori': kategori, 'periode': periode,
        'kategori_choices': LogAktivitas.KATEGORI_CHOICES,
        'periode_choices': PERIODE.items(),
        'simpan_bulan': SIMPAN_HARI // 30,
    })
