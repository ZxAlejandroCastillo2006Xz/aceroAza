"""Ejecuta todas las verificaciones y guarda la salida como evidencia en evidencias/.

  python pruebas/verificar.py            (desde la carpeta que contiene manage.py)
Genera: 01_pruebas_automaticas.txt, 02_check_deploy.txt, 03_bandit.txt, 04_pip_audit.txt, 05_migraciones.txt y RESUMEN.txt"""
import datetime
import os
import re
import secrets
import subprocess
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVID = os.path.join(RAIZ, "evidencias")


def correr(args, archivo, env=None):
    e = dict(os.environ); e.update(env or {})
    r = subprocess.run(args, cwd=RAIZ, env=e, capture_output=True, text=True, encoding="utf-8", errors="replace")
    salida = f"$ {' '.join(args)}\n(código de salida: {r.returncode})\n\n{r.stdout}\n{r.stderr}"
    with open(os.path.join(EVID, archivo), "w", encoding="utf-8") as f:
        f.write(salida)
    return r.returncode, r.stdout + r.stderr


def main():
    os.makedirs(EVID, exist_ok=True)
    py = sys.executable
    res = [f"VERIFICACIONES — {datetime.datetime.now():%d/%m/%Y %H:%M:%S}", ""]

    _, motor = correr([py, "-c", "import os;os.environ.setdefault('DJANGO_SETTINGS_MODULE','aza_monitor.settings');"
                       "import django;from django.conf import settings;print(settings.DATABASES['default']['ENGINE'])"],
                      "00_motor_bd.txt")
    motor = motor.strip().splitlines()[-1] if motor.strip() else "?"
    res.append(f"Motor de base de datos usado: {motor}")
    if "sqlite" in motor:
        res.append("  AVISO: las pruebas corrieron sobre SQLite. Para el informe, ejecútelas con DB_ENGINE=postgres en el .env (Neon/RDS).")

    codigo, out = correr([py, "manage.py", "test", "-v", "2"], "01_pruebas_automaticas.txt")
    m = re.search(r"Ran (\d+) tests? in ([\d.]+)s", out)
    estado = "OK" if re.search(r"^OK", out, re.M) else "FALLÓ"
    res.append(f"1. Pruebas automáticas: {m.group(0) if m else 'sin resumen'} -> {estado}")
    if estado != "OK":
        res.append("   Revise evidencias/01_pruebas_automaticas.txt (en PostgreSQL, Django crea una base temporal test_<nombre>: "
                   "el usuario necesita permiso CREATEDB; en Neon, el rol neondb_owner ya lo tiene)")

    codigo, out = correr([py, "manage.py", "check", "--deploy"], "02_check_deploy.txt",
                         {"DEBUG": "0", "SECRET_KEY": secrets.token_urlsafe(60), "ALLOWED_HOSTS": "localhost"})
    avisos = re.findall(r"\(security\.(W\d+)\)", out)
    if "no issues" in out:
        detalle = "sin problemas"
    else:
        detalle = "avisos: " + ", ".join(avisos)
        if avisos == ["W021"]:
            detalle += "  (W021 = HSTS preload: se deja apagado a propósito; no es un error)"
    res.append(f"2. check --deploy (DEBUG=0): {detalle}")

    codigo, out = correr([py, "-m", "bandit", "-q", "-r", "trefilado", "aza_monitor", "simulador",
                          "-x", "trefilado/tests.py,trefilado/migrations,aza_monitor/tests.py"], "03_bandit.txt")
    if "No module named bandit" in out:
        res.append("3. bandit: no instalado (pip install bandit)")
    else:
        issues = re.findall(r"Issue: \[(B\d+)", out)
        res.append(f"3. bandit: {len(issues)} hallazgo(s) {sorted(set(issues)) if issues else ''}")

    codigo, out = correr([py, "-m", "pip_audit", "-r", "requirements.txt"], "04_pip_audit.txt")
    if "No module named pip_audit" in out:
        res.append("4. pip-audit: no instalado (pip install pip-audit)")
    elif "No known vulnerabilities found" in out:
        res.append("4. pip-audit: sin vulnerabilidades conocidas")
    else:
        res.append("4. pip-audit: revisar evidencias/04_pip_audit.txt (puede requerir internet)")

    correr([py, "manage.py", "showmigrations", "trefilado"], "05_migraciones.txt")
    res.append("5. Migraciones: ver evidencias/05_migraciones.txt")
    texto = "\n".join(res)
    with open(os.path.join(EVID, "RESUMEN.txt"), "w", encoding="utf-8") as f:
        f.write(texto + "\n")
    print(texto + f"\n\nEvidencias guardadas en: {EVID}")


if __name__ == "__main__":
    main()
