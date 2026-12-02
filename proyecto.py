import argparse
from math import ceil
from pathlib import Path
from textwrap import fill

import numpy as np
import pandas as pd

# ----------------------------------------------------------------------------
# CONFIGURACION
# ----------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parent
RUTA_POINTS = REPO_ROOT / "CSVS/go_track_trackspoints.csv"
RUTA_TRACKS = REPO_ROOT / "CSVS/go_track_tracks.csv"
DIR_SALIDAS = REPO_ROOT / "salidas"

# Limpieza
MIN_METROS = 100            # rutas con menos distancia se descartan
MIN_SEGUNDOS = 30           # rutas con menos duracion se descartan
IDS_MANUALES = []           # ids de ruta a excluir a mano, p. ej. [31, 51]
# Caja geografica de Aracaju y alrededores (descarta rutas con puntos GPS erroneos
# o viajes interurbanos)
LAT_MIN, LAT_MAX = -11.10, -10.70
LON_MIN, LON_MAX = -37.30, -36.90

# Carpooling (valores por defecto, modificables por linea de comandos)
RADIO_KM = 1.0              # distancia maxima entre origenes y entre destinos
VENTANA_MIN = 30            # diferencia maxima de hora de salida (hora del dia)
OCUPACION = 4               # personas por auto (conductor incluido)
MISMO_DIA = False           # True: solo compartir viajes del mismo dia calendario

SEMILLA = 42


# ----------------------------------------------------------------------------
# 1. CARGA DE DATOS
# ----------------------------------------------------------------------------
def cargar_puntos(ruta=RUTA_POINTS):
    """Lee los puntos GPS, convierte la hora y ordena por ruta y tiempo."""
    puntos = pd.read_csv(ruta)
    puntos["time"] = pd.to_datetime(puntos["time"])
    # Se conserva el orden de aparicion de las rutas
    puntos["_orden"] = puntos.groupby("track_id", sort=False).ngroup()
    puntos = (puntos.sort_values(["_orden", "time", "id"], kind="stable")
                    .drop(columns="_orden")
                    .reset_index(drop=True))
    return puntos


def cargar_tracks(ruta=RUTA_TRACKS):
    """Lee los atributos generales. Normaliza nombres (el enunciado usa 'lina')."""
    tracks = pd.read_csv(ruta)
    tracks = tracks.rename(columns={"lina": "linha", "id_andoird": "id_android"})
    tracks["modo"] = tracks["car_or_bus"].map({1: "Auto", 2: "Autobus"})
    return tracks


# ----------------------------------------------------------------------------
# 2. TIEMPO, DISTANCIA Y VELOCIDAD
# ----------------------------------------------------------------------------
def haversine_m(lat1, lon1, lat2, lon2):
    """Distancia en metros entre pares de coordenadas (vectorizada)."""
    r = 6371008.8
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 2 * r * np.arcsin(np.sqrt(a))


def calcular_por_punto(puntos):
    """Agrega 'dist_m', 'seg' y 'vel_ms' (respecto al punto anterior de la misma ruta)."""
    p = puntos.copy()
    misma = p["track_id"].eq(p["track_id"].shift())
    dist = haversine_m(p["latitude"].shift(), p["longitude"].shift(),
                       p["latitude"], p["longitude"])
    seg = p["time"].diff().dt.total_seconds()
    p["dist_m"] = np.where(misma, dist, np.nan)
    p["seg"] = np.where(misma, seg, np.nan)
    p["vel_ms"] = p["dist_m"] / p["seg"].where(p["seg"] > 0)
    return p


