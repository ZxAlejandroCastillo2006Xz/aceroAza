#!/usr/bin/env bash
# Se ejecuta en cada despliegue (Render/Railway): dependencias, estáticos y esquema de la base de datos.
set -o errexit
pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py migrate --noinput
python manage.py createcachetable
python manage.py crear_roles
