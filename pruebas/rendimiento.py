"""Ejecuta los escenarios de carga con Locust, guarda las evidencias en evidencias/ y evalúa los criterios.

  python pruebas/rendimiento.py pr01            # un escenario
  python pruebas/rendimiento.py todos           # PR-01..PR-05 en secuencia (con pausas para no chocar con el límite de tasa)
  python pruebas/rendimiento.py pr02 --rapido   # versión corta, solo para ensayar los comandos
Requiere:  pip install locust   y la variable de entorno API_TOKEN_SIMULADOR. El servidor debe estar corriendo (STAGING)."""
import argparse
import csv
import os
import subprocess
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
EVID = os.path.join(os.path.dirname(AQUI), "evidencias")

# id: (descripción, archivo, clases, usuarios, tasa_arranque, duración, duración_rápida)
ESCENARIOS = {
    "pr01": ("PR-01 Envío periódico de un simulador", "locustfile.py", ["SimuladorUser"], 1, 1, "5m", "20s"),
    "pr02": ("PR-02 Consulta simultánea del dashboard (20 navegadores)", "locustfile.py", ["NavegadorUser"], 20, 5, "2m", "20s"),
    "pr03": ("PR-03 Ráfaga de 100 mediciones (5 clientes)", "locustfile.py", ["RafagaUser"], 5, 5, "2m", "1m"),
    "pr04": ("PR-04 Carga mixta (5 simuladores + 10 navegadores)", "locustfile.py", ["Simulador5", "Navegador10"], 15, 5, "5m", "20s"),
    "pr05": ("PR-05 Escalonada hasta el punto de degradación", "locustfile_rampa.py", [], 0, 0, None, None),
    "pr07": ("PR-07 Estabilidad prolongada (30 min)", "locustfile.py", ["Simulador5", "Navegador10"], 15, 5, "30m", "30s"),
}
# criterio: (nombre de fila de Locust que se evalúa, p95 máximo en ms)
CRITERIOS = {"pr01": ("POST /api/inspeccion/", 500), "pr02": ("GET /api/historico/", 1000),
             "pr03": ("POST /api/inspeccion/ (ráfaga)", 1000), "pr04": ("GET /api/historico/", 1000),
             "pr07": ("GET /api/historico/", 1000)}


def evaluar(clave):
    base = os.path.join(EVID, clave.upper().replace("PR", "PR-"))
    fila_agg, filas = None, {}
    with open(base + "_stats.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            filas[r["Name"]] = r
    agg = filas.get("Aggregated")
    out = [f"== {ESCENARIOS[clave][0]} =="]
    total, fallos = int(agg["Request Count"]), int(agg["Failure Count"])
    out.append(f"Solicitudes: {total}   Fallos: {fallos} ({100 * fallos / max(total, 1):.2f} %)   Req/s: {float(agg['Requests/s']):.2f}")
    for nombre, r in filas.items():
        if nombre != "Aggregated":
            out.append(f"  {nombre}: mediana {r['50%']} ms | p95 {r['95%']} ms | p99 {r['99%']} ms | máx {r['Max Response Time']} ms")
    ok = fallos == 0
    if clave in CRITERIOS:
        nombre, limite = CRITERIOS[clave]
        p95 = float(filas[nombre]["95%"]) if nombre in filas else float("inf")
        ok = ok and p95 <= limite
        out.append(f"Criterio: 0 % de errores y p95 de «{nombre}» <= {limite} ms (obtenido: {p95:.0f} ms)")
    if clave == "pr03":
        ok = ok and total == 100
        out.append(f"Criterio adicional: exactamente 100 solicitudes enviadas (obtenido: {total}). "
                   "Verifique en la BD:  SELECT COUNT(*) FROM trefilado_inspeccion WHERE id_batch LIKE '%-98';")
    if clave == "pr05":
        out.append(punto_degradacion(base))
        ok = None
    if clave == "pr07":
        out.append("Revise además, a mano, que la memoria y las conexiones de PostgreSQL no crezcan sostenidamente.")
    out.append("RESULTADO: " + ("INFORMATIVO (ver punto de degradación)" if ok is None else "APROBADO" if ok else "FALLIDO"))
    return "\n".join(out)


def punto_degradacion(base):
    """Primer instante en que la API o el dashboard superan p95 > 1 s o producen errores (el login se excluye)."""
    mirar = ("GET /api/historico/", "POST /api/inspeccion/")
    try:
        with open(base + "_stats_history.csv", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["Name"] not in mirar or not r["User Count"] or r["95%"] in ("", "N/A"):
                    continue
                if float(r["95%"]) > 1000 or float(r["Failures/s"] or 0) > 0:
                    return (f"Punto de degradación: con {r['User Count']} usuarios ({r['Name']}: p95 {r['95%']} ms, "
                            f"fallos/s {r['Failures/s']})")
    except FileNotFoundError:
        return "No se encontró el historial de la corrida."
    return "No se alcanzó degradación (p95 <= 1 s y 0 errores en la API y el dashboard) hasta el máximo de la rampa."


def ejecutar(clave, host, rapido):
    desc, archivo, clases, usuarios, tasa, dur, dur_rapida = ESCENARIOS[clave]
    os.makedirs(EVID, exist_ok=True)
    prefijo = os.path.join(EVID, clave.upper().replace("PR", "PR-"))
    cmd = [sys.executable, "-m", "locust", "-f", os.path.join(AQUI, archivo), "--headless", "--host", host,
           "--csv", prefijo, "--csv-full-history", "--html", prefijo + ".html"]
    if clave == "pr05":
        if rapido:
            os.environ.update(AZA_PASO_SEG="3", AZA_MAX_NAV="15")
    else:
        cmd += ["-u", str(usuarios), "-r", str(tasa), "-t", dur_rapida if rapido else dur] + clases
    print(f"\n>>> {desc}{'  [ENSAYO RÁPIDO]' if rapido else ''}\n    {' '.join(cmd[2:6])} ...", flush=True)
    subprocess.run(cmd, cwd=AQUI, check=False)
    informe = evaluar(clave)
    print("\n" + informe)
    with open(prefijo + "_RESULTADO.txt", "w", encoding="utf-8") as f:
        f.write(informe + "\n")
    return informe


def main():
    p = argparse.ArgumentParser()
    p.add_argument("escenario", choices=list(ESCENARIOS) + ["todos"])
    p.add_argument("--host", default="http://127.0.0.1:8000")
    p.add_argument("--rapido", action="store_true", help="duraciones cortas, solo para ensayar")
    a = p.parse_args()
    if not os.environ.get("API_TOKEN_SIMULADOR"):
        sys.exit("Defina la variable de entorno API_TOKEN_SIMULADOR")
    lista = ["pr01", "pr02", "pr03", "pr04", "pr05"] if a.escenario == "todos" else [a.escenario]
    for i, c in enumerate(lista):
        if i:       # el límite de tasa de la API cuenta por minuto: se espera a que se reinicie
            print("Pausa para que se reinicien los contadores de la API...", flush=True)
            time.sleep(5 if a.rapido else 65)
        ejecutar(c, a.host, a.rapido)
    print(f"\nEvidencias guardadas en: {EVID}")


if __name__ == "__main__":
    main()