def resumen_por_ruta(p):
    """Una fila por ruta: origen, destino, hora de salida, distancia, duracion, velocidad."""
    g = p.groupby("track_id", sort=False)
    r = pd.DataFrame({
        "n_puntos": g.size(),
        "lat_o": g["latitude"].first(), "lon_o": g["longitude"].first(),
        "lat_d": g["latitude"].last(), "lon_d": g["longitude"].last(),
        "inicio": g["time"].first(), "fin": g["time"].last(),
        "dist_m": g["dist_m"].sum(),
    })
    r["seg"] = (r["fin"] - r["inicio"]).dt.total_seconds()
    r["vel_ms"] = r["dist_m"] / r["seg"].where(r["seg"] > 0)
    r["vel_kmh"] = r["vel_ms"] * 3.6
    r["dist_km"] = r["dist_m"] / 1000
    r["hora_dia"] = r["inicio"].dt.hour + r["inicio"].dt.minute / 60
    r["dia_semana"] = r["inicio"].dt.dayofweek          # 0 = lunes
    r["fecha"] = r["inicio"].dt.date
    return r


# ----------------------------------------------------------------------------
# 3. LIMPIEZA
# ----------------------------------------------------------------------------
def limpiar(puntos, resumen, min_m=MIN_METROS, min_s=MIN_SEGUNDOS,
            manuales=IDS_MANUALES, verbose=True):
    """Descarta rutas demasiado cortas, fuera de Aracaju o excluidas a mano."""
    fuera = ((puntos["latitude"] < LAT_MIN) | (puntos["latitude"] > LAT_MAX) |
             (puntos["longitude"] < LON_MIN) | (puntos["longitude"] > LON_MAX))
    ids_fuera = set(puntos.loc[fuera, "track_id"])

    motivos = {
        "Exclusion manual": set(manuales) & set(resumen.index),
        "Fuera de Aracaju (GPS)": ids_fuera,
        f"Menos de {min_m} m": set(resumen.index[resumen["dist_m"] < min_m]),
        f"Menos de {min_s} s": set(resumen.index[resumen["seg"] < min_s]),
    }
    descartar = set().union(*motivos.values())

    if verbose:
        print(f"\n--- LIMPIEZA: {len(descartar)} de {len(resumen)} rutas descartadas ---")
        for motivo, ids in motivos.items():
            txt = ", ".join(map(str, sorted(ids))) or "-"
            print(fill(txt, width=78, initial_indent=f"{motivo:<26}({len(ids):>2}): ",
                       subsequent_indent=" " * 31))

    p_ok = puntos[~puntos["track_id"].isin(descartar)].copy()
    r_ok = resumen[~resumen.index.isin(descartar)].copy()
    return p_ok, r_ok


# ----------------------------------------------------------------------------
# 4. ANALISIS EXPLORATORIO
# ----------------------------------------------------------------------------
def velocidades_por_tercio(p):
    """Velocidad media (m/s) en el primer, segundo y ultimo tercio de cada ruta."""
    filas = []
    for tid, ruta in p.groupby("track_id", sort=False):
        metros = ruta["dist_m"].fillna(0).cumsum().to_numpy()
        seg = (ruta["time"] - ruta["time"].iloc[0]).dt.total_seconds().to_numpy()
        if metros[-1] <= 0:
            continue
        tercio = metros[-1] / 3
        cruces = []
        for corte in (tercio, 2 * tercio):
            j = min(max(int(metros.searchsorted(corte)), 1), len(metros) - 1)
            den = metros[j] - metros[j - 1]
            f = (corte - metros[j - 1]) / den if den > 0 else 0
            cruces.append(seg[j - 1] + f * (seg[j] - seg[j - 1]))
        t1, t2 = cruces
        durs = [t1, t2 - t1, seg[-1] - t2]
        filas.append([tid] + [tercio / d if d > 0 else np.nan for d in durs])
    return pd.DataFrame(filas, columns=["track_id", "Inicio", "Mitad", "Final"]).set_index("track_id")


def _guardar(fig, nombre, show):
    DIR_SALIDAS.mkdir(exist_ok=True)
    fig.savefig(DIR_SALIDAS / nombre, dpi=130, bbox_inches="tight")
    if not show:
        import matplotlib.pyplot as plt
        plt.close(fig)


