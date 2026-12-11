"""PR-06: latencia de extremo a extremo (envío por la API -> aparece en /api/historico/).

  python pruebas/latencia.py --url http://127.0.0.1:8000 --n 30
Requiere API_TOKEN_SIMULADOR. Criterio: p95 <= 4 s (2 ciclos del dashboard)."""
import argparse
import csv
import os
import re
import statistics
import sys
import time

import requests


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--n", type=int, default=30)
    p.add_argument("--lote", default=(os.environ.get("AZA_LOTES", "").split(",") or [""])[0])
    p.add_argument("--usuario", default=os.environ.get("AZA_USUARIO", "operador1"))
    p.add_argument("--clave", default=os.environ.get("AZA_CLAVE", "Demo-AZA-2026!"))
    p.add_argument("--salida", default="evidencias/PR-06_latencia.csv")
    a = p.parse_args()
    token = os.environ.get("API_TOKEN_SIMULADOR")
    if not token:
        sys.exit("Defina API_TOKEN_SIMULADOR")
    s = requests.Session()
    r = s.get(a.url + "/login/", timeout=10)
    csrf = re.search(r'csrfmiddlewaretoken" value="([^"]+)"', r.text).group(1)
    r = s.post(a.url + "/login/", data={"username": a.usuario, "password": a.clave, "csrfmiddlewaretoken": csrf},
               headers={"Referer": a.url + "/login/"}, timeout=10)
    if "sessionid" not in s.cookies:
        sys.exit("No se pudo iniciar sesión")
    medidas = []
    for i in range(a.n):
        t0 = time.perf_counter()
        r = requests.post(a.url + "/api/inspeccion/", timeout=10, headers={"Authorization": "Bearer " + token},
                          json={"id_lote": a.lote, "id_batch": "97", "angulo": 15.0,   # 97 = código reservado a la prueba de latencia
                                "datos_simulador_json": {"fps": 1660, "num_fotos": 130}})
        if r.status_code != 201:
            print(f"[{i}] fallo HTTP {r.status_code}")
            continue
        nuevo_id = r.json()["id"]                  # los códigos de batch se repiten (XX tiene 2 dígitos): se identifica por id
        visible = None
        while time.perf_counter() - t0 < 10:
            d = s.get(a.url + "/api/historico/", timeout=10)
            if d.status_code == 200 and any(x["id"] == nuevo_id for x in d.json()["inspecciones"]):
                visible = time.perf_counter() - t0
                break
            time.sleep(0.1)
        medidas.append(visible)
        print(f"[{i}] visible en {visible:.3f} s" if visible else f"[{i}] NO apareció en 10 s")
        time.sleep(0.5)
    ok = sorted(m for m in medidas if m is not None)
    os.makedirs(os.path.dirname(a.salida), exist_ok=True)
    with open(a.salida, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["envio", "segundos_hasta_visible"])
        for i, m in enumerate(medidas): w.writerow([i, "" if m is None else f"{m:.4f}"])
    if not ok:
        sys.exit("Sin mediciones válidas")
    p95 = ok[min(len(ok) - 1, int(len(ok) * 0.95))]
    print(f"\nPR-06  n={len(ok)}/{a.n}  mediana={statistics.median(ok):.3f}s  p95={p95:.3f}s  máx={ok[-1]:.3f}s")
    print("RESULTADO:", "APROBADO" if p95 <= 4 and len(ok) == a.n else "FALLIDO", "(criterio: p95 <= 4 s y 0 pérdidas)")


if __name__ == "__main__":
    main()
