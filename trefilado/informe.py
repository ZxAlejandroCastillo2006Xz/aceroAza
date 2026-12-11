"""Informe de gestión: indicadores para decidir y proyección de tendencia (HU05, HU07, RF06, RF08).

Todo se calcula con agregaciones en la base de datos (una consulta por tabla del informe), de modo que
funciona igual con SQLite local o PostgreSQL en AWS RDS.

Definiciones (se muestran también en el informe):
  * tasa de éxito  = aprobados / (aprobados + rechazados)   -> los "sin receta" no se pueden evaluar
  * tasa de error  = rechazados / (aprobados + rechazados)
  * batch          = una inspección (un disparo de la cámara)
"""
import math
from datetime import date, datetime, time, timedelta

from django.db.models import Avg, Count, Max, Min, Q, StdDev
from django.db.models.functions import ExtractHour, TruncDate
from django.utils import timezone

from .models import AccionOperador, AcuseAlarma, Alarma, Estado, Inspeccion, SolicitudMantenimiento, Turno


# Criterios de las alertas (ajustables). Con pocos datos no se emiten conclusiones.
MIN_BATCHES = 5            # mínimo de batches evaluados para comparar operadores, turnos o recetas
UMBRAL_RECHAZO = 10.0      # % de rechazo considerado alto
UMBRAL_DIF_PP = 5.0        # diferencia (puntos porcentuales) que se considera relevante
DIAS_PROYECCION = 7
MIN_DIAS_PROYECCION = 5    # días con datos necesarios para proyectar
MINUTOS_ATENCION_ALTO = 15
PENDIENTE_ESTABLE = 0.005  # °/día: por debajo, el ángulo medio se considera estable
SIN_OPERADOR = "Sin operador asignado"
SIN_RECETA = "Sin receta asignada"

TURNOS = (("Mañana (06–14 h)", 6, 14), ("Tarde (14–22 h)", 14, 22), ("Noche (22–06 h)", 22, 6))


# ------------------------------------------------------------------ utilidades
def _pct(a, b):
    return round(100.0 * a / b, 1) if b else None


def _agregados():
    return dict(
        total=Count("id"),
        aprobados=Count("id", filter=Q(estado=Estado.APROBADO)),
        rechazados=Count("id", filter=Q(estado=Estado.RECHAZADO)),
        sin_receta=Count("id", filter=Q(estado=Estado.SIN_RECETA)),
    )


def _completar(d):
    """Agrega evaluados y tasas a una fila agregada."""
    d["evaluados"] = d["aprobados"] + d["rechazados"]
    d["tasa_exito"] = _pct(d["aprobados"], d["evaluados"])
    d["tasa_error"] = _pct(d["rechazados"], d["evaluados"])
    d["barra_exito"] = int(round((d["tasa_exito"] or 0) * 1.2))      # ancho (px) de la barra SVG
    d["barra_error"] = int(round((d["tasa_error"] or 0) * 1.2))
    return d


def _limites_dia(d):
    zona = timezone.get_current_timezone()
    return (timezone.make_aware(datetime.combine(d, time.min), zona),
            timezone.make_aware(datetime.combine(d + timedelta(days=1), time.min), zona))


def _regresion(puntos):
    """Recta de mínimos cuadrados y = a + b·x. Devuelve (a, b, r2) o None si no hay variación en x."""
    n = len(puntos)
    if n < 2:
        return None
    mx = sum(x for x, _ in puntos) / n
    my = sum(y for _, y in puntos) / n
    sxx = sum((x - mx) ** 2 for x, _ in puntos)
    if sxx == 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in puntos) / sxx
    a = my - b * mx
    sst = sum((y - my) ** 2 for _, y in puntos)
    r2 = 1 - sum((y - (a + b * x)) ** 2 for x, y in puntos) / sst if sst else 0.0
    return a, b, r2


