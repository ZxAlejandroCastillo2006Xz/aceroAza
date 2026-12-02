# Respaldo y recuperación de la base de datos

Cubre PS-05 ("restauración de un respaldo"), antes planificada y no implementada. **RPO** objetivo: 24 h (respaldo diario). **RTO** objetivo: 2 h.

## 1. Respaldo manual (PostgreSQL, Neon o RDS)
```bash
# Usa el usuario de la aplicación, NO el maestro. Formato "custom" (comprimido y restaurable por partes).
pg_dump "postgresql://USUARIO:CLAVE@HOST:5432/aceroaza?sslmode=verify-full&sslrootcert=certs/global-bundle.pem" \
        -Fc -f respaldo_$(date +%Y%m%d).dump
```
Guardar el `.dump` fuera del servidor de la aplicación y **nunca** en git. Conservar 7 diarios y 4 semanales.

## 2. Restauración (siempre primero en una base temporal)
```bash
createdb aceroaza_restauracion
pg_restore --no-owner -d aceroaza_restauracion respaldo_YYYYMMDD.dump
```
## 3. Verificación (evidencia que se adjunta a la prueba PS-05)
```sql
SELECT COUNT(*) FROM trefilado_inspeccion;     -- debe coincidir con el origen al momento del respaldo
SELECT MAX(fecha_hora) FROM trefilado_inspeccion;
```
Además: `DB_NAME=aceroaza_restauracion python manage.py check` y abrir el dashboard apuntando a esa base.
Registrar en `pruebas/REGISTRO_PRUEBAS.md`: fecha, respaldo usado, conteos, tiempo total y responsable.

## 4. Neon (ramas) como respaldo rápido
Crear una rama desde un instante anterior en la consola de Neon (restauración a un punto en el tiempo) y apuntar `DB_HOST/DB_NAME` a ella para validar antes de promover.

## 5. Recuperación ante desastre
1. Declarar el incidente (ver `PLAN_DE_MANTENCION.md`, sección 4).
2. Crear base nueva, restaurar el último respaldo válido, `python manage.py migrate`.
3. Cambiar las variables `DB_*` en Render y redeploy; probar `/salud/`.
4. Rotar claves y tokens si hubo compromiso. Informar las inspecciones perdidas entre el respaldo y la caída.
