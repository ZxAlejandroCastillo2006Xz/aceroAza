# Registro de ejecución de pruebas

Regla: una prueba solo pasa a **EJECUTADA** cuando existe su resultado real y su evidencia en `evidencias/`. Mientras no, queda **PLANIFICADA**.
La columna "Resultado propio" la llena el equipo con lo que obtuvo en su máquina (MariaDB); no copies resultados de otra persona.

## Pruebas automáticas (`python manage.py test`, 60 pruebas)

| ID del plan | Qué verifica | Dónde está | Estado | Resultado propio (MariaDB) |
|---|---|---|---|---|
| PU-01 a PU-06 | Modelos: receta válida, nombre y lote únicos, PROTECT, JSON conservado, campos opcionales | `trefilado/tests.py` → ModelosTests | Automatizada | **[COMPLETAR]** |
| PI-01 a PI-04 | Aprobado, rechazado (bajo y alto) y bordes inclusivos | ApiTests | Automatizada | **[COMPLETAR]** |
| PI-05 | Lote inexistente → 400 | ApiTests | Automatizada | **[COMPLETAR]** |
| PI-06, PI-06b | JSON inválido y campos faltantes → 400 | ApiTests | Automatizada | **[COMPLETAR]** |
| PI-07, PI-08 | Histórico: máximo 20, más reciente primero, lista vacía | HistoricoYRolesTests | Automatizada | **[COMPLETAR]** |
| PI-09 | `/admin/` sin sesión redirige al login | HistoricoYRolesTests | Automatizada | **[COMPLETAR]** |
| PI-10 | Método distinto de POST → 405 | ApiTests | Automatizada | **[COMPLETAR]** |
| PI-11 | Token ausente, inválido o revocado → 401 | ApiTests, SeguridadTests | Automatizada | **[COMPLETAR]** |
| PI-12 | Dashboard e histórico sin sesión | HistoricoYRolesTests | Automatizada | **[COMPLETAR]** |
| PI-13 | Ángulo inválido (texto, nulo, NaN, infinito, fuera de rango) → 400, nunca 500 | ApiTests | Automatizada | **[COMPLETAR]** |
| PI-14 | Lote sin receta → SIN_RECETA y alarma | ApiTests | Automatizada | **[COMPLETAR]** |
| PI-15 | Falla de base de datos → 503 sin filtrar detalles | ApiTests | Automatizada | **[COMPLETAR]** |
| PI-16 | Rechazo genera alarma pendiente | ApiTests | Automatizada | **[COMPLETAR]** |
| PI-17 | Atender alarma: supervisor sí, operador 403, anónimo 401, doble atención 409 | HistoricoYRolesTests | Automatizada | **[COMPLETAR]** |
| PS-01 a PS-03 | Permisos por rol (operador, supervisor, administrador) | HistoricoYRolesTests | Automatizada | **[COMPLETAR]** |
| PS-03b | XSS en observación se escapa | HistoricoYRolesTests | Automatizada | **[COMPLETAR]** |
| PS-04 | Bloqueo de login tras 5 intentos | SeguridadTests | Automatizada | **[COMPLETAR]** |
| (nuevas) | Límites de tasa y su reinicio por minuto, cabeceras y CSP con nonce, cookies, auditoría, tokens, tema del admin | SeguridadTests, aza_monitor/tests.py | Automatizada | **[COMPLETAR]** |

## Pruebas que NO son automáticas

| ID | Qué verifica | Cómo se ejecuta | Estado | Resultado / evidencia |
|---|---|---|---|---|
| PR-01 a PR-05 | Rendimiento y concurrencia | `python pruebas/rendimiento.py <escenario>` | PLANIFICADA hasta ejecutarla | **[COMPLETAR]** |
| PR-06 | Latencia de extremo a extremo | `python pruebas/latencia.py` | PLANIFICADA hasta ejecutarla | **[COMPLETAR]** |
| PR-07 | Estabilidad 30 min | `python pruebas/rendimiento.py pr07` | PLANIFICADA hasta ejecutarla | **[COMPLETAR]** |
| PR-08 | Recuperación ante caída de la BD | Manual (ver README_pruebas.md) | PLANIFICADA hasta ejecutarla | **[COMPLETAR]** |
| PS-05 | Restauración de un respaldo | No existe respaldo automático todavía | **PLANIFICADA (no implementado)** | — |
| PM-xx | Pruebas manuales del plan de la ES2 (flujos por perfil, usabilidad) | Navegador, siguiendo el plan | PLANIFICADA hasta ejecutarla | **[COMPLETAR]** capturas por perfil |
| PM-08 | Accesibilidad visual (contraste, lector de pantalla) | Herramienta de contraste + revisión manual | PLANIFICADA | **[COMPLETAR]** |

## Registro de defectos

| ID | Prueba | Descripción | Severidad | Causa | Corrección | Reprueba |
|---|---|---|---|---|---|---|
| D-01 | PI-13 | Entradas inválidas producían HTTP 500 | Alta | Conversión sin validar | Validación por campo → 400 | Automatizada |
| D-02 | PI-14 | SIN_RECETA nunca se asignaba | Media | Receta obligatoria en el lote | Lote con receta opcional | Automatizada |
| D-03 | PI-11 / PI-12 | API y dashboard sin autenticación | Alta | No implementada | Login, roles y token por dispositivo | Automatizada |
| D-04 | Uso real | El límite de tasa nunca se vaciaba: tras pocos tokens inválidos la IP quedaba bloqueada para siempre (429) | Alta | La caché renovaba la expiración en cada intento | Contadores por ventana fija de 60 s | 2 pruebas de regresión |
| D-05 | PR-03 (ensayo en SQLite) | `database is locked` (503) con 5 escrituras simultáneas | Baja (solo SQLite) | SQLite serializa escrituras | `transaction_mode: IMMEDIATE` para SQLite; en MariaDB no aplica | PR-03 |
| (nuevos) | | **[COMPLETAR con lo que encuentren al ejecutar las pruebas]** | | | | |