# ------------------------------------------------------------------ trabajadores
def trabajadores():
    """Usuarios que pueden aparecer como operador de un batch: los del grupo Operador y cualquiera que
    ya tenga inspecciones (incluye extrabajadores desactivados, para poder comparar períodos antiguos)."""
    from django.contrib.auth import get_user_model
    return (get_user_model().objects.filter(Q(groups__name="Operador") | Q(inspecciones__isnull=False))
            .distinct().order_by("first_name", "last_name", "username"))


# ------------------------------------------------------------------ periodo
def resolver_periodo(get):
    """Interpreta ?dias=7|30|90|todo o ?desde=&hasta= . Devuelve (desde, hasta, aviso, seleccion) con fechas inclusivas."""
    hoy = timezone.localdate()
    aviso = ""
    desde_txt, hasta_txt = get.get("desde", ""), get.get("hasta", "")
    if desde_txt or hasta_txt:
        try:
            desde = date.fromisoformat(desde_txt) if desde_txt else None
            hasta = date.fromisoformat(hasta_txt) if hasta_txt else hoy
            if desde is None:
                desde = hasta - timedelta(days=29)
            if desde > hasta:
                desde, hasta = hasta, desde
                aviso = "Las fechas estaban invertidas: se intercambiaron."
            return desde, hasta, aviso, "rango"
        except ValueError:
            aviso = "Fecha inválida: se muestra el período por defecto."
    sel = get.get("dias", "30")
    if sel not in ("7", "30", "90", "todo"):
        sel = "30"
    primera = Inspeccion.objects.aggregate(m=Min("fecha_hora"))["m"]
    if sel == "todo":
        return (timezone.localdate(primera) if primera else hoy), hoy, aviso, "todo"
    desde = hoy - timedelta(days=int(sel) - 1)
    ini, _ = _limites_dia(desde)
    if primera and not Inspeccion.objects.filter(fecha_hora__gte=ini).exists():
        # sin datos recientes pero sí históricos: mostrar todo el historial en vez de un informe vacío
        return timezone.localdate(primera), hoy, "No hay inspecciones en el período pedido: se muestra todo el historial.", "todo"
    return desde, hoy, aviso, sel