def graficas_exploratorias(p, r, show=False):
    import matplotlib.pyplot as plt

    # 4.1 Histograma de velocidad media por modo
    fig, ax = plt.subplots(figsize=(9, 5))
    tope = max(10, ceil(r["vel_kmh"].max() / 5) * 5)
    bins = np.arange(0, tope + 5, 5)
    for modo, color in (("Auto", "tab:blue"), ("Autobus", "tab:orange")):
        v = r.loc[r["modo"] == modo, "vel_kmh"].dropna()
        ax.hist(v, bins=bins, alpha=0.6, label=f"{modo} (n={len(v)})", color=color, edgecolor="white")
    ax.set_title("Velocidad media por ruta")
    ax.set_xlabel("Velocidad media (km/h)")
    ax.set_ylabel("Numero de rutas")
    ax.legend()
    _guardar(fig, "01_hist_velocidad_modo.png", show)

    # 4.2 Boxplot de velocidad por tercio del recorrido
    terc = velocidades_por_tercio(p)
    fig, ax = plt.subplots(figsize=(8, 5))
    (terc * 3.6).boxplot(ax=ax, grid=False, showmeans=True)
    ax.set_title(f"Velocidad media por tercio del recorrido ({len(terc)} rutas)")
    ax.set_ylabel("Velocidad media (km/h)")
    _guardar(fig, "02_boxplot_tercios.png", show)

    # 4.3 Distribucion de horas de salida por modo
    fig, ax = plt.subplots(figsize=(9, 5))
    horas = np.arange(0, 25, 1)
    ax.hist([r.loc[r["modo"] == "Auto", "hora_dia"], r.loc[r["modo"] == "Autobus", "hora_dia"]],
            bins=horas, label=["Auto", "Autobus"], color=["tab:blue", "tab:orange"], edgecolor="white")
    ax.set_xticks(range(0, 25, 2))
    ax.set_title("Hora de salida de las rutas (GMT-3)")
    ax.set_xlabel("Hora del dia")
    ax.set_ylabel("Numero de rutas")
    ax.legend()
    _guardar(fig, "03_hora_salida.png", show)

    # 4.4 Distancia vs duracion
    fig, ax = plt.subplots(figsize=(8, 5))
    for modo, color in (("Auto", "tab:blue"), ("Autobus", "tab:orange")):
        d = r[r["modo"] == modo]
        ax.scatter(d["dist_km"], d["seg"] / 60, s=22, alpha=0.7, label=modo, color=color)
    ax.set_xlabel("Distancia (km)")
    ax.set_ylabel("Duracion (min)")
    ax.set_title("Distancia vs duracion por ruta")
    ax.legend()
    _guardar(fig, "04_distancia_vs_duracion.png", show)

    # 4.5 Rutas de muestra: velocidad en el tiempo
    ids_muestra = list(r.index[np.linspace(0, len(r) - 1, 6).astype(int)])
    fig, axs = plt.subplots(2, 3, figsize=(12, 7))
    for ax, tid in zip(axs.ravel(), ids_muestra):
        t = p[p["track_id"] == tid]
        ax.plot(t["seg"].fillna(0).cumsum(), t["vel_ms"] * 3.6)
        ax.set_title(f"Ruta {tid} ({r.loc[tid, 'modo']})")
        ax.set_xlabel("Tiempo transcurrido (s)")
        ax.set_ylabel("Velocidad (km/h)")
    fig.tight_layout()
    _guardar(fig, "05_rutas_muestra.png", show)

    # 4.6 Mapa estatico de rutas (auto vs autobus)
    fig, ax = plt.subplots(figsize=(8, 8))
    for tid, t in p.groupby("track_id"):
        color = "tab:blue" if r.loc[tid, "modo"] == "Auto" else "tab:orange"
        ax.plot(t["longitude"], t["latitude"], color=color, alpha=0.35, lw=0.8)
    ax.plot([], [], color="tab:blue", label="Auto")
    ax.plot([], [], color="tab:orange", label="Autobus")
    ax.set_title("Rutas GPS en Aracaju")
    ax.set_xlabel("Longitud")
    ax.set_ylabel("Latitud")
    ax.set_aspect(1 / np.cos(np.radians(10.95)))
    ax.legend()
    _guardar(fig, "06_mapa_rutas.png", show)

    return terc


