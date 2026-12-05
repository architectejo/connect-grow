#!/bin/sh
set -e

python manage.py migrate --noinput
python manage.py persist_assurance_levels
python manage.py setup_roles
python manage.py collectstatic --noinput

exec "$@"
