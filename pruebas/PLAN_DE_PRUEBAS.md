# Plan de pruebas — Aceros AZA (sistema de monitoreo de trefilado)

## 1. Objetivo y alcance
Verificar que el sistema cumple los requisitos funcionales (recepción de inspecciones, dashboard, alarmas, histórico, informe de gestión,
turnos, acuses, mantenimiento), de seguridad (RBAC, bloqueo de login, tokens, CSP, auditoría) y de rendimiento (latencia, ráfaga, carga sostenida),
y dejar evidencia reproducible. Alcance: aplicación Django, API de inspecciones y base de datos PostgreSQL en la nube (Neon).

## 2. Entorno
| Tipo | Entorno | Cómo se ejecuta |
|---|---|---|
| Automáticas (unitarias e integración) | Base temporal (SQLite en memoria o `test_<base>` en PostgreSQL) | `python manage.py test -v 2` |
| Verificación integral + evidencia | Motor del `.env` | `python pruebas/verificar.py` |
| Rendimiento y estrés | Servidor real + **PostgreSQL en la nube** | `pruebas/README_pruebas.md` (Locust y `latencia.py`) |
| Manuales de aceptación | Navegador + HeidiSQL/Neon | sección 6 |

## 3. Estrategia
1. **Automáticas** (118): lógica de negocio, API, permisos, seguridad, informe. Se ejecutan en cada cambio.
2. **Seguridad estática**: `bandit` (código) y `pip-audit` (dependencias), `check --deploy` (configuración).
3. **Rendimiento y estrés**: Locust (carga mixta, rampa y ráfaga de 100 envíos) y `latencia.py` (tiempo desde el envío hasta que aparece en el dashboard).
4. **Manuales de aceptación**: flujos de extremo a extremo contra la base en la nube (sección 6).

## 4. Matriz de cobertura (función → pruebas → criterio de aceptación)
| Función | Clase de pruebas | N.º | Criterio de aceptación |
|---|---|---|---|
| Modelo de datos (recetas, lotes, claves, restricciones) | `ModelosTests` | 7 | Duplicados y límites invertidos rechazados por la BD; borrar receta con lotes bloqueado (PROTECT) |
| API de inspecciones (CU01) | `ApiTests` | 17 | 201 con estado correcto; bordes inclusivos; 400 ante JSON/ángulo inválido (nunca 500); 401 sin token; 503 si cae la BD; el cliente no falsea la evaluación |
| Batch = lote + código XX | `BatchLoteTests` | 3 | Se compone `<lote>-XX`; formatos inválidos → 400 |
| Dashboard, histórico, roles | `HistoricoYRolesTests` | 13 | Operador ve dashboard pero no histórico ni admin; supervisor atiende alarmas y edita observación; XSS escapado; polling 204 sin cambios |
| Seguridad | `SeguridadTests` (+ `CookieUltimaVisitaTests`, `TemaAdminTests`) | 21 + 4 + 2 | Bloqueo tras intentos fallidos; límite de tasa 429; token hasheado y revocable; CSP con nonce; cookies HttpOnly/SameSite; auditoría inalterable; clave débil rechazada |
| Intentos de login configurables | `ConfiguracionLoginTests` | 6 | El límite sale de la tabla (no del código), con rangos válidos y auditoría del cambio |
| Aviso de bloqueo al administrador | `BloqueoNotificaAdminTests` | 2 | Se crea la notificación y se envía correo; solo el administrador la ve |
| Interacción del operador / dos operadores | `OperadoresTests`, `NombresVisiblesTests` | 5 + 3 | Cada acción queda a nombre de quien la hizo; nombres completos en la interfaz |
| Informe de gestión | `InformeGestionTests` | 12 | Tasas correctas; ranking de trabajadores; turnos en hora local; proyección con regresión; sin datos suficientes no proyecta; CSV sin inyección de fórmulas |
| Turnos y bitácora | `TurnosTests` | 9 | Batches ligados al turno abierto; un solo turno abierto (también a nivel BD); entrega obligatoria; solo el dueño o un supervisor cierra |
| Acuse de alarma y racha de rechazos | `AcuseAlarmaTests` | 10 | Alerta con N rechazos seguidos (configurable); acuse con motivo de lista; doble acuse → 409; Pareto de causas en el informe |
| Mantenimiento | `MantenimientoTests` | 4 | El operador crea tickets; solo el supervisor cambia el estado; tipos inválidos rechazados |

## 5. Casos de borde y estrés
- **Borde**: ángulo exactamente en el límite (inclusivo), NaN/Infinity, número como texto, JSON demasiado grande, campo faltante, lote inexistente, receta ausente.
- **Concurrencia**: dos turnos abiertos a la vez (restricción en la base), doble acuse de la misma alarma, ráfaga de 100 envíos simultáneos (`RafagaUser`).
- **Fallas**: caída de la base de datos → 503 controlado (`test_pi15`), token revocado → 401, fuerza bruta de token → 429.
- **Estrés**: carga mixta sostenida y rampa de usuarios (`locustfile.py`, `locustfile_rampa.py`); latencia p95 (`latencia.py`).

## 6. Pruebas manuales de aceptación (ejecutar contra la base en la nube)
| ID | Procedimiento | Resultado esperado | Resultado obtenido |
|---|---|---|---|
| M01 | `/admin/`: crear, editar y borrar una receta; consultar `trefilado_receta` en HeidiSQL | El cambio aparece en la base en la nube; borrar una receta con lotes lo impide | [COMPLETAR] |
| M02 | Abrir turno con `operador1`, correr el simulador 2 min | Cada batch con código `L-…-XX`, a nombre del operador; filas nuevas en `trefilado_inspeccion` | [COMPLETAR] |
| M03 | Forzar 3 rechazos seguidos y acusar la alarma con un motivo | Alerta crítica hasta el acuse; el acuse queda en `trefilado_acusealarma` | [COMPLETAR] |
| M04 | Cerrar el turno con entrega; entrar con `operador2` | `operador2` ve la bitácora del turno anterior | [COMPLETAR] |
| M05 | Equivocar la clave de un usuario hasta el bloqueo; entrar como administrador | Aviso de bloqueo en el dashboard del administrador | [COMPLETAR] |
| M06 | Abrir `/informe/?dias=todo` con `supervisor` | Resumen, decisiones sugeridas, proyección, Pareto y exportación CSV | [COMPLETAR] |
| M07 | `python pruebas/verificar.py` con `DB_ENGINE=postgres` | 118 pruebas OK, bandit 0, pip-audit sin vulnerabilidades | [COMPLETAR] |
| M08 | Ráfaga de 100 envíos contra la nube (PR-03) | 100 filas con código `-98`, sin errores | [COMPLETAR] |

## 7. Protocolo de ejecución y criterios
1. Actualizar dependencias: `pip install -r requirements.txt`.
2. Aplicar migraciones y roles: `python manage.py migrate` y `python manage.py crear_roles`.
3. Ejecutar `python pruebas/verificar.py` y guardar `evidencias/`.
4. Ejecutar las pruebas de rendimiento y las manuales; anotar resultados en la sección 6 y en `REGISTRO_PRUEBAS.md`.
5. **Aprobación:** 0 fallas automáticas; 0 hallazgos de bandit y de pip-audit; latencia p95 ≤ 2 s; ráfaga sin pérdida de registros; todas las manuales conformes.
6. Toda discrepancia se documenta en `DISCREPANCIAS_Y_RECOMENDACIONES.md`.
