# Despliegue en la web (Render + base de datos PostgreSQL en Neon)

1. **GitHub:** sube la carpeta `aza` a un repositorio **privado**. El `.gitignore` excluye `.env`: nunca lo subas.
2. **Neon** (neon.tech): proyecto con la base `aceroaza`. En *Connect* apaga *Connection pooling* y toma el *host*, el usuario y la clave.
3. **Render** → New → Web Service → conecta el repositorio.
   - Root Directory: `aza` (solo si el repositorio contiene esa carpeta)
   - Build Command: `./build.sh`  (instala, junta estáticos, migra y crea roles)
   - Start Command: `gunicorn aza_monitor.wsgi --bind 0.0.0.0:$PORT`
   - Health Check Path: `/salud/`
4. **Variables de entorno:**
   `DEBUG=0`, `SECRET_KEY=<clave larga>`, `ALLOWED_HOSTS=.onrender.com`, `CSRF_TRUSTED_ORIGINS=https://*.onrender.com`, `BEHIND_PROXY=1`,
   `DB_ENGINE=postgres`, `DB_NAME=aceroaza`, `DB_USER=<usuario de Neon>`, `DB_PASSWORD=<clave de Neon>`, `DB_HOST=<host sin -pooler>`, `DB_PORT=5432`, `DB_SSLMODE=require`.
   Neon no necesita abrir puertos en ningún firewall.
5. Primer despliegue: el `build.sh` crea las tablas. Para cargar usuarios y datos demo, ejecútalo una vez desde tu equipo con el mismo `.env`:
   `python manage.py crear_demo` (imprime el token del simulador).
6. Simulador contra la web: `python simulador/simulador_final.py --url https://<app>.onrender.com` con `API_TOKEN_SIMULADOR`.
7. El plan gratuito de Render se duerme tras 15 min sin visitas: abre la página antes de presentar.

## Seguridad de la conexión a la base (recomendado)
`DB_SSLMODE=require` cifra pero **no verifica** la identidad del servidor. Para producción usa verificación completa:
descarga el certificado raíz de tu proveedor (en AWS RDS: `global-bundle.pem`; en Neon el CA del sistema sirve), guárdalo en `certs/` y define
`DB_SSLROOTCERT=certs/<archivo>.pem`: la aplicación activa `sslmode=verify-full` automáticamente. Usa además un usuario de BD sin privilegios de administrador
(nunca el maestro) y sigue `docs/RESPALDO_Y_RECUPERACION.md` y `docs/PLAN_DE_MANTENCION.md`.
