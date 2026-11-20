# Aceros AZA — Sistema Web de Monitoreo y Trazabilidad del Trefilado

Proyecto Django + PostgreSQL. Recibe mediciones de ángulo por una API, las evalúa contra la
receta del lote, las guarda con trazabilidad, las muestra en un dashboard y gestiona alertas.

## 1. Instalación (Windows / Linux)

```bash
python -m venv .venv
.venv\Scripts\activate            # Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # Linux/Mac: cp .env.example .env   -> editar valores
```

## 2. Base de datos PostgreSQL

Instalar PostgreSQL (postgresql.org, incluye pgAdmin 4). En pgAdmin, conectado como `postgres`, abrir *Query Tool*:

```sql
CREATE USER aza_app WITH PASSWORD 'una_clave_segura' CREATEDB;
CREATE DATABASE aceros_aza OWNER aza_app;
```

`CREATEDB` permite que las pruebas automáticas creen su base temporal (`test_aceros_aza`).
En `.env` deja `DB_ENGINE=postgres` y la misma clave en `DB_PASSWORD`. (`DB_ENGINE=sqlite` sirve para probar sin instalar nada;
`DB_ENGINE=mysql` sigue disponible para MariaDB/MySQL.)

### 2b. Base de datos en AWS RDS (PostgreSQL)

