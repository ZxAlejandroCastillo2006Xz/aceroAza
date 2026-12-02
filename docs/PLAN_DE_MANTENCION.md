# Plan de mantención — Sistema de monitoreo y trazabilidad del trefilado (Aceros AZA)

Objetivo: mantener el sistema disponible, seguro y útil para planta durante su vida útil. Aplica a la aplicación Django, la base de datos PostgreSQL, el despliegue en Render y los simuladores/cámaras que envían mediciones.

## 1. Roles y responsabilidades
| Rol | Responsable | Tareas |
|---|---|---|
| Líder técnico / despliegue | Integrante 1 | Render, variables de entorno, rotación de claves, revisión de PR |
| Base de datos y respaldos | Integrante 2 | Respaldos, pruebas de restauración, índices, monitoreo de espacio |
| Calidad y pruebas | Integrante 3 | Suite de pruebas, Locust, bandit, pip-audit, documentación |
| Cliente (jefatura de planta) | Supervisor AZA | Priorizar cambios, aprobar ventanas de mantención |
*(Ajustar los nombres reales de los tres integrantes.)*

## 2. Tipos de mantención
- **Correctiva:** errores detectados en producción. Se registra en GitHub Issues con etiqueta `bug`, se reproduce con una prueba automática y luego se corrige.
- **Preventiva:** actualizar dependencias, revisar logs y la salud de la base antes de que fallen.
- **Evolutiva:** nuevas funciones (integración ERP/MES, fotos de cámara de alta velocidad, más perfiles).
- **De seguridad:** parches, rotación de secretos, revisión de permisos y certificados.

## 3. Calendario
| Frecuencia | Actividad | Herramienta | Evidencia |
|---|---|---|---|
| Cada commit / PR | Suite de pruebas (125), bandit, pip-audit | GitHub Actions o `pruebas/verificar.py` | `evidencias/01…04` |
| Diaria | Respaldo de la base; revisión de `/salud/` y errores 5xx | Neon/RDS, Render logs | Registro de respaldos |
| Semanal | Revisión de logs de auditoría, alarmas sin acusar y bloqueos de login | Admin Django | Nota en el registro de mantención |
| Mensual | `pip list --outdated`, actualización menor de dependencias, `check --deploy` | pip, Django | Informe mensual |
| Mensual | **Prueba de restauración** de un respaldo en una base temporal | `docs/RESPALDO_Y_RECUPERACION.md` | Captura + fecha |
| Trimestral | Rotación de `SECRET_KEY`, claves de BD y tokens de dispositivos; revisión de usuarios y roles | `crear_token_dispositivo --rotar` | Acta |
| Trimestral | Prueba de carga contra la base real (PR-01 a PR-08) y comparación con la anterior | Locust | CSV + HTML |
| Anual | Revisión de versión de Python/Django (LTS) y del certificado raíz de la base | — | Plan de actualización |

## 4. Gestión de incidentes
1. Detectar (alerta de salud, aviso del operador, solicitud de mantenimiento en el sistema).
2. Clasificar: **Crítico** (línea sin monitoreo; atención en 1 h), **Alto** (función clave caída; 4 h), **Medio** (1 día hábil), **Bajo** (próximo ciclo).
3. Mitigar (volver al despliegue anterior en Render si procede) y comunicar a planta.
4. Corregir con prueba que reproduzca el fallo; documentar causa raíz en `pruebas/DISCREPANCIAS_Y_RECOMENDACIONES.md`.

## 5. Control de cambios
- Rama `main` protegida; todo cambio entra por Pull Request con al menos una revisión de otro integrante.
- Migraciones probadas primero contra una copia de la base; despliegue fuera del turno de mayor producción.
- Cada versión queda etiquetada (`v1.x`) con notas de cambios.

## 6. Escalabilidad y rendimiento
- Vigilar latencia p95 del endpoint de ingreso (objetivo < 0,5 s) y conexiones a la base.
- Si el volumen crece: índices por `fecha_hora` y `id_lote`, archivar inspecciones antiguas (> 12 meses) en una tabla histórica, pasar Render a un plan sin suspensión y usar *connection pooling*.
- El límite de solicitudes por dispositivo evita saturar la API ante una cámara defectuosa.

## 7. Recursos y costos estimados (referenciales)
Render (plan de pago bajo), PostgreSQL gestionado, ~4 h/mes de un integrante para mantención preventiva y ~2 h/trimestre para pruebas de carga y rotación de secretos.

## 8. Indicadores de la mantención
Disponibilidad mensual (meta ≥ 99 %), tiempo medio de resolución por severidad, vulnerabilidades abiertas (meta 0 críticas), éxito de la última restauración (sí/no y fecha).
