"""PR-05: 5 simuladores fijos + navegadores que suben de 5 en 5 cada 30 s hasta MAX_NAV (por defecto 100)."""
import os

from locust import LoadTestShape

from locustfile import NavegadorUser, Simulador5  # noqa: F401

PASO = int(os.environ.get("AZA_PASO_NAV", "5"))
SEGUNDOS = int(os.environ.get("AZA_PASO_SEG", "30"))
MAX_NAV = int(os.environ.get("AZA_MAX_NAV", "100"))
SIMS = 5


class Rampa(LoadTestShape):
    def tick(self):
        t = self.get_run_time()
        escalon = int(t // SEGUNDOS) + 1
        navegadores = min(MAX_NAV, escalon * PASO)
        if t > (MAX_NAV // PASO) * SEGUNDOS + SEGUNDOS:
            return None
        return (SIMS + navegadores, 10, [Simulador5, NavegadorUser])
