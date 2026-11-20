"""Simulador de la cámara de planta: envía una medición cada N segundos a la API.

Uso:
  set API_TOKEN_SIMULADOR=<token igual al del servidor>
  python simulador/simulador_final.py --url http://127.0.0.1:8000 --intervalo 4
Con HTTPS y CA propia:  --ca ruta/ca.pem   (nunca desactive la verificación del certificado)
"""
import argparse
import os
import random
import sys
import time

import requests


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--intervalo", type=float, default=4.0)
    p.add_argument("--lotes", default="L-2026-001,L-2026-002", help="lotes válidos separados por coma")
    p.add_argument("--ca", default=None, help="certificado de la CA (HTTPS)")
    p.add_argument("--n", type=int, default=0, help="cantidad de envíos (0 = infinito)")
    a = p.parse_args()

    token = os.environ.get("API_TOKEN_SIMULADOR")
    if not token:
        sys.exit("Defina la variable de entorno API_TOKEN_SIMULADOR")
    lotes = [x.strip() for x in a.lotes.split(",") if x.strip()]
    endpoint = a.url.rstrip("/") + "/api/inspeccion/"
    n = 0
    while a.n == 0 or n < a.n:
        n += 1
        angulo = round(random.gauss(15, 4.5), 2)  # nosec B311 (datos simulados)    # ~ 1 de cada 4 cae fuera de 10–20
        cuerpo = {
            "id_lote": random.choice(lotes),  # nosec B311 (datos simulados)
            "id_batch": f"{n % 100:02d}",   # código extra XX; el servidor arma "<lote>-XX"
            "angulo": max(0.0, angulo),
            "datos_simulador_json": {"fps": 1660, "num_fotos": 130,
                                     "temperatura_c": round(random.uniform(850, 1050), 1)},  # nosec B311,
        }
        try:
            r = requests.post(endpoint, json=cuerpo, timeout=5,
                              headers={"Authorization": "Bearer " + token},
                              verify=a.ca if a.ca else True)
            print(f"[{n}] {cuerpo['id_lote']} {cuerpo['angulo']}° -> HTTP {r.status_code} {r.text[:80]}")
        except requests.RequestException as e:
            print(f"[{n}] error de red: {e}")
        time.sleep(a.intervalo)


if __name__ == "__main__":
    main()