# ------------------------------------------------------------------ informe
def construir_informe(desde, hasta):
    ini, _ = _limites_dia(desde)
    _, fin = _limites_dia(hasta)
    dias = (hasta - desde).days + 1
    qs = Inspeccion.objects.filter(fecha_hora__gte=ini, fecha_hora__lt=fin)

    resumen = _completar(qs.aggregate(**_agregados()))
    informe = {"desde": desde, "hasta": hasta, "dias": dias, "resumen": resumen, "generado": timezone.localtime()}
    if resumen["total"] == 0:
        informe.update(vacio=True, recomendaciones=[], operadores=[], turnos=[], recetas=[], lotes=[], serie=[],
                       causas=[], correctivas={}, mantencion={}, turnos_n=0,
                       proyeccion={"disponible": False, "motivo": "No hay inspecciones en el período."}, deriva=[],
                       mejor=None, peor=None, alarmas={}, anterior=None, grafico=None)
        return informe
    informe["vacio"] = False

    # período anterior de igual duración (para saber si mejora o empeora)
    ini_prev, fin_prev = _limites_dia(desde - timedelta(days=dias))[0], ini
    prev = _completar(Inspeccion.objects.filter(fecha_hora__gte=ini_prev, fecha_hora__lt=fin_prev).aggregate(**_agregados()))
    informe["anterior"] = prev if prev["total"] else None
    if prev["total"] and prev["tasa_error"] is not None and resumen["tasa_error"] is not None:
        informe["variacion_error_pp"] = round(resumen["tasa_error"] - prev["tasa_error"], 1)
        informe["variacion_batches"] = resumen["total"] - prev["total"]

    # --- por trabajador (operador)
    acciones = {}
    for r in AccionOperador.objects.filter(fecha__gte=ini, fecha__lt=fin).values("operador__username", "accion").annotate(n=Count("id")):
        acciones.setdefault(r["operador__username"] or SIN_OPERADOR, {})[r["accion"]] = r["n"]
    operadores = []
    for r in qs.values("operador__username", "operador__first_name", "operador__last_name").annotate(**_agregados()):
        username = r.pop("operador__username")
        nombre_p, apellido_p = r.pop("operador__first_name") or "", r.pop("operador__last_name") or ""
        usuario = username or SIN_OPERADOR
        r["usuario"] = usuario
        r["nombre"] = (f"{nombre_p} {apellido_p}".strip() or username) if username else SIN_OPERADOR
        a = acciones.get(usuario, {})
        r["adelantar"], r["retrasar"], r["sin_ajuste"] = (a.get("ADELANTAR", 0), a.get("RETRASAR", 0), a.get("SIN_AJUSTE", 0))
        operadores.append(_completar(r))
    operadores.sort(key=lambda o: (-o["total"], o["nombre"]))
    informe["operadores"] = operadores
    reales = [o for o in operadores if o["nombre"] != SIN_OPERADOR and o["evaluados"] >= MIN_BATCHES]
    informe["mejor"] = max(reales, key=lambda o: (o["tasa_exito"], o["evaluados"]), default=None)
    informe["peor"] = max(reales, key=lambda o: (o["tasa_error"], o["evaluados"]), default=None)
    if informe["mejor"] is informe["peor"]:
        informe["peor"] = None                               # un solo operador: no hay comparación

    # --- por turno (hora local)
    turnos = []
    horas = {r["hora"]: r for r in qs.annotate(hora=ExtractHour("fecha_hora")).values("hora").annotate(**_agregados())}
    for nombre, h_ini, h_fin in TURNOS:
        rango = range(h_ini, h_fin) if h_ini < h_fin else list(range(h_ini, 24)) + list(range(0, h_fin))
        fila = {"nombre": nombre, **{k: sum(horas[h][k] for h in rango if h in horas) for k in ("total", "aprobados", "rechazados", "sin_receta")}}
        turnos.append(_completar(fila))
    informe["turnos"] = turnos

    # --- por receta
    recetas = []
    for r in qs.values("lote__receta__nombre", "lote__receta__limite_min", "lote__receta__limite_max").annotate(
            **_agregados(), prom=Avg("angulo_medido"), minimo=Min("angulo_medido"), maximo=Max("angulo_medido")):
        r["nombre"] = r.pop("lote__receta__nombre") or SIN_RECETA
        r["limite_min"], r["limite_max"] = r.pop("lote__receta__limite_min"), r.pop("lote__receta__limite_max")
        if r["limite_min"] is not None and r["prom"] is not None:
            r["margen"] = round(min(r["prom"] - r["limite_min"], r["limite_max"] - r["prom"]), 2)
        recetas.append(_completar(r))
    recetas.sort(key=lambda r: (-r["total"], r["nombre"]))
    informe["recetas"] = recetas

    # --- lotes con más rechazos
    lotes = [_completar(r) for r in qs.values("lote__id_lote").annotate(**_agregados()).order_by("-rechazados", "-total", "lote__id_lote")[:8]]
    for r in lotes:
        r["nombre"] = r.pop("lote__id_lote")
    informe["lotes"] = lotes

    # --- alarmas y atención
    alarmas = Alarma.objects.filter(creada_en__gte=ini, creada_en__lt=fin)
    tiempos = [(a - c).total_seconds() / 60 for c, a in alarmas.filter(atendida_en__isnull=False).values_list("creada_en", "atendida_en")]
    informe["alarmas"] = {"total": alarmas.count(), "pendientes": alarmas.filter(estado=Alarma.EstadoAlarma.PENDIENTE).count(),
                          "minutos_medio": round(sum(tiempos) / len(tiempos), 1) if tiempos else None}

    # --- causas de rechazo (Pareto), acciones correctivas, turnos y mantenimiento
    informe["causas"] = _pareto(AcuseAlarma.objects.filter(alarma__creada_en__gte=ini, alarma__creada_en__lt=fin))
    acuses = AcuseAlarma.objects.filter(alarma__creada_en__gte=ini, alarma__creada_en__lt=fin)
    informe["correctivas"] = {"acuses": acuses.count(), "lineas_detenidas": acuses.filter(linea_detenida=True).count(),
                              "velocidad": acuses.filter(velocidad_modificada=True).count(),
                              "sin_acuse": alarmas.filter(acuse__isnull=True).count()}
    informe["turnos_n"] = Turno.objects.filter(inicio__gte=ini, inicio__lt=fin).count()
    informe["mantencion"] = {
        "total": SolicitudMantenimiento.objects.filter(creada_en__gte=ini, creada_en__lt=fin).count(),
        "abiertas": SolicitudMantenimiento.objects.exclude(estado="CERRADA").count(),
        "por_tipo": [{"nombre": dict(SolicitudMantenimiento.Tipo.choices).get(r["tipo"], r["tipo"]), "n": r["n"]}
                     for r in SolicitudMantenimiento.objects.filter(creada_en__gte=ini, creada_en__lt=fin)
                     .values("tipo").annotate(n=Count("id")).order_by("-n")]}

    # --- serie diaria + proyección
    serie = []
    for r in qs.annotate(dia=TruncDate("fecha_hora")).values("dia").annotate(**_agregados()).order_by("dia"):
        serie.append(_completar(r))
    informe["serie"] = serie
    informe["proyeccion"] = _proyectar(serie)
    informe["grafico"] = _grafico(serie, informe["proyeccion"])
    informe["deriva"] = _deriva(qs)

    informe["recomendaciones"] = _recomendaciones(informe)
    return informe


