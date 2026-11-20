# Pruebas y evidencias — Aceros AZA

Todo se ejecuta **desde la carpeta que contiene `manage.py`** (la carpeta `aza`). Los resultados quedan en `evidencias/`.

## 0. Preparación (una sola vez)

```powershell
pip install locust bandit pip-audit
```

**Pruebas sobre MariaDB.** Django crea una base temporal `test_aceros_aza` para correr las pruebas, y `aza_app` no tiene permiso sobre ella.
En HeidiSQL, como `root`:

```sql
GRANT ALL PRIVILEGES ON `test\_%`.* TO 'aza_app'@'localhost';
FLUSH PRIVILEGES;
```

Y en el `.env` deja `DB_ENGINE=mysql` y `DEBUG=1`.

## 1. Pruebas automáticas y verificaciones de seguridad

```powershell
python pruebas/verificar.py
```

Genera `evidencias/01_pruebas_automaticas.txt` (las 60 pruebas), `02_check_deploy.txt`, `03_bandit.txt`, `04_pip_audit.txt`,
`05_migraciones.txt` y `RESUMEN.txt`. El resumen avisa si corrieron sobre SQLite en vez de MariaDB.
**Para el informe, pega la salida de las pruebas ejecutada con `DB_ENGINE=mysql`.**

## 2. Pruebas de rendimiento (PR-01 a PR-08)

Se hacen contra un servidor de **staging** (en esta etapa, tu servidor local). Nunca contra producción.

1. Terminal A: `python manage.py runserver`
2. Terminal B (carpeta `aza`):
   ```powershell
   python manage.py crear_token_dispositivo "simulador-demo" --rotar
   $env:API_TOKEN_SIMULADOR="aza_el_token_que_imprimio"
   python pruebas/rendimiento.py pr01          # un escenario
   python pruebas/rendimiento.py todos         # PR-01 a PR-05 seguidos (tarda ~25 min; hay pausas de 65 s a propósito)
   ```
   Primero ensaya con `--rapido` (versión corta) para comprobar que todo responde.

| ID | Escenario | Carga | Criterio |
|---|---|---|---|
| PR-01 | Un simulador | 1 cliente, POST cada 4 s, 5 min | 0 % errores; p95 < 500 ms |
| PR-02 | Dashboard | 20 navegadores, consulta cada 2 s, 2 min | 0 % errores; p95 < 1 s |
| PR-03 | Ráfaga | 100 POST con 5 clientes en paralelo | 100 respuestas 201 y exactamente 100 filas nuevas |
| PR-04 | Carga mixta | 5 simuladores + 10 navegadores, 5 min | 0 % errores; p95 del dashboard < 1 s |
| PR-05 | Escalonada | 5 simuladores + navegadores de 5 en 5 cada 30 s hasta 100 | Informa en qué nivel aparece la degradación |
| PR-06 | Latencia de extremo a extremo | `python pruebas/latencia.py --n 30` | p95 <= 4 s (2 ciclos del dashboard) |
| PR-07 | Estabilidad | `python pruebas/rendimiento.py pr07` (30 min) | 0 % errores; memoria y conexiones sin crecimiento sostenido (mírelo a mano) |
| PR-08 | Falla de BD | Manual (ver abajo) | 503 controlados y recuperación sin reiniciar la app |

**PR-03:** además comprueba en HeidiSQL `SELECT COUNT(*) FROM trefilado_inspeccion WHERE id_batch LIKE '%-98';` → debe dar 100 por corrida.

**Códigos de batch de prueba.** El batch es `<lote>-XX`; el tráfico de prueba usa códigos reservados: `99` carga normal, `98` ráfaga (PR-03), `97` latencia (PR-06). Para limpiar tras las pruebas: `DELETE FROM trefilado_inspeccion WHERE id_batch ~ '-(97|98|99)$';` (borra también sus alarmas).

**PR-08 (manual):** con `python pruebas/rendimiento.py pr04` corriendo, detén MariaDB (Servicios de Windows → MariaDB → Detener), espera ~20 s y vuelve a iniciarla.
Debes ver respuestas 503 mientras está caída (`evidencias/PR-04_failures.csv`) y que luego vuelve a responder 201 sin reiniciar Django. Anota el resultado.

Por cada escenario se guardan `PR-0X_stats.csv`, `_stats_history.csv`, `_failures.csv`, un informe `PR-0X.html` y `PR-0X_RESULTADO.txt` con el veredicto.

**Cosas a tener en cuenta**
- **Límite de tasa:** la API acepta 120 solicitudes por minuto por dispositivo (`API_LIMITE_POR_MIN`). Los escenarios caben de sobra, pero por eso `todos` espera 65 s entre uno y otro. Si ves `HTTP 429`, espera un minuto.
- **El login es lento a propósito** (Django cifra las claves con PBKDF2). Con muchos navegadores entrando a la vez se ven tiempos altos en `POST /login/`; no es parte de los criterios, que miden la API y el dashboard.
- **SQLite no sirve para estas pruebas:** con varias escrituras simultáneas puede dar `database is locked`. Usa MariaDB.

## 3. Qué poner en el informe

- La captura o el texto de `evidencias/RESUMEN.txt` y de la salida de las 60 pruebas.
- Para cada PR: los números de `PR-0X_RESULTADO.txt` (solicitudes, % de errores, mediana, p95, p99) y el veredicto.
- El punto de degradación de PR-05 y la latencia de PR-06.
- Si algo falla: el defecto, su causa y la corrección (como el D-04 del límite de tasa), no se oculta.
- Separa lo **ejecutado** de lo **planificado** en el registro: `pruebas/REGISTRO_PRUEBAS.md`.