1. En `.env`: `DB_ENGINE=postgres`, `DB_HOST=<tu-instancia>.us-east-1.rds.amazonaws.com`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`.
2. Descarga `global-bundle.pem` desde `https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem` y pon su ruta en `DB_SSLROOTCERT`
   (activa `sslmode=verify-full`: la conexión va cifrada y se valida el servidor).
3. El *security group* de RDS debe permitir el puerto 5432 solo desde la IP del servidor/tu equipo (no `0.0.0.0/0`).
4. `python manage.py migrate` y `python manage.py createcachetable` crean las tablas en RDS (incluida `configuracion de seguridad` y notificaciones de bloqueo).
5. Nunca subas `.env` ni el `.pem` con claves a git: usa un usuario de BD distinto de `postgres` en producción.

## 3. Arranque

```bash
python manage.py migrate
python manage.py createcachetable   # caché compartida (límites de tasa)
python manage.py crear_demo         # roles, usuarios, receta, lotes y token del simulador (solo DEBUG=1)
python manage.py runserver
```

Usuarios demo (clave `Demo-AZA-2026!`): `operador1`, `operador2`, `supervisor`, `admin_aza`. **No usen `crear_demo` en producción.**
En producción: `python manage.py crear_roles` y creen los usuarios reales asignándoles un grupo
(Supervisores y Administradores deben tener *Es staff* para entrar a `/admin/`).

Los tokens de la API son **por dispositivo** y solo se guarda su hash. `crear_demo` imprime el del simulador;
para un dispositivo real: `python manage.py crear_token_dispositivo "camara-linea-1"` (se muestra una sola vez;
`--rotar` para reemplazarlo; se revoca desmarcando *Activo* en el admin).

Simulador de la cámara (otra terminal, con el token impreso):

```bash
set API_TOKEN_SIMULADOR=aza_xxxxxxxx...        # Linux/Mac: export ...
python simulador/simulador_final.py --url http://127.0.0.1:8000 --intervalo 4
```

## 4. Pantallas y roles

| Ruta | Qué es | Operador | Supervisor | Administrador |
|---|---|:-:|:-:|:-:|
| `/` | Dashboard en tiempo real (últimas 20, receta, límites, alarmas) | ✔ | ✔ (atiende alarmas) | ✔ |
| `/historico/` | Histórico con filtros por lote, estado y fecha | ✖ | ✔ | ✔ |
| `/inspecciones/<id>/` | Detalle y observación | ✖ | ✔ (edita observación) | ✔ |
| `/admin/` | Recetas, lotes, usuarios, alarmas | ✖ | solo lectura | ✔ |

## 4b. Cambios de requisitos (nota de la reunión)

- **Batch = lote + código extra `XX`.** El código visible es `<lote>-XX` (p. ej. `L-2026-001-07`), legible y apto para código de barras.
  La API recibe en `id_batch` solo el `XX` (2 dígitos; también acepta el código completo del mismo lote) y el servidor arma el código. Otro formato → 400.
- **Intentos de login configurables.** Ya no están en el código: el Administrador los cambia en `/admin/` → *Configuración de seguridad*
  (tabla de una fila: intentos permitidos 1–20 y minutos de bloqueo). `LOGIN_MAX_INTENTOS` solo da el valor inicial. Cada cambio queda auditado.
- **Operador interactúa con el sistema.** En el dashboard registra *Adelantar / Retrasar / Sin ajuste* el siguiente batch (+ comentario) sobre la última
  inspección: `POST /api/inspecciones/<id>/accion/`. Queda a nombre del operador, visible en el dashboard, el detalle y la auditoría.
- **Dos operadores** (`operador1`, `operador2`), cada acción atribuida a quien la hizo.
- **Notificación de bloqueo al Administrador.** Cuando un usuario se bloquea se crea un aviso en el dashboard del Administrador
  (`/api/notificaciones/`, marcar como leído) y se envía correo a los administradores con email.

## 4c. Informe de gestión (entrega 80 %)

Ruta `/informe/` (perfiles Supervisor y Administrador). Se genera con los datos de la base en la nube y responde a dos preguntas:

- **¿Ayuda a decidir?** Resumen ejecutivo (batches, tasa de éxito/error, alarmas) comparado con el período anterior; desempeño por **trabajador**
  (batches, éxito, error, adelantar/retrasar), por **turno**, por **receta** y por **lote**; y una sección **«Decisiones sugeridas»** con reglas explicables
  (receta con más rechazos, turno o trabajador fuera de lo normal, alarmas sin atender, lotes sin receta).
- **¿Proyecta?** Regresión lineal sobre la tasa de rechazo diaria → **tendencia y rechazo esperado a 7 días** (con confianza R²), y **deriva del ángulo medio**
  por receta (días estimados para alcanzar un límite).

Incluye **Imprimir / guardar PDF** y **Exportar inspecciones (CSV)** (con protección contra inyección de fórmulas; queda auditado).
Para demostrarlo sin esperar días de datos: `python manage.py crear_demo` y luego `python manage.py generar_historico_demo --dias 14` (solo DEBUG, datos simulados).

**Nombres de personas:** el sistema muestra nombre y apellido (si no los hay, el usuario). `crear_demo` los asigna (Carlos Muñoz, Daniela Rojas, Marcela Soto, Andrés Pérez) sin pisar los que ya se hayan editado; se cambian en `/admin/` → Usuarios.

**CRUD contra la nube (demo):** `/admin/` → Recetas, Lotes y Configuración de seguridad (crear, leer, editar, eliminar; una receta con lotes no se puede borrar: PROTECT).

## Pruebas y evidencia

`pruebas/PLAN_DE_PRUEBAS.md` (plan, matriz de cobertura y casos manuales), `pruebas/DISCREPANCIAS_Y_RECOMENDACIONES.md` (obtenido vs. esperado) y `python pruebas/verificar.py` (regenera `evidencias/`).
Tras actualizar el código: `pip install -r requirements.txt`, `python manage.py migrate` y `python manage.py crear_roles`.

## 4d. Turnos, acuse de alarmas y mantenimiento (operador)

- **Turno y bitácora** (`/turno/`): el operador abre su turno; mientras esté abierto, cada batch que llega queda ligado a su nombre (trazabilidad).
  Solo puede haber **un turno abierto** a la vez (restricción en la base de datos). Al cerrar escribe la **entrega de turno** (obligatoria) y el siguiente operador la ve al entrar.
  Un supervisor puede cerrar un turno abandonado.
- **Acuse de alarma:** con N rechazos seguidos (por defecto 3, editable en `/admin/` → Configuración de seguridad) el dashboard muestra una **alerta crítica**
  hasta que el operador acusa recibo, elige el **motivo** de la lista (desgaste de rodillo, temperatura baja, desajuste de guía, otro; editable en *Motivos de falla*)
  y documenta si **detuvo la línea** o **modificó la velocidad**. `POST /api/alarmas/<id>/acuse/`.
- **Mantenimiento** (`/mantenimiento/`): el operador crea tickets (cámara sucia, desenfocada, sin señal…) y el supervisor los toma o cierra.
- El **informe de gestión** suma el Pareto de causas, las acciones correctivas, los turnos y las solicitudes de mantención.
- **Al actualizar una base existente:** `python manage.py migrate` (crea tablas y carga los 4 motivos) y `python manage.py crear_roles` (da los permisos nuevos).
- No incluido (requiere sistemas externos): integración real con ERP/MES (SAP) y fotos de la cámara; se pueden simular.

## 5. Contrato de la API

`POST /api/inspeccion/` — `Authorization: Bearer <token del dispositivo>`, `Content-Type: application/json`

```json
{"id_lote": "L-2026-001", "id_batch": "07", "angulo": 15.2,
 "datos_simulador_json": {"fps": 1660, "num_fotos": 130, "temperatura_c": 950}}
