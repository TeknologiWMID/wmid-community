from datetime import timedelta

from django.db import IntegrityError, models
from django.utils import timezone


class Member(models.Model):
    ROLE_USER = 'user'
    ROLE_ADMIN = 'admin'
    ROLE_CHOICES = [
        (ROLE_USER, 'Anggota'),
        (ROLE_ADMIN, 'Admin'),
    ]

    AUTH_EMAIL  = 'email'
    AUTH_IMPORT = 'import'
    AUTH_CHOICES = [
        (AUTH_EMAIL,  'Email & Kata Sandi'),
        (AUTH_IMPORT, 'Import (akun belum terdaftar)'),
    ]

    AVAIL_AKTIF       = 'aktif'
    AVAIL_SIBUK       = 'sibuk'
    AVAIL_TIDAK_AKTIF = 'tidak_aktif'
    AVAIL_CHOICES = [
        (AVAIL_AKTIF,       'Aktif'),
        (AVAIL_SIBUK,       'Sibuk'),
        (AVAIL_TIDAK_AKTIF, 'Tidak aktif'),
    ]

    # — Autentikasi —
    auth_method = models.CharField(max_length=20, choices=AUTH_CHOICES, default=AUTH_EMAIL)
    password_hash = models.CharField(max_length=128, blank=True, default='')
    wiki_verified = models.BooleanField(default=False)

    # — Data dari Wikimedia OAuth (otomatis) —
    wikimedia_username = models.CharField(max_length=255, unique=True, null=True, blank=True)
    wikimedia_userid = models.CharField(max_length=50, unique=True, null=True, blank=True)
    email = models.EmailField(blank=True, default='')
    registered_at = models.DateTimeField(null=True, blank=True)
    edit_count = models.PositiveIntegerField(default=0)
    groups = models.JSONField(default=list)
    total_edits_fetched = models.PositiveIntegerField(default=0)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # — Peran dalam sistem —
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_USER)

    # — Data profil yang diisi anggota sendiri —
    display_name = models.CharField(max_length=200, blank=True, default='')
    bio = models.TextField(max_length=500, blank=True, default='')
    location = models.CharField(max_length=100, blank=True, default='')
    joined_wmid_at = models.DateField(null=True, blank=True)
    skills        = models.TextField(max_length=300, blank=True, default='')
    availability  = models.CharField(max_length=20, choices=AVAIL_CHOICES, default=AVAIL_AKTIF)
    phone         = models.CharField(max_length=20, blank=True, default='')

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['email'],
                condition=models.Q(email__gt=''),
                name='unique_nonempty_email',
            )
        ]

    def __str__(self):
        return self.wikimedia_username or self.display_name or self.email or f'Member #{self.pk}'

    @property
    def display_label(self):
        """Nama yang ditampilkan di UI."""
        return (self.display_name
                or self.wikimedia_username
                or (self.email.split('@')[0] if self.email else None)
                or f'Anggota #{self.pk}')

    @property
    def is_admin(self):
        return self.role == self.ROLE_ADMIN

    @property
    def belum_terhubung(self):
        """Akun bayangan pendaftar Event Meta: orangnya belum mendaftar / menghubungkan akun Wikimedia di sini."""
        return self.auth_method == self.AUTH_IMPORT and bool(self.wikimedia_username) and not self.wikimedia_userid


class Komunitas(models.Model):
    JENIS_CHOICES = [
        ('daerah',   'Komunitas Daerah'),
        ('bahasa',   'Komunitas Bahasa'),
        ('proyek',   'Komunitas Proyek'),
        ('klubWiki', 'Klub Wiki'),
        ('lainnya',  'Lainnya'),
    ]

    slug              = models.SlugField(max_length=200, unique=True)
    kode              = models.CharField(max_length=10, unique=True, blank=True, default='')
    nama_komunitas    = models.CharField(max_length=200)
    jenis_komunitas   = models.CharField(max_length=50, choices=JENIS_CHOICES, blank=True)
    narahubung        = models.ForeignKey('Member', on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='komunitas_narahubung')
    logo              = models.URLField(max_length=500, blank=True, default='')
    deskripsi         = models.TextField(blank=True, default='')
    pranala_informasi = models.URLField(max_length=500, blank=True, default='')
    latitude          = models.FloatField(null=True, blank=True)
    longitude         = models.FloatField(null=True, blank=True)
    is_active         = models.BooleanField(default=True)
    synced_at         = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['nama_komunitas']
        verbose_name_plural = 'komunitas'

    def __str__(self):
        return self.nama_komunitas

    def save(self, *args, **kwargs):
        if not self.kode:
            self.kode = self._generate_kode()
        for _ in range(5):
            try:
                super().save(*args, **kwargs)
                return
            except IntegrityError:
                self.kode = self._generate_kode()
        super().save(*args, **kwargs)

    @staticmethod
    def _generate_kode():
        n = Komunitas.objects.count() + 1
        kode = f'K{n:03d}'
        while Komunitas.objects.filter(kode=kode).exists():
            n += 1
            kode = f'K{n:03d}'
        return kode

    @property
    def jenis_label(self):
        return dict(self.JENIS_CHOICES).get(self.jenis_komunitas, self.jenis_komunitas)