def mapa_interactivo(p, r):
    """Mapa HTML con folium (opcional). Si folium no esta instalado, se omite."""
    try:
        import folium
    except ImportError:
        print("folium no instalado: se omite el mapa interactivo (pip install folium).")
        return
    DIR_SALIDAS.mkdir(exist_ok=True)
    mapa = folium.Map(tiles="OpenStreetMap")
    for tid, t in p.groupby("track_id", sort=False):
        color = "#1f77b4" if r.loc[tid, "modo"] == "Auto" else "#ff7f0e"
        coords = list(zip(t["latitude"], t["longitude"]))
        if len(coords) > 1:
            folium.PolyLine(coords, color=color, weight=3,
                            tooltip=f"Ruta {tid} ({r.loc[tid, 'modo']})").add_to(mapa)
    (s, w), (n, e) = mapa.get_bounds()
    mapa.fit_bounds([[s, w], [n, e]])
    mapa.save(DIR_SALIDAS / "gps_routes.html")


# ----------------------------------------------------------------------------
# 5. CARPOOLING
# ----------------------------------------------------------------------------
def diferencia_horaria_min(h1, h2):
    """Diferencia circular entre dos horas del dia (en horas decimales), en minutos."""
    d = np.abs(h1 - h2)
    return np.minimum(d, 24 - d) * 60


def matriz_compatibilidad(autos, radio_km=RADIO_KM, ventana_min=VENTANA_MIN, mismo_dia=MISMO_DIA):
    """Matriz booleana: dos viajes son compatibles si origenes cercanos, destinos cercanos
    y horas de salida parecidas (opcionalmente el mismo dia)."""
    lo, la = autos["lon_o"].to_numpy(), autos["lat_o"].to_numpy()
    ld, ld_ = autos["lon_d"].to_numpy(), autos["lat_d"].to_numpy()
    h = autos["hora_dia"].to_numpy()

    d_o = haversine_m(la[:, None], lo[:, None], la[None, :], lo[None, :]) / 1000
    d_d = haversine_m(ld_[:, None], ld[:, None], ld_[None, :], ld[None, :]) / 1000
    dt = diferencia_horaria_min(h[:, None], h[None, :])

    comp = (d_o <= radio_km) & (d_d <= radio_km) & (dt <= ventana_min)
    if mismo_dia:
        f = autos["fecha"].to_numpy()
        comp &= (f[:, None] == f[None, :])
    np.fill_diagonal(comp, False)
    return comp


def agrupar_voraz(comp, dist_km, ocupacion=OCUPACION):
    """Agrupacion voraz: se toma el viaje con mas compatibles aun libres como conductor
    y se le asignan hasta (ocupacion-1) pasajeros compatibles. Devuelve lista de grupos
    (listas de indices posicionales); el primer indice es el conductor."""
    n = comp.shape[0]
    libre = np.ones(n, dtype=bool)
    grupos = []
    while libre.any():
        grado = (comp & libre[None, :]).sum(axis=1)
        grado[~libre] = -1
        cond = int(np.argmax(grado))
        candidatos = np.where(comp[cond] & libre)[0]
        # los mas parecidos en distancia al conductor viajan juntos
        candidatos = candidatos[np.argsort(np.abs(dist_km[candidatos] - dist_km[cond]))]
        grupo = [cond] + list(candidatos[:ocupacion - 1])
        libre[grupo] = False
        grupos.append(grupo)
    return grupos