```

| Código | Cuándo |
|---|---|
| 201 | Guardada. `{"id": n, "estado": "APROBADO / RECHAZADO / SIN_RECETA"}` |
| 400 | JSON inválido, campos faltantes, ángulo no numérico/NaN/fuera de `ANGULO_MIN–ANGULO_MAX`, lote inexistente |
| 401 | Token ausente, inválido o revocado |
| 429 | Demasiadas solicitudes (límite por dispositivo) o demasiados tokens inválidos desde la misma IP |
| 405 | Método distinto de POST |
| 503 | Falla de base de datos (no se guardó nada) |

Estados: `APROBADO` (dentro de los límites, **inclusivos**), `RECHAZADO` (fuera), `SIN_RECETA` (lote sin receta).
Rechazados y sin receta generan una **alarma** pendiente que el supervisor atiende desde el dashboard.
Cada inspección guarda una instantánea de la receta usada (`datos_simulador_json.evaluacion`): editar la
receta después no altera cómo se evaluó el pasado.

Otros: `GET /api/historico/` (sesión), `POST /api/alarmas/<id>/atender/` (permiso `change_alarma`), `GET /salud/`.

## 6. Pruebas

```bash
python manage.py test        # 118 pruebas: modelos, API 400/401/429/503, roles, alarmas, XSS, seguridad, tema del admin
```

Rendimiento: Locust contra un entorno de *staging*, no producción.

## 6b. Seguridad implementada

| Riesgo | Medida | Dónde |
|---|---|---|
| API abierta / token robado | Token **por dispositivo**, solo hash SHA-256 en la BD, revocable, con último uso | `DispositivoToken`, `seguridad.py` |
| Fuerza bruta contra la API | Límite por dispositivo (120/min) y bloqueo por IP tras 20 tokens inválidos/min → 429 | `autenticar_dispositivo` |
| Fuerza bruta contra el login | Bloqueo de 15 min tras 5 intentos fallidos (usuario + IP) | `django-axes` |
| Contraseñas débiles | Mínimo 10 caracteres, sin claves comunes ni solo numéricas | `AUTH_PASSWORD_VALIDATORS` |
| Sesión robada | Cookies `HttpOnly`, `SameSite=Lax`, `Secure` en producción; la sesión expira a las 8 h | `settings.py` |
| XSS | Autoescape de Django, `textContent` en el dashboard y **CSP con nonce** (sin `unsafe-inline` ni `unsafe-eval`) | `middleware.py`, plantillas |
| Clickjacking / sniffing / fuga de datos | `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`, `Cache-Control: no-store` | `middleware.py`, `settings.py` |
| Tráfico sin cifrar | HTTPS forzado, HSTS (1 año, con subdominios) en producción | `settings.py` |
| Peticiones gigantes | Máximo 64 KB por petición y 4 KB de JSON de metadatos | `settings.py`, `views.py` |
| Falsificar la evaluación | La clave `evaluacion` del JSON la escribe solo el servidor | `registrar_inspeccion_api` |
| Sin rastro de lo ocurrido | **Bitácora de auditoría** (login, logout, fallos, bloqueos, tokens, alarmas atendidas), de solo lectura | `EventoAuditoria` |
| Panel de administración expuesto | Ruta configurable (`ADMIN_URL`), solo staff, permisos por rol | `settings.py`, `urls.py` |

Verificaciones ejecutadas sobre esta versión: `manage.py test` (60 OK), `bandit` (0 hallazgos; 3 falsos positivos
documentados con `# nosec`), `pip-audit` (sin vulnerabilidades conocidas) y `check --deploy` con `DEBUG=0`
(solo avisa de `HSTS_PRELOAD`, que es decisión del dominio: actívalo con `HSTS_PRELOAD=1` solo si todo el dominio será HTTPS).

**Lo que sigue dependiendo de la infraestructura** (el código no lo puede resolver): terminar TLS 1.2+ en Nginx,
`BEHIND_PROXY=1` solo si hay proxy de confianza delante, MySQL con TLS y en otro servidor, secretos fuera del repositorio,
firewall y respaldos.

## 7. Puesta en producción (resumen)

- `DEBUG=0`, `SECRET_KEY` y `ALLOWED_HOSTS` reales por variables de entorno. Con `DEBUG=0` se activan
  redirección a HTTPS, cookies seguras y HSTS.
- Gunicorn detrás de Nginx con TLS 1.2+ (`gunicorn aza_monitor.wsgi`) y `collectstatic`.
- MariaDB en un servidor aparte, usuario de privilegios mínimos, respaldo diario (`mysqldump`) y prueba de restauración.
- Verificar con `python manage.py check --deploy`.
- Ejecutar `createcachetable` y, si hay varios procesos de Gunicorn, mantener la caché en base de datos (ya configurado).

## 7b. Tema del panel de administración

El admin de Django usa la identidad del dashboard: `static/trefilado/admin.css` (colores y tarjetas),
`templates/admin/base_site.html` (logo) y los títulos en `aza_monitor/urls.py`. No toca la app `trefilado`.

## 8. Estructura

```
aza_monitor/   configuración (settings, urls, wsgi)
trefilado/     models, views, admin, seguridad, tests, comandos crear_roles / crear_demo
templates/     base, login, dashboard, histórico, detalle, admin/base_site.html (tema del admin)
static/        trefilado/admin.css (tema del admin)
simulador/     simulador_final.py
```
