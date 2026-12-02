"""Escenarios de carga de Aceros AZA (PR-01 a PR-08). Ver pruebas/README_pruebas.md.

Variables de entorno:  API_TOKEN_SIMULADOR (obligatoria), AZA_USUARIO, AZA_CLAVE, AZA_LOTES, AZA_INTERVALO
"""
import os
import random
import threading

import gevent
from locust import HttpUser, constant, task

TOKEN = os.environ.get("API_TOKEN_SIMULADOR", "")
USUARIO = os.environ.get("AZA_USUARIO", "operador1")
CLAVE = os.environ.get("AZA_CLAVE", "Demo-AZA-2026!")
LOTES = [x.strip() for x in os.environ.get("AZA_LOTES", "L-2026-001,L-2026-002").split(",") if x.strip()]
INTERVALO = float(os.environ.get("AZA_INTERVALO", "4"))


# El código de batch es "<lote>-XX" (XX = 2 dígitos). El tráfico de prueba usa códigos reservados para poder
# identificarlo y contarlo en la base:  99 = carga normal, 98 = ráfaga (PR-03), 97 = latencia (PR-06).
CODIGO_CARGA, CODIGO_RAFAGA = "99", "98"


def _medicion(codigo=CODIGO_CARGA):
    angulo = min(360.0, max(0.0, round(random.gauss(15, 4.5), 2)))   # nosec B311 (datos simulados)
    return {
        "id_lote": random.choice(LOTES),                               # nosec B311
        "id_batch": codigo,                                            # el servidor arma "<lote>-XX"
        "angulo": angulo,
        "datos_simulador_json": {"fps": 1660, "num_fotos": 130, "temperatura_c": 950.0},
    }


class SimuladorUser(HttpUser):
    """PR-01: un simulador que envía una medición cada 4 s."""
    wait_time = constant(INTERVALO)

    @task
    def enviar(self):
        with self.client.post("/api/inspeccion/", json=_medicion(), name="POST /api/inspeccion/",
                              headers={"Authorization": "Bearer " + TOKEN}, catch_response=True) as r:
            if r.status_code != 201:
                r.failure(f"HTTP {r.status_code}")


class NavegadorUser(HttpUser):
    """PR-02: un navegador con el dashboard abierto (consulta cada 2 s, igual que el JavaScript real)."""
    wait_time = constant(2)

    def on_start(self):
        self.ultimo_id, self.pendientes = 0, -1
        self.client.get("/login/", name="GET /login/")
        csrf = self.client.cookies.get("csrftoken", "")
        r = self.client.post("/login/", data={"username": USUARIO, "password": CLAVE, "csrfmiddlewaretoken": csrf},
                             headers={"Referer": self.host + "/login/"}, name="POST /login/", allow_redirects=False)
        if r.status_code not in (302, 200) or "sessionid" not in self.client.cookies:
            raise RuntimeError(f"No se pudo iniciar sesión como {USUARIO} (HTTP {r.status_code})")

    @task
    def refrescar(self):
        with self.client.get(f"/api/historico/?desde_id={self.ultimo_id}&pend={self.pendientes}",
                             name="GET /api/historico/", catch_response=True) as r:
            if r.status_code == 200:
                d = r.json()
                self.ultimo_id, self.pendientes = d["ultimo_id"], d["alarmas_pendientes"]
            elif r.status_code != 204:
                r.failure(f"HTTP {r.status_code}")


class Simulador5(SimuladorUser):
    """PR-04 / PR-07: exactamente 5 simuladores."""
    fixed_count = 5


class Navegador10(NavegadorUser):
    """PR-04 / PR-07: exactamente 10 navegadores."""
    fixed_count = 10


_lock, _enviados, _hechos = threading.Lock(), [0], [0]
RAFAGA_TOTAL = int(os.environ.get("AZA_RAFAGA", "100"))


class RafagaUser(HttpUser):
    """PR-03: ráfaga de RAFAGA_TOTAL mediciones sin pausa (5 clientes en paralelo). Se detiene sola
    cuando TODAS las solicitudes enviadas ya recibieron respuesta."""
    def wait_time(self):
        # Método (no asignación de instancia): Locust lo invoca como self.wait_time().
        # Antes se reasignaba `self.wait_time = constant(1)` y fallaba con
        # "missing 1 required positional argument: 'instance'" (error registrado en PR-03_exceptions.csv).
        return 1 if _enviados[0] >= RAFAGA_TOTAL else 0

    @task
    def enviar(self):
        with _lock:
            if _enviados[0] >= RAFAGA_TOTAL:
                return                             # ya no se envía más; solo se espera el cierre
            _enviados[0] += 1
        try:
            with self.client.post("/api/inspeccion/", json=_medicion(CODIGO_RAFAGA), name="POST /api/inspeccion/ (ráfaga)",
                                  headers={"Authorization": "Bearer " + TOKEN}, catch_response=True) as r:
                if r.status_code != 201:
                    r.failure(f"HTTP {r.status_code}")
        finally:
            with _lock:
                _hechos[0] += 1
                terminado = _hechos[0] >= RAFAGA_TOTAL
            if terminado:
                gevent.sleep(3)                    # deja que Locust vuelque el último CSV antes de cerrar
                self.environment.runner.quit()