class KomunitasAnggota(models.Model):
    member    = models.ForeignKey('Member', on_delete=models.CASCADE, related_name='keanggotaan')
    komunitas = models.ForeignKey('Komunitas', on_delete=models.CASCADE, related_name='anggota')
    joined_at = models.DateTimeField(auto_now_add=True)
    added_by  = models.ForeignKey('Member', on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='anggota_ditambahkan')

    class Meta:
        unique_together = ('member', 'komunitas')
        ordering = ['komunitas__nama_komunitas']

    def __str__(self):
        return f'{self.member} — {self.komunitas}'


class KomunitasAnggotaPending(models.Model):
    TIPE_GABUNG = 'gabung'
    TIPE_KELUAR = 'keluar'
    TIPE_CHOICES = [
        (TIPE_GABUNG, 'Permintaan gabung'),
        (TIPE_KELUAR, 'Permintaan keluar'),
    ]

    member    = models.ForeignKey('Member', on_delete=models.CASCADE, related_name='komunitas_pending')
    komunitas = models.ForeignKey('Komunitas', on_delete=models.CASCADE, related_name='anggota_pending')
    tipe      = models.CharField(max_length=10, choices=TIPE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('member', 'komunitas')
        ordering = ['created_at']

    def __str__(self):
        return f'{self.member} — {self.tipe} {self.komunitas}'


class Kegiatan(models.Model):
    SUMBER_OTOMATIS = 'otomatis'
    SUMBER_ADMIN    = 'manual-admin'
    SUMBER_ANGGOTA  = 'manual-anggota'
    SUMBER_CHOICES  = [
        (SUMBER_OTOMATIS, 'Otomatis (API)'),
        (SUMBER_ADMIN,    'Manual — Admin'),
        (SUMBER_ANGGOTA,  'Manual — Anggota'),
    ]

    JENIS_WIKILATIH   = 'WikiLatih'
    JENIS_KOPDAR      = 'Kopdar'
    JENIS_MAKRAB      = 'Makrab'
    JENIS_MITRA       = 'Mitra'
    JENIS_RAPAT       = 'Rapat'
    JENIS_DANA_WIKI   = 'Dana Wiki'
    JENIS_HIBAH_BUKU  = 'Hibah Buku'
    JENIS_RAPID_FUND  = 'Rapid Fund'
    JENIS_LAINNYA     = 'Lainnya'
    JENIS_CHOICES = [
        (JENIS_WIKILATIH,  'WikiLatih'),
        (JENIS_KOPDAR,     'Kopdar'),
        (JENIS_MAKRAB,     'Makrab'),
        (JENIS_MITRA,      'Mitra'),
        (JENIS_RAPAT,      'Rapat'),
        (JENIS_DANA_WIKI,  'Dana Wiki'),
        (JENIS_HIBAH_BUKU, 'Hibah Buku'),
        (JENIS_RAPID_FUND, 'Rapid Fund'),
        (JENIS_LAINNYA,    'Lainnya'),
    ]
    JENIS_VALUES = [c[0] for c in JENIS_CHOICES]

    kode              = models.CharField(max_length=20, unique=True, editable=False)
    judul             = models.CharField(max_length=255)
    deskripsi         = models.TextField(blank=True, default='')
    tanggal_mulai     = models.DateTimeField()
    tanggal_selesai   = models.DateTimeField()
    lokasi            = models.CharField(max_length=255, blank=True, default='')
    komunitas         = models.ManyToManyField('Komunitas', blank=True, related_name='kegiatan')
    sumber            = models.CharField(max_length=20, choices=SUMBER_CHOICES, default=SUMBER_ADMIN)
    jenis_kegiatan    = models.CharField(max_length=20, choices=JENIS_CHOICES, blank=True, default='')
    external_slug     = models.CharField(max_length=255, null=True, blank=True, unique=True)
    # ID Event Registration di Meta-Wiki (dari dashboard), sumber daftar peserta
    meta_event_id     = models.PositiveIntegerField(null=True, blank=True, unique=True)
    meta_disinkron_at = models.DateTimeField(null=True, blank=True)
    # Pendaftar yang memilih privat di Meta: tidak bisa diambil, perlu ditambahkan manual
    meta_peserta_privat = models.PositiveIntegerField(null=True, blank=True)
    # Field yang sudah disesuaikan admin di sini: sinkron dari dashboard tidak menimpanya
    field_dikunci     = models.JSONField(default=list, blank=True)
    dibuat_oleh       = models.ForeignKey('Member', on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='kegiatan_dibuat')
    created_at        = models.DateTimeField(auto_now_add=True)
    updated_at        = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-tanggal_mulai']
        verbose_name_plural = 'kegiatan'

    def __str__(self):
        return f'[{self.kode}] {self.judul}'

    def save(self, *args, **kwargs):
        if not self.kode:
            self.kode = self._generate_kode()
        for _ in range(5):
            try:
                super().save(*args, **kwargs)
                return
            except IntegrityError:
                self.kode = self._generate_kode()
        super().save(*args, **kwargs)

    @staticmethod
    def _generate_kode():
        from datetime import date
        year = date.today().year
        prefix = f'KGT-{year}-'
        last = Kegiatan.objects.filter(kode__startswith=prefix).order_by('-kode').first()
        if last:
            last_num = int(last.kode.split('-')[-1])
            return f'{prefix}{str(last_num + 1).zfill(4)}'
        return f'{prefix}0001'

    def kunci_field(self, *fields):
        """Tandai field yang disesuaikan admin agar tidak ditimpa sinkron dari dashboard."""
        baru = [f for f in fields if f not in self.field_dikunci]
        if baru:
            self.field_dikunci = self.field_dikunci + baru
            self.save(update_fields=['field_dikunci'])

    @property
    def meta_event_url(self):
        if not self.meta_event_id:
            return ''
        return f'https://meta.wikimedia.org/wiki/Special:EventDetails/{self.meta_event_id}'

    @property
    def sudah_selesai(self):
        return self.tanggal_selesai < timezone.now()

    @property
    def sedang_berlangsung(self):
        now = timezone.now()
        return self.tanggal_mulai <= now <= self.tanggal_selesai


class SkippedExternalSlug(models.Model):
    """Slug kegiatan API yang sudah dihapus manual — tidak akan ditarik ulang saat sync."""
    slug       = models.CharField(max_length=255, unique=True)
    skipped_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.slug


class KegiatanLink(models.Model):
    kegiatan   = models.ForeignKey('Kegiatan', on_delete=models.CASCADE, related_name='links')
    judul_link = models.CharField(max_length=255)
    url        = models.URLField(max_length=500, blank=True, default='')
    urutan     = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['urutan']

    def __str__(self):
        return f'{self.kegiatan.kode} — {self.judul_link}'


class KegiatanAnggota(models.Model):
    ROLE_CHOICES = [
        ('peserta',           'Peserta'),
        ('pelatih',           'Pelatih'),
        ('panitia',           'Panitia'),
        ('juri',              'Juri'),
        ('penanggung_jawab',  'Penanggung Jawab'),
        ('narasumber',        'Narasumber'),
        ('lainnya',           'Lainnya'),
    ]
    STATUS_MENUNGGU      = 'menunggu'
    STATUS_TERVERIFIKASI = 'terverifikasi'
    STATUS_DITOLAK       = 'ditolak'
    STATUS_CHOICES = [
        (STATUS_MENUNGGU,      'Menunggu verifikasi'),
        (STATUS_TERVERIFIKASI, 'Terverifikasi'),
        (STATUS_DITOLAK,       'Ditolak'),
    ]

    kegiatan    = models.ForeignKey('Kegiatan', on_delete=models.CASCADE, related_name='peserta')
    member      = models.ForeignKey('Member', on_delete=models.CASCADE, related_name='riwayat_kegiatan')
    role        = models.CharField(max_length=20, choices=ROLE_CHOICES, default='peserta')
    catatan     = models.CharField(max_length=200, blank=True, default='')
    status      = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_MENUNGGU)
    added_by    = models.ForeignKey('Member', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='kegiatan_anggota_ditambahkan')
    verified_by = models.ForeignKey('Member', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='kegiatan_anggota_diverifikasi')
    verified_at = models.DateTimeField(null=True, blank=True)
    # Masuk lewat pendaftaran Event Meta; dihapus lagi bila batal mendaftar di Meta
    dari_meta   = models.BooleanField(default=False)
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('kegiatan', 'member')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.member} — {self.kegiatan.kode} ({self.get_role_display()})'