def _pareto(acuses):
    """Causas de rechazo ordenadas de mayor a menor, con porcentaje y porcentaje acumulado (diagrama de Pareto)."""
    filas = list(acuses.values("motivo__nombre").annotate(n=Count("id")).order_by("-n", "motivo__nombre"))
    total = sum(f["n"] for f in filas)
    acum, salida = 0, []
    for f in filas:
        acum += f["n"]
        salida.append({"nombre": f["motivo__nombre"], "n": f["n"], "pct": _pct(f["n"], total), "acumulado": _pct(acum, total),
                       "barra": int(round(100.0 * f["n"] / total * 1.8))})
    return salida


def _proyectar(serie):
    puntos = [(i, d["tasa_error"]) for i, d in enumerate(serie) if d["tasa_error"] is not None]
    if len(puntos) < MIN_DIAS_PROYECCION:
        return {"disponible": False, "motivo": f"Se necesitan al menos {MIN_DIAS_PROYECCION} días con inspecciones para proyectar "
                                               f"(hay {len(puntos)})."}
    primero = serie[0]["dia"]
    puntos = [((serie[i]["dia"] - primero).days, y) for i, y in puntos]
    reg = _regresion(puntos)
    if reg is None:
        return {"disponible": False, "motivo": "No hay variación temporal suficiente."}
    a, b, r2 = reg
    ultimo = serie[-1]["dia"]
    ult_x = (ultimo - primero).days
    ventana = serie[-7:]
    batches_dia = sum(d["total"] for d in ventana) / len(ventana)
    dias, esperados = [], 0.0
    for k in range(1, DIAS_PROYECCION + 1):
        tasa = max(0.0, min(100.0, a + b * (ult_x + k)))
        dias.append({"fecha": ultimo + timedelta(days=k), "tasa": round(tasa, 1)})
        esperados += batches_dia * tasa / 100
    cambio = b * DIAS_PROYECCION
    tendencia = "al alza" if cambio >= 1 else "a la baja" if cambio <= -1 else "estable"
    return {"disponible": True, "pendiente_pp_dia": round(b, 2), "r2": round(r2, 2), "dias": dias, "tendencia": tendencia,
            "batches_diarios": round(batches_dia, 1), "rechazos_esperados": round(esperados, 1),
            "tasa_final": dias[-1]["tasa"], "n_dias": len(puntos),
            "confianza": "alta" if r2 >= 0.6 else "media" if r2 >= 0.3 else "baja"}


