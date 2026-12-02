# Resultados obtenidos vs. esperados, análisis y recomendaciones

Resumen de lo ocurrido durante el desarrollo y la verificación (estado al 20/11/2026). "Verificado" = cubierto por una prueba automática o ejecutado.
"Pendiente" = debe ejecutarse contra la base en la nube y anotarse.

| # | Esperado | Obtenido | Causa | Corrección | Recomendación | Estado |
|---|---|---|---|---|---|---|
| 1 | Simulador y pruebas de carga siguen funcionando tras definir batch = lote + XX | La API respondía **400** a `locustfile.py`, `latencia.py` y al simulador antiguo | El contrato cambió (código de 2 dígitos) y los clientes usaban el formato largo | Scripts actualizados; códigos reservados 97/98/99 para pruebas | Versionar la API (`/api/v1/`) y tener pruebas de contrato | Verificado (latencia 8/8, p95 0,06 s; carga mixta 0 % de error) |
| 2 | El dashboard se refresca al registrar una acción | La optimización de polling (204) ignoraba acciones y acuses nuevos | El marcador de cambios solo consideraba inspecciones y alarmas | Se agregó el id de la última acción/acuse al marcador | Probar siempre el refresco ante cada evento nuevo | Verificado (`test_nueva_accion_rompe_el_204…`, `test_el_acuse_refresca_el_polling`) |
| 3 | Ráfaga de 40 envíos concurrentes sin pérdidas | 30 aceptados, **10 con 503** en SQLite | SQLite serializa las escrituras | El sistema responde 503 controlado (no cae) | Ejecutar la ráfaga contra PostgreSQL; el 503 queda como comportamiento seguro | **Pendiente** (M08) |
| 4 | Informe de desempeño por trabajador | Casi todos los batches quedaban **sin operador** | La cámara envía la inspección sin saber quién opera | Turnos: el batch se liga al turno abierto | Exigir turno abierto; el dashboard avisa cuando no hay | Verificado (`TurnosTests`) |
| 5 | `runserver` arranca tras actualizar el código | `ModuleNotFoundError: whitenoise` | Dependencia nueva no instalada en el equipo | — | `pip install -r requirements.txt` después de cada actualización (documentado) | Verificado |
| 6 | Conectar a la base en AWS RDS | `database "admin1" does not exist`, `password authentication failed` y laboratorio sin presupuesto ($50,3 de $50) | Campo "Base de datos" vacío en el cliente, instancias de más y presupuesto agotado | Migración a PostgreSQL en Neon con las mismas migraciones | Detener o eliminar instancias sin uso, vigilar el gasto; documentar las variables de conexión | Verificado (`migrate` OK, 27 tablas) |
| 7 | Análisis estático sin hallazgos | **1 hallazgo bajo** (B311, `random`) en el comando de datos simulados | Uso de `random` para datos de prueba, no criptográfico | Marcado con `# nosec B311` y justificación | Integrar bandit al flujo de entrega | Verificado (0 hallazgos) |
| 8 | Suite verde tras agregar un parámetro a la configuración | Falló `test_admin_edita_la_tabla…` | El formulario exigía el campo nuevo `rechazos_seguidos_alerta` | Prueba actualizada | Las pruebas detectaron la regresión: mantenerlas en cada cambio | Verificado |

| 9 | PR-03 (ráfaga de 100) se completa | Excepción de Locust: `missing 1 required positional argument: 'instance'` (`evidencias/PR-03_exceptions.csv`) | Se reasignaba `self.wait_time = constant(1)` en la instancia | `wait_time` pasó a ser un método de la clase | Volver a ejecutar PR-03 contra la base en la nube y archivar el CSV | Corregido (re-ejecutar y registrar) |
| 10 | El perfil Calidad se diferencia del Supervisor | No existía el rol | Solo había Operador, Supervisor y Administrador | Rol Calidad de solo lectura + histórico e informe (`tests_roles.py`) | Definir con AZA si Calidad debe editar observaciones | Verificado |

## Recomendaciones generales
1. **Integración continua**: ejecutar la suite, bandit y pip-audit en cada `push` (GitHub Actions).
2. **Pruebas de rendimiento contra PostgreSQL** y guardar los resultados como evidencia (el CSV de Locust de la entrega anterior corresponde a otra versión).
3. **Respaldos y recuperación**: usar los respaldos y ramas de Neon; documentar el procedimiento de restauración (RF18).
4. **Observabilidad**: monitorear latencia, errores 4xx/5xx y conexiones a la base.
5. **Seguridad en producción**: rotar claves y tokens antes de una puesta en marcha real y restringir el acceso a la base; las claves demo son solo para la demostración.
6. **Integraciones pendientes**: conexión con ERP/MES (SAP) y fotos de la cámara a alta velocidad, hoy fuera de alcance.
