"""Simulador de la cámara de planta: envía una medición cada N segundos a la API.

Uso:
  set API_TOKEN_SIMULADOR=<token igual al del servidor>
  python simulador/simulador_final.py --url http://127.0.0.1:8000 --intervalo 4
Con HTTPS y CA propia:  --ca ruta/ca.pem   (nunca desactive la verificación del certificado)
"""
import argparse
import base64
import io
import math
import os
import random
import sys
import time
from datetime import datetime

import requests

try:                                   # Pillow es opcional: sin él se envía la medición sin captura
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except ImportError:                    # pragma: no cover
    Image = None


def _angulo(prob_aprobado, lim_min, lim_max):
    """Angulo simulado: con probabilidad prob_aprobado cae dentro de los limites de la receta; si no, fuera."""
    if random.random() < prob_aprobado:  # nosec B311 (datos simulados)
        return round(random.uniform(lim_min + 0.3, lim_max - 0.3), 2)  # nosec B311
    if random.random() < 0.5 and lim_min - 0.3 > 0:  # nosec B311
        return round(random.uniform(max(0.0, lim_min - 8), lim_min - 0.3), 2)  # nosec B311
    return round(random.uniform(lim_max + 0.3, lim_max + 8), 2)  # nosec B311


def generar_captura(angulo, codigo, ancho=640, alto=480):
    """Imagen simulada de la cámara de alta velocidad: cabeza del alambrón incandescente saliendo con el ángulo medido,
    con la anotación que agregaría el análisis de IA (línea de referencia, arco y valor). Devuelve JPEG en base64."""
    if Image is None:
        return None
    img = Image.new("RGB", (ancho, alto), (14, 16, 20))
    d = ImageDraw.Draw(img)
    for y in range(alto):                                   # fondo con leve degradado (nave de laminación)
        g = 14 + int(18 * y / alto)
        d.line([(0, y), (ancho, y)], fill=(g, g + 2, g + 6))
    for k in range(0, ancho, 48):                           # rodillos de la banda transportadora
        d.ellipse([k, alto - 70, k + 34, alto - 36], outline=(70, 76, 88), width=3)
    d.rectangle([0, alto - 40, ancho, alto], fill=(36, 40, 48))
    x0, y0 = 110, alto - 120                                # punto de salida del formador de espiras
    largo = 330
    rad = math.radians(angulo)
    x1, y1 = x0 + largo * math.cos(rad), y0 - largo * math.sin(rad)
    brillo = Image.new("RGB", (ancho, alto), (0, 0, 0))
    db = ImageDraw.Draw(brillo)
    db.line([(x0, y0), (x1, y1)], fill=(255, 120, 20), width=22)
    brillo = brillo.filter(ImageFilter.GaussianBlur(10))    # resplandor del acero a ~1000 °C
    img = Image.blend(img, brillo, 0.55)
    d = ImageDraw.Draw(img)
    d.line([(x0, y0), (x1, y1)], fill=(255, 196, 90), width=7)
    d.ellipse([x1 - 9, y1 - 9, x1 + 9, y1 + 9], fill=(255, 230, 160))
    for r in (40, 58, 76):                                  # espiras ya formadas detrás de la cabeza
        d.arc([x0 - r - 60, y0 - r // 2, x0 + r - 60, y0 + r // 2], 0, 360, fill=(150, 70, 30), width=3)
    # anotación del análisis (IA)
    d.line([(x0, y0), (x0 + 220, y0)], fill=(96, 165, 250), width=2)
    d.arc([x0 - 90, y0 - 90, x0 + 90, y0 + 90], -angulo, 0, fill=(96, 165, 250), width=2)
    try:
        grande, chica = ImageFont.load_default(size=26), ImageFont.load_default(size=14)
    except TypeError:                                       # Pillow < 10.1: fuente de mapa de bits
        grande = chica = ImageFont.load_default()
    d.text((x0 + 100, y0 - 40), f"{angulo:.1f}°", fill=(191, 219, 254), font=grande)
    d.rectangle([0, 0, ancho, 28], fill=(0, 0, 0))
    d.text((8, 6), f"CAM-01 · 1660 fps · {codigo} · {datetime.now():%Y-%m-%d %H:%M:%S}", fill=(200, 205, 214), font=chica)
    salida = io.BytesIO()
    img.save(salida, "JPEG", quality=78)
    return base64.b64encode(salida.getvalue()).decode("ascii")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--intervalo", type=float, default=4.0)
    p.add_argument("--lotes", default=os.environ.get("AZA_LOTES", ""),
                   help="códigos de lote separados por coma (por defecto, la variable AZA_LOTES que imprime crear_demo)")
    p.add_argument("--ca", default=None, help="certificado de la CA (HTTPS)")
    p.add_argument("--n", type=int, default=0, help="cantidad de envíos (0 = infinito)")
    p.add_argument("--aprobado", type=float, default=0.5, help="probabilidad de medicion dentro de limites (0.5 = mitad y mitad)")
    p.add_argument("--min", dest="lim_min", type=float, default=10.0, help="limite minimo de la receta")
    p.add_argument("--max", dest="lim_max", type=float, default=20.0, help="limite maximo de la receta")
    p.add_argument("--sin-captura", action="store_true", help="no enviar la imagen del alambrón")
    a = p.parse_args()

    token = os.environ.get("API_TOKEN_SIMULADOR")
    if not token:
        sys.exit("Defina la variable de entorno API_TOKEN_SIMULADOR")
    lotes = [x.strip() for x in a.lotes.split(",") if x.strip()]
    if not lotes:
        sys.exit("Indique los lotes con --lotes o la variable AZA_LOTES (los imprime: python manage.py crear_demo)")
    endpoint = a.url.rstrip("/") + "/api/inspeccion/"
    n = 0
    while a.n == 0 or n < a.n:
        n += 1
        angulo = _angulo(a.aprobado, a.lim_min, a.lim_max)
        lote = random.choice(lotes)  # nosec B311 (datos simulados)
        cuerpo = {
            "id_lote": lote,
            "id_batch": f"{n % 100:02d}",   # número de batch XX; el servidor arma el código completo
            "angulo": max(0.0, angulo),
            "datos_simulador_json": {"fps": 1660, "num_fotos": 130,
                                     "temperatura_c": round(random.uniform(850, 1050), 1)},  # nosec B311,
        }
        if not a.sin_captura:
            captura = generar_captura(cuerpo["angulo"], f"{lote}-B{n % 100:02d}")
            if captura:
                cuerpo["captura_b64"] = captura
        try:
            r = requests.post(endpoint, json=cuerpo, timeout=20,
                              headers={"Authorization": "Bearer " + token},
                              verify=a.ca if a.ca else True)
            print(f"[{n}] {cuerpo['id_lote']} {cuerpo['angulo']}° -> HTTP {r.status_code} {r.text[:120]}")
        except requests.RequestException as e:
            print(f"[{n}] error de red: {e}")
        time.sleep(a.intervalo)


if __name__ == "__main__":
    main()