def _deriva(qs):
    """¿El ángulo medio de cada receta se acerca a un límite? Regresión del ángulo medio diario."""
    por_receta = {}
    for r in (qs.filter(lote__receta__isnull=False)
              .annotate(dia=TruncDate("fecha_hora"))
              .values("lote__receta__nombre", "lote__receta__limite_min", "lote__receta__limite_max", "dia")
              .annotate(prom=Avg("angulo_medido")).order_by("lote__receta__nombre", "dia")):
        por_receta.setdefault((r["lote__receta__nombre"], r["lote__receta__limite_min"], r["lote__receta__limite_max"]), []).append(r)
    salida = []
    for (nombre, lmin, lmax), filas in por_receta.items():
        if len(filas) < MIN_DIAS_PROYECCION:
            continue
        primero = filas[0]["dia"]
        reg = _regresion([((f["dia"] - primero).days, f["prom"]) for f in filas])
        if reg is None:
            continue
        a, b, _ = reg
        actual = a + b * (filas[-1]["dia"] - primero).days
        fila = {"receta": nombre, "pendiente": round(b, 3), "actual": round(actual, 2), "limite_min": lmin, "limite_max": lmax,
                "dias": None, "limite": "", "riesgo": False}
        if b > PENDIENTE_ESTABLE:
            fila["limite"], fila["dias"] = "máximo", max(0, math.ceil((lmax - actual) / b))
        elif b < -PENDIENTE_ESTABLE:
            fila["limite"], fila["dias"] = "mínimo", max(0, math.ceil((actual - lmin) / -b))
        fila["riesgo"] = fila["dias"] is not None and fila["dias"] <= 14
        salida.append(fila)
    return salida


