#!/bin/sh
set -e

echo "Menjalankan migrasi database..."
python manage.py migrate --noinput
python manage.py createcachetable

echo "Mengumpulkan file statis..."
python manage.py collectstatic --noinput

exec "$@"