def evaluar_carpooling(autos, radio_km=RADIO_KM, ventana_min=VENTANA_MIN,
                       ocupacion=OCUPACION, mismo_dia=MISMO_DIA):
    """Calcula grupos e impacto. Supuestos:
       - el grupo viaja con el auto del viaje mas largo (se ahorran los demas),
       - se ignoran desvios para recoger pasajeros (impacto optimista)."""
    n = len(autos)
    comp = matriz_compatibilidad(autos, radio_km, ventana_min, mismo_dia)
    dist = autos["dist_km"].to_numpy()
    grupos = agrupar_voraz(comp, dist, ocupacion)

    km_orig = dist.sum()
    km_nuevo = 0.0
    filas = []
    for gid, g in enumerate(grupos):
        km_grupo = dist[g].max()
        km_nuevo += km_grupo
        for k in g:
            filas.append((autos.index[k], gid, len(g)))
    asign = pd.DataFrame(filas, columns=["track_id", "grupo", "tam_grupo"]).set_index("track_id")

    res = {
        "autos_originales": n,
        "autos_con_carpooling": len(grupos),
        "autos_retirados": n - len(grupos),
        "reduccion_autos_pct": 100 * (n - len(grupos)) / n if n else 0.0,
        "km_originales": km_orig,
        "km_con_carpooling": km_nuevo,
        "km_ahorrados": km_orig - km_nuevo,
        "reduccion_km_pct": 100 * (km_orig - km_nuevo) / km_orig if km_orig else 0.0,
        "viajes_compartibles_pct": 100 * (asign["tam_grupo"] > 1).mean() if n else 0.0,
        "tam_medio_grupo": np.mean([len(g) for g in grupos]) if grupos else 0.0,
    }
    return res, asign, comp


def analisis_sensibilidad(autos, ocupacion=OCUPACION, mismo_dia=MISMO_DIA):
    """Barrido de radio y ventana de tiempo para ver cuanto cambia el impacto."""
    filas = []
    for radio in (0.5, 1.0, 1.5, 2.0, 3.0):
        for ventana in (15, 30, 60, 90):
            res, _, _ = evaluar_carpooling(autos, radio, ventana, ocupacion, mismo_dia)
            filas.append({"radio_km": radio, "ventana_min": ventana,
                          "reduccion_autos_pct": res["reduccion_autos_pct"],
                          "reduccion_km_pct": res["reduccion_km_pct"]})
    return pd.DataFrame(filas)


def graficas_carpooling(autos, res, asign, sens, show=False):
    import matplotlib.pyplot as plt

    # 5.1 Mapa de origenes/destinos coloreados por grupo (solo grupos con >1 viaje)
    fig, ax = plt.subplots(figsize=(8, 8))
    ax.scatter(autos["lon_o"], autos["lat_o"], s=18, c="lightgray", label="Origen sin grupo")
    ax.scatter(autos["lon_d"], autos["lat_d"], s=18, c="lightgray", marker="s")
    cmap = plt.get_cmap("tab20")
    grandes = asign[asign["tam_grupo"] > 1]
    for k, (gid, sub) in enumerate(grandes.groupby("grupo")):
        a = autos.loc[sub.index]
        c = cmap(k % 20)
        ax.scatter(a["lon_o"], a["lat_o"], s=40, color=c, edgecolor="k", lw=0.4)
        ax.scatter(a["lon_d"], a["lat_d"], s=40, color=c, marker="s", edgecolor="k", lw=0.4)
    ax.set_title("Origenes (circulos) y destinos (cuadrados) de grupos de carpooling")
    ax.set_xlabel("Longitud")
    ax.set_ylabel("Latitud")
    ax.set_aspect(1 / np.cos(np.radians(10.95)))
    ax.legend(loc="best")
    _guardar(fig, "07_grupos_carpooling.png", show)

    # 5.2 Tamano de los grupos
    fig, ax = plt.subplots(figsize=(7, 4.5))
    tam = asign.drop_duplicates("grupo")["tam_grupo"].value_counts().sort_index()
    ax.bar(tam.index.astype(str), tam.values, color="teal")
    for i, v in enumerate(tam.values):
        ax.text(i, v, str(v), ha="center", va="bottom")
    ax.set_xlabel("Personas por auto")
    ax.set_ylabel("Numero de grupos")
    ax.set_title("Distribucion del tamano de grupo")
    _guardar(fig, "08_tamano_grupos.png", show)

    # 5.3 Mapa de calor de sensibilidad
    piv = sens.pivot(index="radio_km", columns="ventana_min", values="reduccion_autos_pct")
    fig, ax = plt.subplots(figsize=(7, 5))
    im = ax.imshow(piv.values, cmap="YlGn", aspect="auto", origin="lower")
    ax.set_xticks(range(len(piv.columns)), piv.columns)
    ax.set_yticks(range(len(piv.index)), piv.index)
    for i in range(piv.shape[0]):
        for j in range(piv.shape[1]):
            ax.text(j, i, f"{piv.values[i, j]:.0f}%", ha="center", va="center")
    ax.set_xlabel("Ventana de hora de salida (min)")
    ax.set_ylabel("Radio origen/destino (km)")
    ax.set_title("Reduccion de autos (%) segun parametros")
    fig.colorbar(im, ax=ax)
    _guardar(fig, "09_sensibilidad.png", show)