def _grafico(serie, proy):
    """Datos para el gráfico SVG (sin JavaScript, compatible con la CSP): tasa de rechazo diaria + proyección."""
    reales = [(d["dia"], d["tasa_error"]) for d in serie if d["tasa_error"] is not None]
    if not reales:
        return None
    futuros = [(p["fecha"], p["tasa"]) for p in proy["dias"]] if proy.get("disponible") else []
    todas = reales + futuros
    ancho, alto, m_izq, m_der, m_sup, m_inf = 720, 240, 46, 16, 16, 34
    tope = max(10, int(math.ceil(max(y for _, y in todas) / 10.0)) * 10)
    d0, d1 = todas[0][0], todas[-1][0]
    span = max((d1 - d0).days, 1)

    def px(f, y):
        return (round(m_izq + (ancho - m_izq - m_der) * (f - d0).days / span, 1),
                round(alto - m_inf - (alto - m_sup - m_inf) * y / tope, 1))

    def poli(pts):
        return " ".join(f"{x},{y}" for x, y in (px(f, v) for f, v in pts))

    ticks = [{"y": px(d0, v)[1], "txt": f"{v}%"} for v in range(0, tope + 1, max(tope // 4, 1))]
    marcas = [{"x": px(d0, 0)[0], "txt": d0.strftime("%d/%m")}, {"x": px(d1, 0)[0], "txt": d1.strftime("%d/%m")}]
    if futuros:
        marcas.insert(1, {"x": px(reales[-1][0], 0)[0], "txt": reales[-1][0].strftime("%d/%m")})
    return {"ancho": ancho, "alto": alto, "base": alto - m_inf, "izq": m_izq, "der": ancho - m_der,
            "real": poli(reales), "proy": poli([reales[-1]] + futuros) if futuros else "",
            "puntos": [{"x": px(f, v)[0], "y": px(f, v)[1]} for f, v in reales],
            "umbral_y": px(d0, UMBRAL_RECHAZO)[1] if UMBRAL_RECHAZO <= tope else None,
            "ticks": ticks, "marcas": marcas, "divisor_x": px(reales[-1][0], 0)[0] if futuros else None}


def _recomendaciones(inf):
    """Decisiones sugeridas a partir de reglas simples y explicables (no es una caja negra)."""
    rec = []

    def add(nivel, titulo, detalle):
        rec.append({"nivel": nivel, "titulo": titulo, "detalle": detalle})

    res = inf["resumen"]
    base = res["tasa_error"] or 0.0

    # proyección
    p = inf["proyeccion"]
    if p.get("disponible"):
        if p["tendencia"] == "al alza" and p["tasa_final"] >= UMBRAL_RECHAZO:
            add("alta", "El rechazo seguiría subiendo",
                f"Si la tendencia continúa, el rechazo llegaría a {p['tasa_final']}% en {DIAS_PROYECCION} días "
                f"(≈ {p['rechazos_esperados']} rechazos esperados). Conviene intervenir antes: revisar el proceso y la receta más afectada.")
        elif p["tendencia"] == "al alza":
            add("media", "Tendencia de rechazo al alza",
                f"El rechazo sube {p['pendiente_pp_dia']} puntos por día y llegaría a {p['tasa_final']}%. Aún bajo el umbral de {UMBRAL_RECHAZO:.0f}%: monitorear.")
        elif p["tendencia"] == "a la baja":
            add("info", "El rechazo está bajando", f"Proyección: {p['tasa_final']}% en {DIAS_PROYECCION} días. Mantener las prácticas actuales.")

    # deriva de ángulo
    for d in inf["deriva"]:
        if d["riesgo"]:
            add("alta", f"Deriva de ángulo en «{d['receta']}»",
                f"El ángulo medio se acerca al límite {d['limite']} ({d['pendiente']:+.3f} °/día) y lo alcanzaría en ≈ {d['dias']} días. Recalibrar antes de que aumenten los rechazos.")

    # recetas
    cand = [r for r in inf["recetas"] if r["evaluados"] >= MIN_BATCHES and r["nombre"] != SIN_RECETA]
    if cand:
        peor = max(cand, key=lambda r: r["tasa_error"])
        if peor["tasa_error"] >= UMBRAL_RECHAZO:
            add("alta", f"Receta con más rechazos: «{peor['nombre']}»",
                f"{peor['tasa_error']}% de rechazo en {peor['evaluados']} batches. Revisar parámetros del proceso y si los límites ({peor['limite_min']}°–{peor['limite_max']}°) son adecuados.")

    # turnos
    t = [x for x in inf["turnos"] if x["evaluados"] >= MIN_BATCHES]
    if len(t) >= 2:
        pt, mt = max(t, key=lambda x: x["tasa_error"]), min(t, key=lambda x: x["tasa_error"])
        if pt["tasa_error"] - mt["tasa_error"] >= UMBRAL_DIF_PP:
            add("media", f"Turno con más rechazos: {pt['nombre']}",
                f"{pt['tasa_error']}% frente a {mt['tasa_error']}% en {mt['nombre']}. Revisar dotación, carga de trabajo y estandarizar el procedimiento entre turnos.")

    # trabajadores (redacción neutra: se busca la causa, no un culpable)
    peor_op, mejor_op = inf["peor"], inf["mejor"]
    if peor_op and peor_op["tasa_error"] - base >= UMBRAL_DIF_PP:
        add("media", f"Operador con mayor tasa de error: {peor_op['nombre']}",
            f"{peor_op['tasa_error']}% de error en {peor_op['evaluados']} batches (promedio general {base}%). Revisar causas: capacitación, turno asignado o recetas más difíciles.")
    if mejor_op and peor_op:
        add("info", f"Mejor desempeño: {mejor_op['nombre']}",
            f"{mejor_op['tasa_exito']}% de éxito en {mejor_op['evaluados']} batches. Útil para documentar y compartir buenas prácticas.")

    # causas y acciones correctivas
    if inf["causas"]:
        top = inf["causas"][0]
        if inf["correctivas"]["acuses"] >= 3 and top["pct"] >= 40:
            add("alta", f"Causa principal de rechazos: {top['nombre']}",
                f"Explica el {top['pct']}% de las fallas documentadas por los operadores ({top['n']} de {inf['correctivas']['acuses']}). Atacar esta causa es lo que más reduce el rechazo.")
    if inf["correctivas"]["sin_acuse"]:
        add("media", f"{inf['correctivas']['sin_acuse']} alarma(s) sin acuse del operador",
            "No se documentó el motivo de la falla: se pierde información para el análisis de causas.")
    if inf["mantencion"]["abiertas"]:
        add("media", f"{inf['mantencion']['abiertas']} solicitud(es) de mantenimiento abiertas",
            "Hay problemas de cámara o iluminación sin resolver que pueden afectar la medición.")

    # operación
    al = inf["alarmas"]
    if al["pendientes"]:
        add("media", f"{al['pendientes']} alarma(s) sin atender", "Hay rechazos sin gestión registrada; esto afecta la trazabilidad.")
    if al["minutos_medio"] is not None and al["minutos_medio"] > MINUTOS_ATENCION_ALTO:
        add("media", "Atención de alarmas lenta", f"Tiempo medio de atención: {al['minutos_medio']} min (meta: {MINUTOS_ATENCION_ALTO} min).")
    if res["sin_receta"]:
        add("media", f"{res['sin_receta']} batch(es) sin receta", "No pudieron evaluarse. Asignar receta a los lotes para que cuenten en los indicadores.")
    sin_op = next((o for o in inf["operadores"] if o["nombre"] == SIN_OPERADOR), None)
    if sin_op and res["total"] and sin_op["total"] / res["total"] > 0.2:
        add("info", "Trazabilidad por trabajador incompleta",
            f"{sin_op['total']} de {res['total']} batches no tienen operador asignado: el operador queda asociado al registrar su acción sobre el batch.")

    if not rec:
        add("info", "Sin alertas", "Los indicadores del período están dentro de los umbrales definidos.")
    orden = {"alta": 0, "media": 1, "info": 2}
    return sorted(rec, key=lambda r: orden[r["nivel"]])


# ------------------------------------------------------------------ comparación entre trabajadores
def resumen_trabajador(operador, desde, hasta, receta=None):
    """Indicadores de un trabajador en SU período (cada lado de la comparación tiene fechas propias)."""
    ini, _ = _limites_dia(desde)
    _, fin = _limites_dia(hasta)
    qs = Inspeccion.objects.filter(operador=operador, fecha_hora__gte=ini, fecha_hora__lt=fin)
    if receta is not None:
        qs = qs.filter(lote__receta=receta)
    r = _completar(qs.aggregate(**_agregados(), angulo_prom=Avg("angulo_medido"), angulo_de=StdDev("angulo_medido")))
    r["barra_exito"] = int(round((r["tasa_exito"] or 0) * 2.4))       # barras de 240 px en la comparación
    r["barra_error"] = int(round((r["tasa_error"] or 0) * 2.4))
    for k in ("angulo_prom", "angulo_de"):
        r[k] = round(r[k], 2) if r[k] is not None else None
    dias_con_datos = qs.annotate(dia=TruncDate("fecha_hora")).values("dia").distinct().count()
    r["dias_con_datos"] = dias_con_datos
    r["por_dia"] = round(r["total"] / dias_con_datos, 1) if dias_con_datos else None
    alarmas = Alarma.objects.filter(inspeccion__in=qs)
    r["alarmas"] = alarmas.count()
    r["acusadas"] = alarmas.filter(acuse__isnull=False).count()
    r["pct_acusadas"] = _pct(r["acusadas"], r["alarmas"])
    acc = dict(AccionOperador.objects.filter(operador=operador, inspeccion__in=qs)
               .values_list("accion").annotate(n=Count("id")))
    r["acciones"] = [(t, acc.get(v, 0)) for v, t in AccionOperador.Accion.choices]
    r["turnos"] = Turno.objects.filter(operador=operador, inicio__gte=ini, inicio__lt=fin).count()
    r["recetas"] = [_completar(x) for x in qs.values("lote__receta__nombre").annotate(**_agregados()).order_by("-total")]
    for x in r["recetas"]:
        x["nombre"] = x.pop("lote__receta__nombre") or SIN_RECETA
    r.update(nombre=operador.get_full_name() or operador.username, desde=desde, hasta=hasta,
             suficiente=r["evaluados"] >= MIN_BATCHES)
    return r


def _coma(n):
    """Número con coma decimal (formato chileno) para los textos de conclusión."""
    return f"{n:g}".replace(".", ",")


def comparar_trabajadores(a, b):
    """Diferencias B − A y una conclusión prudente (solo si ambos lados tienen datos suficientes)."""
    def dif(campo, menor_es_mejor):
        va, vb = a[campo], b[campo]
        if va is None or vb is None:
            return None
        d = round(vb - va, 2)
        mejor = None if d == 0 else ("B" if (d < 0) == menor_es_mejor else "A")
        return {"valor": d, "mejor": mejor}
    filas = [
        ("Batches del operador", "total", None, ""),
        ("Batches evaluados (con receta)", "evaluados", None, ""),
        ("Batches por día trabajado", "por_dia", None, ""),
        ("Tasa de éxito", "tasa_exito", False, "%"),
        ("Tasa de error (rechazo)", "tasa_error", True, "%"),
        ("Ángulo promedio", "angulo_prom", None, "°"),
        ("Desviación estándar del ángulo (menor = más constante)", "angulo_de", True, "°"),
        ("Alarmas acusadas", "pct_acusadas", False, "%"),
    ]
    tabla = []
    for titulo, campo, menor, unidad in filas:
        d = dif(campo, menor) if menor is not None else (
            {"valor": round(b[campo] - a[campo], 2), "mejor": None} if a[campo] is not None and b[campo] is not None else None)
        tabla.append({"titulo": titulo, "a": a[campo], "b": b[campo], "dif": d, "unidad": unidad})

    avisos = []
    if not (a["suficiente"] and b["suficiente"]):
        avisos.append(f"Con menos de {MIN_BATCHES} batches evaluados en algún lado no se sacan conclusiones.")
    recetas_a, recetas_b = {x["nombre"] for x in a["recetas"]}, {x["nombre"] for x in b["recetas"]}
    if recetas_a and recetas_b and recetas_a != recetas_b:
        avisos.append("Trabajaron con recetas distintas: filtra por una receta para que la comparación sea justa.")

    conclusion = None
    if a["suficiente"] and b["suficiente"] and a["tasa_error"] is not None and b["tasa_error"] is not None:
        d = round(b["tasa_error"] - a["tasa_error"], 1)
        if abs(d) < UMBRAL_DIF_PP:
            conclusion = f"Sin diferencia relevante en el rechazo ({_coma(abs(d))} pp, umbral {_coma(UMBRAL_DIF_PP)} pp)."
        else:
            mejor, peor = (b, a) if d < 0 else (a, b)
            conclusion = (f"{mejor['nombre']} ({mejor['desde']:%d/%m/%Y}–{mejor['hasta']:%d/%m/%Y}) tuvo {_coma(abs(d))} pp menos "
                          f"de rechazo que {peor['nombre']} ({peor['desde']:%d/%m/%Y}–{peor['hasta']:%d/%m/%Y}).")
    return {"tabla": tabla, "avisos": avisos, "conclusion": conclusion}
