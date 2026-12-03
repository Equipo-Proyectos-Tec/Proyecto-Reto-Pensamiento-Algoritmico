import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

ruta_csv = "CSVS/go_track_tracks.csv"   # cambia la ruta si hace falta
df = pd.read_csv(ruta_csv)

excluidas = [
    # Manualmente
    31, 51, 38039, 38018, 54, 55, 56,
    # Menos de 100 metros
    61, 65, 67, 70, 99, 145, 157, 158, 173, 180, 206, 207, 209,
    37949, 37967, 37973, 37979, 37995, 38031, 38069, 38084, 38092,
    # Menos de 100 metros y menos de 30 segundos
    10, 14, 63, 71, 78, 146, 148, 155, 159, 171, 177, 179, 190, 205,
    37971, 37972, 37982, 37983, 37990, 37993, 37998, 38030, 38090,
]
f = df[~df["id"].isin(excluidas)].copy()
print("Recorridos después de filtrar:", len(f))   # debe dar 111

# Variables nuevas
f["modo"] = f["car_or_bus"].map({1: "Auto", 2: "Autobús"})
f["min_km"] = f["time"] * 60 / f["distance"]      # minutos por km

# Nota: rating_bus y rating_weather = 0 significa "sin evaluación" (nulo)
f["rating_bus"] = f["rating_bus"].replace(0, np.nan)
f["rating_weather"] = f["rating_weather"].replace(0, np.nan)

colores = {"Auto": "#4C78A8", "Autobús": "#F58518"}

tabla4 = f.groupby("modo").agg(
    n=("id", "count"),
    vel_media=("speed", "mean"),
    vel_mediana=("speed", "median"),
    vel_std=("speed", "std"),
    dist_mediana=("distance", "median"),
    dur_mediana_min=("time", lambda s: s.median() * 60),
    min_km_mediana=("min_km", "median"),
    rating_prom=("rating", "mean"),
).round(2)
print(tabla4.T)

fig, ax = plt.subplots(figsize=(6, 4))
datos = [f[f["modo"] == m]["speed"] for m in colores]
ax.boxplot(datos, tick_labels=list(colores), showmeans=True)
ax.set_ylabel("Velocidad promedio (km/h)")
ax.set_title("Velocidad promedio por tipo de transporte")
plt.tight_layout()
plt.savefig("fig3_velocidad_auto_vs_bus.png", dpi=200)
plt.show()

pct = pd.crosstab(f["modo"], f["rating"], normalize="index") * 100
print(pct.round(1))   # Tabla 5 (en porcentaje)

fig, ax = plt.subplots(figsize=(6, 4))
x = np.arange(3)
ancho = 0.38
for i, m in enumerate(colores):
    ax.bar(x + (i - 0.5) * ancho, pct.loc[m], ancho, label=m, color=colores[m])
ax.set_xticks(x)
ax.set_xticklabels(["1 = Malo", "2 = Normal", "3 = Bueno"])
ax.set_ylabel("% de recorridos")
ax.set_title("Percepción del tráfico por tipo de transporte")
ax.legend()
plt.tight_layout()
plt.savefig("fig4_rating_trafico.png", dpi=200)
plt.show()

g = f.groupby("rating")[["speed", "time"]].mean()
etiquetas = ["Malo", "Normal", "Bueno"]

fig, ax = plt.subplots(1, 2, figsize=(8, 4))
ax[0].bar(etiquetas, g["speed"], color="#54A24B")
ax[0].set_ylabel("km/h")
ax[0].set_title("Velocidad promedio")
ax[1].bar(etiquetas, g["time"] * 60, color="#B279A2")
ax[1].set_ylabel("minutos")
ax[1].set_title("Duración promedio")
fig.suptitle("Rating de tráfico vs. velocidad y duración")
plt.tight_layout()
plt.savefig("fig5_rating_vs_velocidad_tiempo.png", dpi=200)
plt.show()

fig, ax = plt.subplots(figsize=(6, 4))
for m in colores:
    s = f[f["modo"] == m]
    ax.scatter(s["distance"], s["speed"], label=m, color=colores[m], alpha=0.7)
ax.set_xlabel("Distancia (km)")
ax.set_ylabel("Velocidad promedio (km/h)")
ax.set_title("Distancia vs. velocidad")
ax.legend()
plt.tight_layout()
plt.savefig("fig6_distancia_vs_velocidad.png", dpi=200)
plt.show()

print(f[["speed", "time", "distance", "rating"]].corr().round(2))

tabla6 = f.groupby("id_android").agg(
    recorridos=("id", "count"),
    vel_prom=("speed", "mean"),
    dist_prom=("distance", "mean"),
    rating_prom=("rating", "mean"),
).round(2).sort_values("recorridos", ascending=False)
print(tabla6.head(6))