# ----------------------------------------------------------------------------
# 6. COMPARACION CON OTRAS SOLUCIONES
# ----------------------------------------------------------------------------
def comparar_alternativas(r, tracks, res_carpool, ocupacion=OCUPACION):
    """Estimaciones sencillas con la misma muestra. Los porcentajes de cambio modal
    son escenarios supuestos, no mediciones."""
    autos = r[r["modo"] == "Auto"]
    buses = r[r["modo"] == "Autobus"]
    km_autos = autos["dist_km"].sum()
    n_autos = len(autos)

    filas = [{
        "iniciativa": f"Carpooling (ocupacion {ocupacion})",
        "supuesto": "viajes compatibles en origen, destino y hora",
        "autos_retirados": res_carpool["autos_retirados"],
        "reduccion_autos_pct": res_carpool["reduccion_autos_pct"],
        "km_ahorrados": res_carpool["km_ahorrados"],
    }]
    # Escenario: mejorar el transporte publico y que un % de autos migre al bus
    for pct in (10, 20):
        retirados = round(n_autos * pct / 100)
        filas.append({
            "iniciativa": f"Mejora del bus (cambio modal {pct}%)",
            "supuesto": f"{pct}% de los viajes en auto pasa al bus",
            "autos_retirados": retirados,
            "reduccion_autos_pct": pct,
            "km_ahorrados": km_autos * pct / 100,
        })
    # Escenario: escalonar horarios -> reduccion de la hora pico, sin quitar autos
    if len(autos):
        pico = autos["hora_dia"].round().value_counts().idxmax()
        n_pico = int((autos["hora_dia"].round() == pico).sum())
        filas.append({
            "iniciativa": "Escalonar horarios (30% de la hora pico)",
            "supuesto": f"hora pico a las {int(pico)}h; no quita autos, redistribuye",
            "autos_retirados": 0,
            "reduccion_autos_pct": 0.0,
            "km_ahorrados": 0.0,
        })
        filas[-1]["autos_pico_redistribuidos"] = round(n_pico * 0.30)

    tabla = pd.DataFrame(filas)

    ctx = {
        "vel_media_auto_kmh": autos["vel_kmh"].mean(),
        "vel_media_bus_kmh": buses["vel_kmh"].mean(),
        "dist_media_auto_km": autos["dist_km"].mean(),
        "dist_media_bus_km": buses["dist_km"].mean(),
    }
    t = tracks.set_index("id")
    ocup_bus = t.loc[t.index.isin(buses.index), "rating_bus"]
    ocup_bus = ocup_bus[ocup_bus > 0]
    ctx["pct_bus_lleno"] = 100 * (ocup_bus == 3).mean() if len(ocup_bus) else np.nan
    ctx["n_bus_con_calificacion"] = len(ocup_bus)
    return tabla, ctx