class Contribution(models.Model):
    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name='contributions')
    project = models.CharField(max_length=100)
    title = models.CharField(max_length=500)
    timestamp = models.DateTimeField()
    comment = models.TextField(blank=True, default='')
    sizediff = models.IntegerField(default=0)  # perubahan byte: positif = tambah, negatif = hapus

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        return f'{self.member.wikimedia_username} — {self.title}'


class AkunMedsos(models.Model):
    """Akun media sosial milik sebuah komunitas, dipantau tim komunitas WMID."""
    PLATFORM_CHOICES = [
        ('instagram', 'Instagram'),
        ('facebook',  'Facebook'),
        ('x',         'X (Twitter)'),
        ('tiktok',    'TikTok'),
        ('youtube',   'YouTube'),
        ('threads',   'Threads'),
        ('linkedin',  'LinkedIn'),
        ('lainnya',   'Lainnya'),
    ]

    komunitas  = models.ForeignKey('Komunitas', on_delete=models.CASCADE, related_name='akun_medsos')
    platform   = models.CharField(max_length=20, choices=PLATFORM_CHOICES)
    nama_akun  = models.CharField(max_length=100)
    tautan     = models.URLField(max_length=500, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['komunitas__nama_komunitas', 'platform']
        constraints = [
            models.UniqueConstraint(fields=['komunitas', 'platform', 'nama_akun'], name='akun_medsos_unik'),
        ]

    def __str__(self):
        return f'{self.komunitas} · {self.get_platform_display()} {self.nama_akun}'


class RekapMedsos(models.Model):
    """Catatan bulanan satu komunitas: followers dan masukan internal untuk sesama staf."""
    komunitas          = models.ForeignKey('Komunitas', on_delete=models.CASCADE, related_name='rekap_medsos')
    bulan              = models.DateField()  # selalu tanggal 1
    followers          = models.PositiveIntegerField(null=True, blank=True)
    catatan_komunitas  = models.TextField(blank=True, default='')
    catatan_komunikasi = models.TextField(blank=True, default='')
    diubah_oleh        = models.ForeignKey('Member', on_delete=models.SET_NULL, null=True, blank=True,
                                           related_name='rekap_medsos_diubah')
    updated_at         = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-bulan']
        constraints = [models.UniqueConstraint(fields=['komunitas', 'bulan'], name='rekap_medsos_unik')]

    def __str__(self):
        return f'{self.komunitas} · {self.bulan:%Y-%m}'


class UnggahanMedsos(models.Model):
    """Satu unggahan komunitas. Masuk ke rekap bulan sesuai tanggalnya; bisa terbit di beberapa platform."""
    komunitas       = models.ForeignKey('Komunitas', on_delete=models.CASCADE, related_name='unggahan_medsos')
    tanggal         = models.DateField()
    judul           = models.CharField(max_length=255)
    # Tautan postingan per platform, misalnya {"instagram": "https://...", "facebook": "https://..."}
    tautan          = models.JSONField(default=dict, blank=True)
    jenis_konten    = models.CharField(max_length=100, blank=True, default='')
    likes           = models.PositiveIntegerField(default=0)
    komentar        = models.PositiveIntegerField(default=0)
    # Tanggapan admin akun ke audiens, misalnya "6 likes admin, 1 balasan komentar"
    interaksi_admin = models.CharField(max_length=255, blank=True, default='')
    dibuat_oleh     = models.ForeignKey('Member', on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='unggahan_medsos_dibuat')
    created_at      = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['tanggal', 'pk']

    def __str__(self):
        return f'{self.komunitas} · {self.tanggal} {self.judul}'

    @property
    def daftar_tautan(self):
        """[(label platform, url)] menurut urutan platform."""
        label = dict(AkunMedsos.PLATFORM_CHOICES)
        return [(label[p], self.tautan[p]) for p in label if self.tautan.get(p)]


class LogAktivitas(models.Model):
    """Jejak aksi penting di situs. Hanya ditambah, tidak pernah diubah; dihapus setelah 6 bulan."""
    KATEGORI_PENGURUS   = 'pengurus'
    KATEGORI_VERIFIKASI = 'verifikasi'
    KATEGORI_SINKRON    = 'sinkron'
    KATEGORI_ANGGOTA    = 'anggota'
    KATEGORI_KEAMANAN   = 'keamanan'
    KATEGORI_CHOICES = [
        (KATEGORI_PENGURUS,   'Aksi pengurus'),
        (KATEGORI_VERIFIKASI, 'Verifikasi'),
        (KATEGORI_SINKRON,    'Sinkron data'),
        (KATEGORI_ANGGOTA,    'Aksi anggota'),
        (KATEGORI_KEAMANAN,   'Keamanan'),
    ]

    waktu        = models.DateTimeField(auto_now_add=True, db_index=True)
    kategori     = models.CharField(max_length=20, choices=KATEGORI_CHOICES)
    # Kosong berarti sistem (sinkron terjadwal) atau pengunjung yang belum masuk
    pelaku       = models.ForeignKey('Member', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='log_aktivitas')
    # Nama pelaku saat kejadian, tetap terbaca walau akunnya berganti nama atau dihapus
    pelaku_label = models.CharField(max_length=200, blank=True, default='')
    pesan        = models.CharField(max_length=500)
    tautan       = models.CharField(max_length=300, blank=True, default='')
    ip           = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ['-waktu', '-pk']

    def __str__(self):
        return f'{self.waktu:%Y-%m-%d %H:%M} {self.pelaku_label or "Sistem"}: {self.pesan}'


class TokenResetSandi(models.Model):
    """Tautan atur ulang kata sandi yang dikirim lewat email. Yang disimpan hanya hash token-nya;
    berlaku 1 jam dan sekali pakai."""
    BERLAKU_MENIT = 60

    member     = models.ForeignKey('Member', on_delete=models.CASCADE, related_name='token_reset_sandi')
    token_hash = models.CharField(max_length=64, unique=True)
    dibuat     = models.DateTimeField(auto_now_add=True, db_index=True)
    dipakai    = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-dibuat']

    def __str__(self):
        return f'{self.member} {self.dibuat:%Y-%m-%d %H:%M}'

    @classmethod
    def bersihkan_lama(cls):
        return cls.objects.filter(dibuat__lt=timezone.now() - timedelta(days=1)).delete()[0]


class PendaftaranTertunda(models.Model):
    """Pendaftaran yang menunggu email diverifikasi. Akun (Member) baru dibuat, atau akun hasil impor
    baru diklaim, setelah tautan di email diklik; jadi email milik orang lain tidak bisa dipakai mendaftar."""
    BERLAKU_JAM = 24

    email         = models.EmailField(db_index=True)
    display_name  = models.CharField(max_length=200)
    password_hash = models.CharField(max_length=128)
    token_hash    = models.CharField(max_length=64, unique=True)
    dibuat        = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-dibuat']

    def __str__(self):
        return f'{self.email} {self.dibuat:%Y-%m-%d %H:%M}'

    @classmethod
    def bersihkan_lama(cls):
        return cls.objects.filter(dibuat__lt=timezone.now() - timedelta(hours=cls.BERLAKU_JAM * 2)).delete()[0]


class KodeMasuk(models.Model):
    """Kode 6 angka yang dikirim ke email setelah kata sandi benar. Yang disimpan hanya hash-nya;
    berlaku 10 menit, sekali pakai, dan hangus setelah 5 kali salah."""
    BERLAKU_MENIT = 10
    MAKS_SALAH = 5

    member    = models.ForeignKey('Member', on_delete=models.CASCADE, related_name='kode_masuk')
    kode_hash = models.CharField(max_length=64)
    dibuat    = models.DateTimeField(auto_now_add=True, db_index=True)
    salah     = models.PositiveSmallIntegerField(default=0)
    dipakai   = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-dibuat']

    def __str__(self):
        return f'{self.member} {self.dibuat:%Y-%m-%d %H:%M}'

    @classmethod
    def bersihkan_lama(cls):
        return cls.objects.filter(dibuat__lt=timezone.now() - timedelta(days=1)).delete()[0]