# ----------------------------------------------------------------------------
# CASOS DE PRUEBA
# ----------------------------------------------------------------------------
def ejecutar_pruebas():
    """Pruebas minimas para el manual del sistema. Lanza AssertionError si algo falla."""
    print("== CASOS DE PRUEBA ==")

    # CP1: distancia haversine conocida (1 grado de latitud ~ 111.2 km)
    d = float(haversine_m(0, 0, 1, 0))
    assert abs(d - 111195) < 200, d
    print("CP1 OK  haversine 1 grado de latitud =", round(d / 1000, 1), "km")

    # CP2: distancia de un punto a si mismo = 0
    assert float(haversine_m(-10.9, -37.07, -10.9, -37.07)) == 0.0
    print("CP2 OK  distancia nula entre puntos iguales")

    # CP3: velocidad y limites entre rutas (no debe cruzar de una ruta a otra)
    pts = pd.DataFrame({
        "id": [1, 2, 3, 4],
        "latitude": [-10.90, -10.90, -10.91, -10.50],
        "longitude": [-37.07, -37.07, -37.07, -37.00],
        "track_id": [1, 1, 1, 2],
        "time": pd.to_datetime(["2014-09-13 07:00:00", "2014-09-13 07:00:10",
                                "2014-09-13 07:01:10", "2014-09-13 09:00:00"]),
    })
    p = calcular_por_punto(pts)
    assert np.isnan(p.loc[0, "dist_m"]) and np.isnan(p.loc[3, "dist_m"])
    assert abs(p.loc[2, "dist_m"] - 1112) < 5
    r = resumen_por_ruta(p)
    assert abs(r.loc[1, "seg"] - 70) < 1e-9
    print("CP3 OK  no se calculan distancias entre rutas distintas")

    # CP4: la limpieza descarta rutas cortas
    p_ok, r_ok = limpiar(p, r, verbose=False)
    assert 1 in r_ok.index and 2 not in r_ok.index
    print("CP4 OK  limpieza descarta ruta de un solo punto")

    # CP5: compatibilidad y agrupacion de 3 viajes iguales + 1 lejano
    autos = pd.DataFrame({
        "lat_o": [-10.90, -10.901, -10.902, -10.95], "lon_o": [-37.07] * 3 + [-37.10],
        "lat_d": [-10.92, -10.921, -10.922, -10.99], "lon_d": [-37.05] * 3 + [-37.00],
        "hora_dia": [7.0, 7.1, 7.2, 18.0],
        "dist_km": [3.0, 3.1, 3.0, 9.0],
        "fecha": [pd.Timestamp("2014-09-13").date()] * 4,
    }, index=[10, 11, 12, 13])
    res, asign, comp = evaluar_carpooling(autos, 1.0, 30, 4, False)
    assert comp[0, 1] and comp[0, 2] and not comp[0, 3]
    assert res["autos_con_carpooling"] == 2 and res["autos_retirados"] == 2
    assert abs(res["km_ahorrados"] - (3.0 + 3.1 + 3.0 - 3.1)) < 1e-9
    print("CP5 OK  3 viajes similares se agrupan; el viaje lejano queda solo")

    # CP6: la ocupacion maxima se respeta
    res2, asign2, _ = evaluar_carpooling(autos, 1.0, 30, 2, False)
    assert asign2["tam_grupo"].max() <= 2
    print("CP6 OK  ocupacion maxima respetada")

    # CP7: diferencia horaria circular (23:50 y 00:10 -> 20 min)
    assert abs(float(diferencia_horaria_min(23 + 50 / 60, 10 / 60)) - 20) < 1e-6
    print("CP7 OK  diferencia horaria circular")

    print("Todas las pruebas pasaron.\n")


# ----------------------------------------------------------------------------
# PROGRAMA PRINCIPAL
# ----------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Analisis de carpooling en Aracaju (Go!Track)")
    ap.add_argument("--tests", action="store_true", help="solo ejecuta los casos de prueba")
    ap.add_argument("--show", action="store_true", help="muestra las graficas en pantalla")
    ap.add_argument("--radio", type=float, default=RADIO_KM, help="radio origen/destino (km)")
    ap.add_argument("--ventana", type=float, default=VENTANA_MIN, help="ventana de salida (min)")
    ap.add_argument("--ocupacion", type=int, default=OCUPACION, help="personas por auto")
    ap.add_argument("--mismo-dia", action="store_true", help="solo compartir viajes del mismo dia")
    args = ap.parse_args()

    if args.tests:
        ejecutar_pruebas()
        return

    import matplotlib
    if not args.show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    DIR_SALIDAS.mkdir(exist_ok=True)

    # --- Carga y calculos ---
    puntos = cargar_puntos()
    tracks = cargar_tracks()
    p = calcular_por_punto(puntos)
    r = resumen_por_ruta(p)
    r = r.join(tracks.set_index("id")[["modo", "id_android", "linha", "rating_bus"]])
    print(f"Puntos GPS: {len(puntos)} | Rutas: {len(r)} | "
          f"Auto: {(r['modo'] == 'Auto').sum()} | Autobus: {(r['modo'] == 'Autobus').sum()}")

    # --- Limpieza ---
    p, r = limpiar(p, r)
    print(f"Rutas despues de limpiar: {len(r)} "
          f"(Auto: {(r['modo'] == 'Auto').sum()}, Autobus: {(r['modo'] == 'Autobus').sum()})")

    print("\n--- ESTADISTICAS POR MODO ---")
    est = r.groupby("modo")[["dist_km", "seg", "vel_kmh"]].describe().T
    print(est.round(2).to_string())

    # --- Exploratorio ---
    terc = graficas_exploratorias(p, r, show=args.show)
    print("\nVelocidad media por tercio (km/h):")
    print((terc * 3.6).describe().round(2).to_string())
    mapa_interactivo(p, r)

    # --- Carpooling ---
    autos = r[r["modo"] == "Auto"]
    res, asign, comp = evaluar_carpooling(autos, args.radio, args.ventana,
                                          args.ocupacion, args.mismo_dia)
    print(f"\n--- CARPOOLING (radio {args.radio} km, ventana {args.ventana} min, "
          f"{args.ocupacion} personas/auto, mismo dia: {args.mismo_dia}) ---")
    for k, v in res.items():
        print(f"{k:<26}: {v:,.2f}")

    sens = analisis_sensibilidad(autos, args.ocupacion, args.mismo_dia)
    graficas_carpooling(autos, res, asign, sens, show=args.show)

    # --- Comparacion ---
    tabla, ctx = comparar_alternativas(r, tracks, res, args.ocupacion)
    print("\n--- COMPARACION DE INICIATIVAS ---")
    print(tabla.round(2).to_string(index=False))
    print("\nContexto del transporte publico en la muestra:")
    for k, v in ctx.items():
        print(f"{k:<26}: {v:,.2f}")

    # --- Resultados a disco ---
    r.to_csv(DIR_SALIDAS / "resumen_rutas.csv")
    asign.to_csv(DIR_SALIDAS / "grupos_carpooling.csv")
    sens.to_csv(DIR_SALIDAS / "sensibilidad.csv", index=False)
    tabla.to_csv(DIR_SALIDAS / "comparacion_iniciativas.csv", index=False)
    pd.Series(res).to_csv(DIR_SALIDAS / "impacto_carpooling.csv", header=["valor"])
    print(f"\nResultados guardados en: {DIR_SALIDAS}")

    if args.show:
        plt.show()


if __name__ == "__main__":
    main()