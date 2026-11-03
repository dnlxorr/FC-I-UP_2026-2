"""
Mapa de temperatura de una placa — interfaz web interactiva (Dash + Plotly).
Sensor: Pt100 + AD620 (el Arduino envía voltaje)  o  termocupla (el Arduino envía °C).

Flujo de medición:
  1. Pon el sensor en un punto de la placa y haz clic en ese punto del mapa 2D.
  2. Espera a que diga ESTABLE: el punto se registra solo (REGISTRO_AUTOMATICO = True).
     Si prefieres hacerlo a mano, desmarca el registro automático y pulsa Enter o el botón.
  3. Mueve el sensor al siguiente punto y repite.  Ctrl+Z deshace el último punto.

A partir de 3 puntos se dibuja el terreno 3D (superficie suave que pasa por los puntos medidos).

Archivos:
  - mapeo_pt100_web.py     : este archivo
  - calibracion_pt100.py   : solo si SENSOR = "pt100" (voltaje -> temperatura, GUM)

Requisitos:  pip install -U dash plotly numpy pandas scipy pyserial
Ejecuta este archivo y se abre el navegador en http://127.0.0.1:8050
"""

import re
import threading
import time
import traceback
import webbrowser
from collections import deque
from types import SimpleNamespace

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dash import Dash, Input, Output, State, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate
from scipy.interpolate import RBFInterpolator
from scipy.spatial.distance import cdist

# ----------------------------------------------------------------------
# CONFIGURACIÓN
# ----------------------------------------------------------------------
LARGO_X = 20.0           # cm, dimensión de la placa en x
LARGO_Y = 20.0           # cm, dimensión de la placa en y

# Qué sensor usas:
#   "pt100"      : el Arduino envía el voltaje del AD620 (en V); se convierte con calibracion_pt100.py
#   "termocupla" : el Arduino envía la temperatura ya en °C (p. ej. MAX6675 / MAX31855), una por línea
SENSOR = "pt100"
INCERT_TERMOCUPLA = 2.0  # °C, incertidumbre expandida (k = 2) del instrumento; solo "termocupla"

# De dónde salen las lecturas:
#   "simulado": sensor virtual que se mueve a donde haces clic (para probar sin hardware)
#   "serial"  : el Arduino envía una lectura por línea
#   "manual"  : haces clic y escribes lo que marca el instrumento
MODO = "serial"
PUERTO = "COM3"          # Linux: "/dev/ttyUSB0"
BAUDIOS = 9600

REGISTRO_AUTOMATICO = True   # registra el punto solo cuando la lectura se estabiliza
N_LECTURAS = 10          # lecturas que se promedian en cada punto
FRECUENCIA_HZ = 10       # lecturas por segundo (igual al delay del Arduino; MAX6675: ~4)
N_VENTANA = 40           # lecturas recientes con las que se juzga el equilibrio térmico
UMBRAL_DERIVA_C = 0.5    # °C: una deriva menor que esto se considera "estable" aunque el ruido sea ínfimo
RADIO_REEMPLAZO = 0.5    # cm: registrar a menos de esto de un punto previo lo reemplaza
ARCHIVO_CSV = "mediciones_mapa.csv"
SEG_SIN_DATOS = 3.0      # s sin lecturas válidas antes de avisar que el Arduino no responde

PUERTO_WEB = 8050
INTERVALO_UI_MS = 500    # cada cuánto se refresca el panel en vivo
N_GRID = 61              # celdas por lado de la superficie 3D (0.33 cm/celda con 20 cm)
N_CLIC = 51              # celdas de la rejilla invisible que recibe los clics del mapa 2D
PASO_MALLA = 1.0         # cm entre líneas de la malla 3D

# Solo para MODO = "simulado"
RUIDO_SIM = 0.012 if SENSOR == "pt100" else 0.25   # ruido de cada lectura (V o °C)
TAU_SIM = 1.5            # s, constante de tiempo térmica del sensor virtual

PALETAS = ["Jet", "Turbo", "Rainbow", "Inferno", "Plasma", "Viridis"]
UNIDAD = "V" if SENSOR == "pt100" else "°C"

# Rejilla donde se evalúa la superficie (se calcula una sola vez)
GX = np.linspace(0, LARGO_X, N_GRID)
GY = np.linspace(0, LARGO_Y, N_GRID)
MALLA = np.column_stack([a.ravel() for a in np.meshgrid(GX, GY)])
GX_L, GY_L = np.round(GX, 3).tolist(), np.round(GY, 3).tolist()

# Rejilla de captura de clics (un Heatmap transparente: no usa WebGL, ver figura_2d)
CLIC_X = np.round(np.linspace(0, LARGO_X, N_CLIC), 3).tolist()
CLIC_Y = np.round(np.linspace(0, LARGO_Y, N_CLIC), 3).tolist()
CLIC_Z = np.zeros((N_CLIC, N_CLIC)).tolist()

# Presets de cámara para el 3D: la clave es el valor del RadioItems.
CAMARAS = {
    "montana": dict(eye=dict(x=1.7, y=-1.7, z=1.00)),   # 45°, ideal para ver "montañas"
    "aerea":   dict(eye=dict(x=0.9, y=-0.9, z=2.00)),   # casi cenital, patrón global
    "perfil":  dict(eye=dict(x=2.2, y=-0.3, z=0.40)),   # de lado, silueta del relieve
}


def campo_simulado(x, y):
    """Placa simulada: fondo a 25 °C con un punto caliente."""
    cx, cy, sigma = 0.6 * LARGO_X, 0.4 * LARGO_Y, 4.0
    return 25.0 + 60.0 * np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * sigma ** 2))


def fmt_lect(v):
    """Formatea una lectura cruda con su unidad."""
    return f"{v:.4f} V" if SENSOR == "pt100" else f"{v:.2f} °C"


_NUM = re.compile(r"[-+]?(?:\d+[.,]?\d*|[.,]\d+)(?:[eE][-+]?\d+)?")


def parsear_linea(linea):
    """Número que contiene una línea del Arduino, o None si no hay uno válido.

    Acepta "0.712", "0,712", "V = 0.712", "Pt100: 0.712 V"...  Rechaza nan/inf.
    """
    try:
        x = float(linea.replace(",", "."))
    except ValueError:
        m = _NUM.search(re.split(r"[:=]", linea)[-1])
        if not m:
            return None
        x = float(m.group().replace(",", "."))
    return x if np.isfinite(x) else None


# ----------------------------------------------------------------------
# SENSOR
# ----------------------------------------------------------------------
class CalTermocupla:
    """Sustituto de `Calibracion` cuando el Arduino ya entrega la temperatura en °C."""
    pendiente = 1.0
    ordenada = 0.0

    def voltaje_a_temperatura(self, v):
        return float(v) if -200.0 <= v <= 1350.0 else float("nan")

    def incertidumbre_expandida_T(self, s, n):
        return float(2.0 * np.hypot(s / np.sqrt(n), 0.5 * INCERT_TERMOCUPLA))

    def diagnostico(self):
        print(f"Termocupla: lectura directa en °C, incertidumbre del instrumento "
              f"± {INCERT_TERMOCUPLA} °C (k = 2).")


def crear_calibracion():
    if SENSOR == "termocupla":
        return CalTermocupla()
    from calibracion_pt100 import Calibracion
    return Calibracion()


# ----------------------------------------------------------------------
# INTERPOLACIÓN
# ----------------------------------------------------------------------
def interpolar(pts, T):
    """Superficie suave que pasa por los puntos medidos, definida sobre TODA la placa.

    - Zona medida: spline de placa delgada (terreno liso y continuo).
    - Lejos de cualquier medición: se mezcla con una media ponderada por distancia
      para que el spline no se dispare donde no hay datos.
    - Se acota a [T mín, T máx] más un margen pequeño.
    """
    d = cdist(MALLA, pts)                       # (celdas x puntos), sin temporales 3D
    w = 1.0 / np.maximum(d, 1e-9) ** 2
    idw = (w * T).sum(axis=1) / w.sum(axis=1)
    try:
        tps = RBFInterpolator(pts, T, kernel="thin_plate_spline", smoothing=1e-3)(MALLA)
    except Exception:                           # p. ej. puntos alineados: el spline es singular
        return np.round(idw.reshape(N_GRID, N_GRID), 2)

    cerca = np.exp(-(d.min(axis=1) / (0.3 * np.hypot(LARGO_X, LARGO_Y))) ** 4)
    Z = cerca * tps + (1.0 - cerca) * idw
    margen = max(0.05 * float(T.max() - T.min()), 0.5)
    return np.round(np.clip(Z, T.min() - margen, T.max() + margen).reshape(N_GRID, N_GRID), 2)


# ----------------------------------------------------------------------
# ESTADO DE LA MEDICIÓN
# ----------------------------------------------------------------------
class Estado:
    def __init__(self, cal):
        assert N_VENTANA >= N_LECTURAS, "N_VENTANA debe ser >= N_LECTURAS"
        self.cal = cal
        self.lock = threading.RLock()
        self.lock_grilla = threading.Lock()
        self.puntos = []
        self.buffer = deque(maxlen=N_VENTANA)
        self.live = None
        self.pos = None
        self.registrado = False
        self.auto = REGISTRO_AUTOMATICO
        self.T_sensor = 25.0
        self.version = 0          # cambia cuando cambian los PUNTOS (clave de la caché de la superficie)
        self.rev = 0              # cambia cuando hay algo que redibujar (puntos o posición del sensor)
        self.mensaje, self.n_msg = "Coloca el sensor y haz clic en el mapa 2D donde está.", 0
        self.ser = None
        self.error = None         # último problema de comunicación (se muestra en el panel)
        self.t_ultima = time.time()
        self.ultima_mala = None   # última línea del Arduino que no se pudo interpretar
        self._grilla = (-1, None)

    def decir(self, texto):
        self.mensaje = texto
        self.n_msg += 1

    # ---- puerto serie ------------------------------------------------
    def abrir_serial(self):
        """Abre el puerto; devuelve True si lo logra. No lanza excepciones."""
        try:
            import serial
            self.ser = serial.Serial(PUERTO, BAUDIOS, timeout=0.1)
            time.sleep(2)                       # el Arduino se reinicia al abrir el puerto
            self.ser.reset_input_buffer()
            self.ser.readline()                 # descarta una posible línea cortada
            self.error = None
            return True
        except Exception as e:
            self.ser = None
            self.error = f"No se pudo abrir {PUERTO}: {e}"
            return False

    def diagnostico_serial(self, segundos=3.0):
        """Muestra por consola lo que llega del Arduino y cómo se interpreta (ayuda a depurar)."""
        print(f"Escuchando {PUERTO} a {BAUDIOS} baudios durante {segundos:.0f} s…")
        t0, n = time.time(), 0
        while time.time() - t0 < segundos and n < 6:
            linea = self.ser.readline().decode(errors="ignore").strip()
            if linea:
                n += 1
                print(f"   recibido: {linea!r:28} -> {parsear_linea(linea)}")
        if n == 0:
            print("   AVISO: no llegó nada. Revisa baudios, cable, que el sketch haga Serial.println() "
                  "y que el Monitor Serie de Arduino esté cerrado.")

    # ---- lectura -----------------------------------------------------
    def leer(self):
        nuevo = False
        if MODO == "simulado":
            T_campo = campo_simulado(*self.pos) if self.pos else 25.0
            self.T_sensor += (T_campo - self.T_sensor) * (1 - np.exp(-1.0 / (FRECUENCIA_HZ * TAU_SIM)))
            v = self.cal.pendiente * self.T_sensor + self.cal.ordenada
            self.buffer.append(v + np.random.normal(0, RUIDO_SIM))
            nuevo = True
        elif MODO == "serial":
            if self.ser is None and not self.abrir_serial():
                return
            try:
                while self.ser.in_waiting:
                    linea = self.ser.readline().decode(errors="ignore").strip()
                    if not linea:
                        continue
                    x = parsear_linea(linea)
                    if x is None:
                        self.ultima_mala = linea
                    else:
                        self.buffer.append(x)
                        nuevo = True
            except OSError as e:                # cable desconectado, puerto tomado por otro programa…
                self.error = f"Se perdió la conexión con {PUERTO}: {e}"
                try:
                    self.ser.close()
                except Exception:
                    pass
                self.ser = None
                return
        if nuevo:
            self.t_ultima = time.time()
            self.error = None
            self.live = self._estadisticas()

    def _estadisticas(self):
        n = len(self.buffer)
        if n < N_LECTURAS:
            return None
        v = np.array(self.buffer)
        lect = v[-N_LECTURAS:]
        media, s = float(lect.mean()), float(lect.std(ddof=1))
        estable, deriva = None, 0.0
        if n == N_VENTANA:
            a, b = v[: N_VENTANA // 2], v[N_VENTANA // 2:]
            d = float(b.mean() - a.mean())
            se = float(np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b)))
            # Estable si la deriva entre mitades no supera el ruido (2 se) NI un umbral práctico:
            # con lecturas casi sin ruido, 2 se tiende a 0 y nunca se alcanzaría el equilibrio.
            tol = max(2.0 * se, UMBRAL_DERIVA_C * self.cal.pendiente)
            estable, deriva = bool(abs(d) <= tol), d / self.cal.pendiente
        return dict(V=media, s=s, n=N_LECTURAS, estable=estable, deriva=float(deriva),
                    T=self.cal.voltaje_a_temperatura(media),
                    U=self.cal.incertidumbre_expandida_T(s, N_LECTURAS))

    def auto_registro(self):
        if (self.auto and self.pos is not None and not self.registrado
                and self.live and self.live["estable"] is True):
            self.registrar()

    # ---- acciones del usuario ---------------------------------------
    def marcar(self, x, y):
        self.pos = (round(float(x), 2), round(float(y), 2))
        self.registrado = False
        self.buffer.clear()
        self.live = None
        self.rev += 1
        self.decir(f"Sensor en ({self.pos[0]:.1f}, {self.pos[1]:.1f}) cm. "
                   + ("Escribe las lecturas y pulsa Enter." if MODO == "manual"
                      else "Esperando lecturas estables…"))

    def registrar(self, texto_manual=None):
        if self.pos is None:
            return self.decir("Primero haz clic en el mapa 2D donde está el sensor.")
        if MODO == "manual":
            try:
                lect = np.array((texto_manual or "").replace(",", ".").split(), dtype=float)
            except ValueError:
                lect = np.array([])
            if len(lect) < 2:
                return self.decir(f"Escribe al menos 2 lecturas ({UNIDAD}) separadas por espacio.")
            v, s, n, estable = float(lect.mean()), float(lect.std(ddof=1)), len(lect), None
        else:
            if self.live is None:
                return self.decir("Aún no hay suficientes lecturas del sensor: espera un momento.")
            v, s, n, estable = (self.live[k] for k in ("V", "s", "n", "estable"))

        T = self.cal.voltaje_a_temperatura(v)
        if np.isnan(T):
            return self.decir(f"{fmt_lect(v)} está fuera del rango del sensor: no se registra.")
        U = self.cal.incertidumbre_expandida_T(s, n)
        x, y = self.pos
        punto = dict(x=x, y=y, V=v, s_V=s, n=n, T=T, U=U, estable=estable)

        for i, p in enumerate(self.puntos):
            if np.hypot(p["x"] - x, p["y"] - y) < RADIO_REEMPLAZO:
                self.puntos[i] = punto
                break
        else:
            self.puntos.append(punto)

        self.registrado = True
        aviso_csv = self._cambio_puntos()
        aviso = " ¡Sin equilibrio térmico!" if estable is False else ""
        self.decir(f"Registrado: T = {T:.1f} ± {U:.1f} °C en ({x:.1f}, {y:.1f}) cm.{aviso} "
                   f"Mueve el sensor y haz clic en el siguiente punto.{aviso_csv}")
        print(f"Punto ({x:5.1f}, {y:5.1f}) cm -> {fmt_lect(v)} -> T = {T:.2f} ± {U:.2f} °C{aviso}")

    def deshacer(self):
        if self.puntos:
            self.puntos.pop()
            self.decir("Último punto eliminado." + self._cambio_puntos())

    def limpiar(self):
        self.puntos.clear()
        self.decir("Se borraron todos los puntos." + self._cambio_puntos())

    def _cambio_puntos(self):
        """Avisa de que los puntos cambiaron y guarda el CSV. Devuelve un aviso si no pudo guardar."""
        self.version += 1
        self.rev += 1
        try:
            self.dataframe().to_csv(ARCHIVO_CSV, index=False)
            return ""
        except OSError as e:     # típico en Windows: el CSV está abierto en Excel
            return f" (¡No se pudo guardar {ARCHIVO_CSV}: {e.strerror or e}! Ciérralo si está abierto.)"

    def dataframe(self):
        df = pd.DataFrame(self.puntos, columns=["x", "y", "V", "s_V", "n", "T", "U", "estable"])
        if SENSOR == "termocupla":
            df = df.rename(columns={"V": "lectura_C", "s_V": "s_lectura_C"})
        return df

    # ---- vistas para la interfaz -------------------------------------
    def vista(self):
        with self.lock:
            sin_datos = MODO != "manual" and (time.time() - self.t_ultima) > SEG_SIN_DATOS
            return SimpleNamespace(
                version=self.version, rev=self.rev, puntos=tuple(self.puntos), pos=self.pos,
                live=self.live, n_buf=len(self.buffer), registrado=self.registrado,
                mensaje=self.mensaje, n_msg=self.n_msg, error=self.error,
                sin_datos=sin_datos, ultima_mala=self.ultima_mala)

    def grilla(self, v):
        """Superficie interpolada, calculada una sola vez por versión de los puntos."""
        with self.lock_grilla:
            if self._grilla[0] == v.version:
                return self._grilla[1]
            Z = None
            if len(v.puntos) >= 3:
                pts = np.array([[p["x"], p["y"]] for p in v.puntos], dtype=float)
                Z = interpolar(pts, np.array([p["T"] for p in v.puntos], dtype=float))
            self._grilla = (v.version, Z)
            return Z


# ----------------------------------------------------------------------
# FIGURAS
# ----------------------------------------------------------------------
FONDO = "rgba(0,0,0,0)"
TEXTO = "#cbd5e1"
REJILLA = "#2a3550"
ACENTO = "#22d3ee"

TEMAS_3D = {
    True: dict(papel="#cfe0f3", pared="#e9f2fc", rejilla="#7d9fd4", texto="#1d3557",
               malla="rgba(15,23,42,0.45)", punto="#0f172a", borde_punto="#ffffff",
               barra="#0f172a", aviso="#475569"),
    False: dict(papel=FONDO, pared=None, rejilla=REJILLA, texto=TEXTO,
                malla="rgba(255,255,255,0.35)", punto="#ffffff", borde_punto="#0f172a",
                barra="#e2e8f0", aviso="#64748b"),
}


def rango_color(T):
    cmin, cmax = float(np.min(T)), float(np.max(T))
    return cmin, (cmax if cmax - cmin >= 1.0 else cmin + 1.0)


def rango_z(v, Z):
    if not v.puntos:
        zlo, zhi = 20.0, 30.0
    else:
        T = np.array([p["T"] for p in v.puntos])
        U = np.array([p["U"] for p in v.puntos])
        zlo, zhi = float(np.min(T - U)), float(np.max(T + U))
        if Z is not None:
            zlo, zhi = min(zlo, float(Z.min())), max(zhi, float(Z.max()))
    pad = 0.06 * max(zhi - zlo, 1.0)
    return zlo - pad, zhi + pad


def paso_agradable(rango, n=12):
    crudo = max(rango, 1e-9) / n
    mag = 10 ** np.floor(np.log10(crudo))
    return next((float(m * mag) for m in (1, 2, 2.5, 5, 10) if crudo <= m * mag), float(10 * mag))


def figura_2d(v, Z, paleta, opts):
    fig = go.Figure()
    T = [p["T"] for p in v.puntos]
    cmin, cmax = rango_color(T) if T else (20.0, 30.0)

    # Captura de clics: Heatmap transparente (SVG/canvas 2D). Sustituye al Scattergl de
    # 3721 puntos: no abre un contexto WebGL extra y se dibuja como una sola imagen.
    fig.add_trace(go.Heatmap(
        x=CLIC_X, y=CLIC_Y, z=CLIC_Z, showscale=False, hoverinfo="none",
        colorscale=[[0, "rgba(0,0,0,0)"], [1, "rgba(0,0,0,0)"]]))

    if Z is not None:
        # zsmooth="fast": el navegador escala la imagen. "best" interpola píxel a píxel en JavaScript
        # y es lento; aquí no aporta nada porque Z ya es una superficie suave (spline).
        fig.add_trace(go.Heatmap(
            x=GX_L, y=GY_L, z=Z.tolist(), colorscale=paleta, zmin=cmin, zmax=cmax,
            zsmooth="fast", hoverinfo="skip",
            colorbar=dict(title=dict(text="°C", font=dict(color=TEXTO)),
                          tickfont=dict(color=TEXTO), thickness=14, len=0.85)))
        fig.add_trace(go.Contour(
            x=GX_L, y=GY_L, z=Z.tolist(), contours_coloring="none", ncontours=14,
            showscale=False, line=dict(color="rgba(255,255,255,0.45)", width=1),
            hoverinfo="skip"))
    else:
        fig.add_annotation(text="Registra al menos 3 puntos<br>para ver el mapa interpolado",
                           xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False,
                           font=dict(color="#64748b", size=14))

    if v.puntos:
        fig.add_trace(go.Scatter(
            x=[p["x"] for p in v.puntos], y=[p["y"] for p in v.puntos], mode="markers+text",
            text=[f"{t:.1f}" for t in T] if "etiquetas" in opts else None,
            textposition="top center",
            textfont=dict(color="white", size=12),
            marker=dict(size=13, color=T, colorscale=paleta, cmin=cmin, cmax=cmax,
                        line=dict(color="white", width=1.6)),
            hoverinfo="skip"))

    if v.pos is not None:
        fig.add_trace(go.Scatter(x=[v.pos[0]], y=[v.pos[1]], mode="markers",
                                 marker=dict(symbol="x-thin-open", size=22, color=ACENTO,
                                             line=dict(color=ACENTO, width=3)),
                                 hoverinfo="skip"))

    mx, my = 0.04 * LARGO_X, 0.04 * LARGO_Y
    fig.update_layout(
        showlegend=False, paper_bgcolor=FONDO, plot_bgcolor="#0e1628", font=dict(color=TEXTO),
        margin=dict(l=50, r=10, t=10, b=45), clickmode="event", dragmode=False, uirevision="2d",
        xaxis=dict(title="x (cm)", range=[-mx, LARGO_X + mx], gridcolor=REJILLA, zeroline=False,
                   constrain="domain", fixedrange=True),
        yaxis=dict(title="y (cm)", range=[-my, LARGO_Y + my], gridcolor=REJILLA, zeroline=False,
                   scaleanchor="x", scaleratio=1, constrain="domain", fixedrange=True),
        shapes=[dict(type="rect", x0=0, y0=0, x1=LARGO_X, y1=LARGO_Y,
                     line=dict(color=ACENTO, width=2))])
    return fig


def figura_3d(v, Z, paleta, opts, vista="montana"):
    """Terreno 3D tipo 'montaña': superficie continua con relieve, isolíneas y sombras."""
    claro = "claro" in opts
    c = TEMAS_3D[claro]
    fig = go.Figure()
    zlo, zhi = rango_z(v, Z)
    T = np.array([p["T"] for p in v.puntos])
    U = np.array([p["U"] for p in v.puntos])
    cmin, cmax = rango_color(T) if len(T) else (20.0, 30.0)

    # Traza invisible que ancla la caja 3D cuando aún no hay puntos
    fig.add_trace(go.Scatter3d(x=[0, LARGO_X], y=[0, LARGO_Y], z=[zlo, zhi], mode="markers",
                               marker=dict(size=1, color="rgba(0,0,0,0)"), hoverinfo="skip"))

    if Z is not None:
        # Malla (líneas x=cte e y=cte sobre la superficie) e isolíneas coloreadas.
        linea = dict(show="malla" in opts, start=0, end=max(LARGO_X, LARGO_Y),
                     size=PASO_MALLA, color=c["malla"], width=1,
                     usecolormap=False, highlight=False)
        paso = paso_agradable(cmax - cmin)
        t0, t1 = np.ceil(cmin / paso) * paso, np.floor(cmax / paso) * paso
        proyectar_paredes = "paredes" in opts
        isoterma = dict(
            show=bool("isotermas" in opts and t1 >= t0), usecolormap=True,
            start=float(t0), end=float(max(t1, t0)), size=paso, width=2,
            project=dict(z=True, x=proyectar_paredes, y=proyectar_paredes),
            highlight=False)
        hover = (dict(hovertemplate="x = %{x:.1f} cm<br>y = %{y:.1f} cm<br>T = %{z:.1f} °C"
                                    "<extra></extra>") if "hover" in opts else dict(hoverinfo="skip"))

        fig.add_trace(go.Surface(
            x=GX_L, y=GY_L, z=Z.tolist(), colorscale=paleta, cmin=cmin, cmax=cmax,
            lighting=dict(ambient=0.42, diffuse=0.90, specular=0.15, roughness=0.50, fresnel=0.10),
            lightposition=dict(x=-1800, y=-2800, z=5500),
            contours=dict(x=linea, y=linea, z=isoterma),
            colorbar=dict(title=dict(text="°C", font=dict(color=c["texto"])),
                          tickfont=dict(color=c["texto"]), thickness=14, len=0.7, x=0.97),
            **hover))

        if "base" in opts:
            fig.add_trace(go.Surface(
                x=GX_L, y=GY_L, z=np.full(Z.shape, round(zlo + 0.004 * (zhi - zlo), 3)).tolist(),
                surfacecolor=Z.tolist(), colorscale=paleta, cmin=cmin, cmax=cmax,
                showscale=False, hoverinfo="skip",
                lighting=dict(ambient=1.0, diffuse=0.0, specular=0.0)))

    if v.puntos:
        etiquetas = "etiquetas" in opts
        fig.add_trace(go.Scatter3d(
            x=[p["x"] for p in v.puntos], y=[p["y"] for p in v.puntos], z=T.tolist(),
            mode="markers+text" if etiquetas else "markers",
            text=[f"{t:.1f}" for t in T] if etiquetas else None,
            textposition="top center", textfont=dict(color=c["punto"], size=12),
            marker=dict(size=5, color=c["punto"], line=dict(color=c["borde_punto"], width=1.5)),
            error_z=dict(type="data", array=U.tolist(), visible=True, color=c["barra"],
                         thickness=2.5, width=4) if "barras" in opts else None,
            hovertemplate="T = %{z:.1f} °C<br>(%{x:.1f}, %{y:.1f}) cm<extra></extra>"))

    eje = dict(showbackground=claro, gridcolor=c["rejilla"], zerolinecolor=c["rejilla"],
               tickfont=dict(color=c["texto"]), color=c["texto"], showspikes=False)
    if claro:
        eje["backgroundcolor"] = c["pared"]

    # scene.uirevision: conserva la cámara que tú giraste con el ratón mientras no cambies de preset
    # (al pulsar Montaña/Aérea/Perfil la revisión cambia y la cámara vuelve a la posición del preset).
    fig.update_layout(
        showlegend=False, paper_bgcolor=c["papel"], font=dict(color=c["texto"]),
        margin=dict(l=0, r=0, t=10, b=0),
        scene=dict(
            uirevision=f"camara-{vista}",
            xaxis=dict(title="x (cm)", range=[0, LARGO_X], **eje),
            yaxis=dict(title="y (cm)", range=[0, LARGO_Y], **eje),
            zaxis=dict(title="T (°C)", range=[zlo, zhi], **eje),
            aspectmode="manual",
            aspectratio=dict(x=1, y=LARGO_Y / LARGO_X, z=0.6),
            camera=CAMARAS.get(vista, CAMARAS["montana"]),
            bgcolor=c["papel"]))
    if Z is None:
        fig.add_annotation(text="Registra al menos 3 puntos<br>para ver el terreno 3D",
                           xref="paper", yref="paper", x=0.5, y=0.05, showarrow=False,
                           font=dict(color=c["aviso"], size=14))
    return fig


# ----------------------------------------------------------------------
# PANEL LATERAL
# ----------------------------------------------------------------------
def panel_vivo(v):
    if MODO == "manual":
        return [html.Div("MODO MANUAL", className="etiqueta"),
                html.Div(f"Clic en el mapa y escribe las lecturas ({UNIDAD}).", className="sub")]
    if v.sin_datos:
        detalle = v.error or ("No llegan lecturas válidas del Arduino."
                              + (f" Última línea no interpretada: {v.ultima_mala!r}" if v.ultima_mala else ""))
        return [html.Div("LECTURA EN VIVO", className="etiqueta"),
                html.Div("—", className="grande"),
                html.Div(detalle, className="sub"),
                html.Span("SIN DATOS", className="chip warn")]
    s = v.live
    if s is None or np.isnan(s["T"]):
        return [html.Div("LECTURA EN VIVO", className="etiqueta"),
                html.Div("—", className="grande"),
                html.Div(f"Acumulando lecturas ({v.n_buf}/{N_LECTURAS})", className="sub")]
    if v.registrado:
        chip = html.Span("REGISTRADO ✓", className="chip ok")
    elif s["estable"] is None:
        chip = html.Span(f"ACUMULANDO {v.n_buf}/{N_VENTANA}", className="chip idle")
    elif s["estable"]:
        chip = html.Span("ESTABLE", className="chip ok")
    else:
        chip = html.Span(f"EQUILIBRANDO ({s['deriva']:+.1f} °C)", className="chip warn")
    return [html.Div("LECTURA EN VIVO", className="etiqueta"),
            html.Div([f"{s['T']:.1f}", html.Span(" °C", className="unidad")], className="grande"),
            html.Div(f"± {s['U']:.1f} °C (k = 2)   ·   {fmt_lect(s['V'])}", className="sub"),
            chip]


def panel_sensor(v):
    return ("Sensor: sin ubicar" if v.pos is None
            else f"Sensor en x = {v.pos[0]:.1f} cm · y = {v.pos[1]:.1f} cm")


def panel_puntos(v):
    ps = v.puntos
    if not ps:
        return [html.Div("Aún no hay puntos registrados.", className="sub")]
    T = np.array([p["T"] for p in ps])
    U = np.array([p["U"] for p in ps])
    stats = html.Div([
        html.Div([html.Span(nombre), html.B(valor)], className="stat")
        for nombre, valor in (("Puntos", len(ps)), ("T máx", f"{T.max():.1f}"),
                              ("T mín", f"{T.min():.1f}"), ("ΔT", f"{T.max() - T.min():.1f}"),
                              ("U media", f"±{U.mean():.1f}"))], className="stats")
    filas = [html.Tr([html.Th("x"), html.Th("y"), html.Th("T (°C)"), html.Th("± U"), html.Th("")])]
    for p in ps[-8:][::-1]:
        filas.append(html.Tr([html.Td(f"{p['x']:.1f}"), html.Td(f"{p['y']:.1f}"),
                              html.Td(f"{p['T']:.1f}"), html.Td(f"{p['U']:.1f}"),
                              html.Td("⚠" if p["estable"] is False else "",
                                      title="Medido sin equilibrio térmico")]))
    return [stats, html.Table(filas, className="tabla")]


# ----------------------------------------------------------------------
# APLICACIÓN
# ----------------------------------------------------------------------
CSS = """
:root{--bg:#0b1220;--panel:#111a2e;--borde:#1f2b47;--texto:#e2e8f0;--tenue:#8a99b5;--acento:#22d3ee;}
html,body{margin:0;background:var(--bg);color:var(--texto);
  font-family:"Segoe UI",system-ui,-apple-system,sans-serif;}
.app{min-height:100vh;display:flex;flex-direction:column;}
.cabecera{display:flex;align-items:center;gap:14px;padding:14px 22px;
  background:linear-gradient(90deg,#0f1b34,#0b1220);border-bottom:1px solid var(--borde);}
.cabecera h1{font-size:20px;margin:0;font-weight:650;letter-spacing:.2px;}
.cabecera .sub{color:var(--tenue);font-size:13px;}
.badge{margin-left:auto;padding:4px 12px;border-radius:999px;font-size:12px;font-weight:600;
  background:rgba(34,211,238,.12);color:var(--acento);border:1px solid rgba(34,211,238,.35);}
.cuerpo{display:flex;gap:16px;padding:16px 22px;flex:1;align-items:flex-start;}
.lateral{width:340px;flex:none;display:flex;flex-direction:column;gap:14px;}
.graficas{flex:1;display:flex;gap:16px;min-width:0;}
.card{background:var(--panel);border:1px solid var(--borde);border-radius:14px;padding:14px 16px;}
.graf{flex:1;min-width:0;padding:10px 10px 4px 10px;}
.graf3d{flex:1.5;}
.graf h3{margin:2px 8px 4px;font-size:13px;font-weight:600;color:var(--tenue);
  text-transform:uppercase;letter-spacing:.8px;}
.etiqueta{font-size:11px;letter-spacing:1.2px;color:var(--tenue);font-weight:600;}
.grande{font-size:46px;font-weight:700;line-height:1.1;margin:4px 0 2px;}
.unidad{font-size:20px;color:var(--tenue);font-weight:500;}
.sub{color:var(--tenue);font-size:13px;}
.chip{display:inline-block;margin-top:10px;padding:4px 12px;border-radius:999px;font-size:12px;
  font-weight:700;letter-spacing:.5px;}
.chip.ok{background:rgba(34,197,94,.15);color:#4ade80;border:1px solid rgba(34,197,94,.4);}
.chip.warn{background:rgba(245,158,11,.15);color:#fbbf24;border:1px solid rgba(245,158,11,.4);}
.chip.idle{background:rgba(148,163,184,.12);color:#94a3b8;border:1px solid rgba(148,163,184,.3);}
.mensaje{font-size:13px;color:#cbd5e1;line-height:1.35;}
.botones{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px;}
.btn{background:#17223b;color:var(--texto);border:1px solid var(--borde);border-radius:10px;
  padding:9px 10px;font-size:13px;cursor:pointer;transition:all .15s;}
.btn:hover{border-color:var(--acento);background:#1b2a48;}
.btn:active{transform:scale(.98);}
.btn small{opacity:.6;font-weight:500;margin-left:6px;}
.btn.primario{grid-column:1 / -1;background:linear-gradient(90deg,#0891b2,#22d3ee);
  color:#04121a;font-weight:700;border:none;padding:11px;font-size:14px;}
.btn.primario:hover{filter:brightness(1.1);}
.pills{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px;}
.pills label{display:inline-flex;align-items:center;padding:4px 11px;border-radius:999px;
  border:1px solid var(--borde);background:#17223b;font-size:12px;cursor:pointer;color:var(--tenue);}
.pills label:has(input:checked){background:rgba(34,211,238,.15);color:var(--acento);
  border-color:rgba(34,211,238,.5);}
.pills input{display:none;}
.stats{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin-bottom:10px;}
.stat{background:#17223b;border-radius:8px;padding:6px 4px;text-align:center;}
.stat span{display:block;font-size:10px;color:var(--tenue);}
.stat b{font-size:14px;}
.tabla{width:100%;border-collapse:collapse;font-size:12.5px;}
.tabla th{color:var(--tenue);font-weight:600;text-align:right;padding:3px 4px;
  border-bottom:1px solid var(--borde);}
.tabla td{text-align:right;padding:3px 4px;font-variant-numeric:tabular-nums;}
.tabla tr:nth-child(even) td{background:rgba(255,255,255,.02);}
.entrada{width:100%;box-sizing:border-box;margin-top:8px;padding:8px 10px;border-radius:8px;
  background:#0e1628;border:1px solid var(--borde);color:var(--texto);font-size:13px;}
"""

# Enter registra SIEMPRE (aunque el foco esté en un botón: si no, Enter repetiría ese botón, p. ej.
# "Deshacer", y borraría otro punto). Ctrl+Z deshace salvo que estés escribiendo en un campo.
ATAJOS_JS = """
document.addEventListener('keydown', function (e) {
  if (e.repeat) return;
  const tag = (e.target && e.target.tagName) || '';
  const pulsar = function (id) {
    const b = document.getElementById(id);
    if (b) { b.click(); e.preventDefault(); }
  };
  if (e.key === 'Enter') pulsar('btn-registrar');
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z'
           && tag !== 'INPUT' && tag !== 'TEXTAREA') pulsar('btn-deshacer');
});
"""

NOMBRE_SENSOR = "Pt100 · AD620" if SENSOR == "pt100" else "Termocupla"

app = Dash(__name__, title="Mapa térmico", update_title=None)
app.index_string = ("<!DOCTYPE html><html><head>{%metas%}<title>{%title%}</title>{%favicon%}"
                    "{%css%}<style>" + CSS + "</style></head><body>{%app_entry%}"
                    "<footer>{%config%}{%scripts%}{%renderer%}</footer>"
                    "<script>" + ATAJOS_JS + "</script></body></html>")

estado = Estado(crear_calibracion())

CONFIG_2D = {"displaylogo": False, "displayModeBar": False, "scrollZoom": False,
             "doubleClick": False}
CONFIG_3D = {"displaylogo": False, "scrollZoom": True,
             "modeBarButtonsToRemove": ["select2d", "lasso2d"],
             "toImageButtonOptions": {"filename": "mapa3d_temperatura", "scale": 2}}

OPCIONES_3D = [{"label": "Malla", "value": "malla"},
               {"label": "Isotermas", "value": "isotermas"},
               {"label": "Paredes", "value": "paredes"},
               {"label": "Etiquetas", "value": "etiquetas"},
               {"label": "Barras de U", "value": "barras"},
               {"label": "Mapa en la base", "value": "base"},
               {"label": "Fondo claro", "value": "claro"},
               {"label": "Valores al pasar el cursor", "value": "hover"}]

app.layout = html.Div(className="app", children=[
    html.Div(className="cabecera", children=[
        html.Div([html.H1(f"Mapa térmico · {NOMBRE_SENSOR}"),
                  html.Div("Campo de temperatura de una placa con sensor de contacto",
                           className="sub")]),
        html.Div(MODO.upper(), className="badge"),
    ]),
    html.Div(className="cuerpo", children=[
        html.Aside(className="lateral", children=[
            html.Div(id="panel-vivo", className="card"),
            html.Div(className="card", children=[
                html.Div(id="panel-sensor", className="etiqueta"),
                html.Div(id="panel-mensaje", className="mensaje", style={"marginTop": "6px"}),
                html.Div(style={"display": "block" if MODO == "manual" else "none"}, children=[
                    dcc.Input(id="manual-v", type="text", className="entrada", debounce=False,
                              placeholder=("Lecturas (V): 0.712 0.715 0.710" if SENSOR == "pt100"
                                           else "Lecturas (°C): 85.2 85.4 85.3"))]),
                html.Div(className="botones", children=[
                    html.Button(["Registrar punto", html.Small("Enter")], id="btn-registrar",
                                className="btn primario"),
                    html.Button(["Deshacer", html.Small("Ctrl+Z")], id="btn-deshacer",
                                className="btn"),
                    html.Button("Limpiar todo", id="btn-limpiar", className="btn"),
                ]),
                html.Div(style={"display": "none" if MODO == "manual" else "block",
                                "marginTop": "12px"}, children=[
                    dcc.Checklist(id="auto", className="pills",
                                  value=["auto"] if REGISTRO_AUTOMATICO else [],
                                  options=[{"label": "Registro automático al estabilizarse",
                                            "value": "auto"}])]),
            ]),
            html.Div(className="card", children=[
                html.Div("PALETA", className="etiqueta"),
                dcc.RadioItems(id="paleta", className="pills", options=PALETAS, value="Jet"),
                html.Div("VISTA 3D", className="etiqueta", style={"marginTop": "12px"}),
                dcc.Checklist(id="opciones", className="pills", options=OPCIONES_3D,
                              value=["isotermas", "etiquetas", "barras", "claro"]),
                html.Div("CÁMARA", className="etiqueta", style={"marginTop": "12px"}),
                dcc.RadioItems(id="vista", className="pills",
                               options=[{"label": "Montaña", "value": "montana"},
                                        {"label": "Aérea",   "value": "aerea"},
                                        {"label": "Perfil",  "value": "perfil"}],
                               value="montana"),
            ]),
            html.Div(id="panel-puntos", className="card"),
            html.Div(className="card", children=[
                html.Div("EXPORTAR", className="etiqueta"),
                html.Div(className="botones", children=[
                    html.Button("CSV", id="btn-csv", className="btn"),
                    html.Button("3D interactivo (.html)", id="btn-html", className="btn"),
                ]),
            ]),
        ]),
        html.Div(className="graficas", children=[
            html.Div(className="card graf", children=[
                html.H3("Mapa 2D · clic donde está el sensor"),
                dcc.Graph(id="mapa2d", config=CONFIG_2D,
                          style={"height": "calc(100vh - 150px)", "minHeight": "520px"}),
            ]),
            html.Div(className="card graf graf3d", children=[
                html.H3("Terreno 3D · arrastra para girar, rueda para acercar"),
                dcc.Graph(id="mapa3d", config=CONFIG_3D,
                          style={"height": "calc(100vh - 150px)", "minHeight": "520px"}),
            ]),
        ]),
    ]),
    dcc.Interval(id="tick", interval=INTERVALO_UI_MS),
    dcc.Download(id="descarga"),
    # Contadores de "hay algo nuevo que dibujar". Cada uno tiene UN solo escritor:
    #   rev-ui : lo escribe la acción del usuario (clic/botón)  -> respuesta inmediata
    #   rev-bg : lo escribe el panel cuando el hilo de lectura registró un punto solo
    dcc.Store(id="rev-ui"),
    dcc.Store(id="rev-bg"),
])


def seguro(f):
    """Si un callback falla, imprime el error en la consola (con debug=False Dash lo calla)."""
    def envoltura(*a, **k):
        try:
            return f(*a, **k)
        except PreventUpdate:
            raise
        except Exception:
            traceback.print_exc()
            raise PreventUpdate
    envoltura.__name__ = f.__name__
    return envoltura


# --- 1) ACCIONES DEL USUARIO (clic en el mapa y botones) ---
@app.callback(
    Output("rev-ui", "data"), Output("mapa2d", "clickData"),
    Input("mapa2d", "clickData"), Input("btn-registrar", "n_clicks"),
    Input("btn-deshacer", "n_clicks"), Input("btn-limpiar", "n_clicks"),
    State("manual-v", "value"),
    prevent_initial_call=True,
)
@seguro
def accion(clic, _r, _d, _l, texto_manual):
    ids = set(ctx.triggered_prop_ids.values())
    with estado.lock:
        if "mapa2d" in ids:
            if not (clic and clic.get("points")):
                raise PreventUpdate          # es el reseteo de clickData que hacemos nosotros
            estado.marcar(clic["points"][0]["x"], clic["points"][0]["y"])
        elif "btn-registrar" in ids:
            estado.registrar(texto_manual)
        elif "btn-deshacer" in ids:
            estado.deshacer()
        elif "btn-limpiar" in ids:
            estado.limpiar()
        else:
            raise PreventUpdate
        return estado.rev, None


# --- 2) PANEL EN VIVO (ligero: solo texto) ---
@app.callback(
    Output("panel-vivo", "children"), Output("panel-sensor", "children"),
    Output("panel-mensaje", "children"), Output("panel-puntos", "children"),
    Output("rev-bg", "data"),
    Input("tick", "n_intervals"),
    State("auto", "value"), State("rev-ui", "data"), State("rev-bg", "data"),
)
@seguro
def panel(_tick, auto, rev_ui, rev_bg):
    estado.auto = bool(auto)
    v = estado.vista()
    # Si el hilo de lectura registró un punto solo (v.rev avanzó sin que el usuario hiciera nada),
    # avisa a los mapas. Si no hay nada nuevo, no se toca ni el 2D ni el 3D.
    nuevo = v.rev if v.rev > max(rev_ui or 0, rev_bg or 0) else no_update
    return panel_vivo(v), panel_sensor(v), v.mensaje, panel_puntos(v), nuevo


# --- 3) MAPAS: solo se redibujan cuando cambia algo de verdad ---
@app.callback(
    Output("mapa2d", "figure"),
    Input("rev-ui", "data"), Input("rev-bg", "data"),
    Input("paleta", "value"), Input("opciones", "value"),
)
@seguro
def dibujar_2d(_a, _b, paleta, opciones):
    v = estado.vista()
    return figura_2d(v, estado.grilla(v), paleta, frozenset(opciones or []))


@app.callback(
    Output("mapa3d", "figure"),
    Input("rev-ui", "data"), Input("rev-bg", "data"),
    Input("paleta", "value"), Input("opciones", "value"), Input("vista", "value"),
)
@seguro
def dibujar_3d(_a, _b, paleta, opciones, vista):
    v = estado.vista()
    return figura_3d(v, estado.grilla(v), paleta, frozenset(opciones or []), vista)


# --- 4) EXPORTAR ---
@app.callback(
    Output("descarga", "data"),
    Input("btn-csv", "n_clicks"), Input("btn-html", "n_clicks"),
    State("paleta", "value"), State("opciones", "value"), State("vista", "value"),
    prevent_initial_call=True,
)
@seguro
def exportar(_c, _h, paleta, opciones, vista):
    if ctx.triggered_id == "btn-csv":
        with estado.lock:
            return dcc.send_data_frame(estado.dataframe().to_csv, "../../../mediciones_mapa.csv", index=False)
    v = estado.vista()
    fig = figura_3d(v, estado.grilla(v), paleta, frozenset(opciones or []), vista)
    return dict(content=fig.to_html(include_plotlyjs=True, full_html=True),
                filename="mapa3d_temperatura.html")


def hilo_lectura():
    """Lee el sensor 'FRECUENCIA_HZ' veces por segundo. Nunca debe morir: si algo falla,
    se anota el error y se sigue (antes, una excepción mataba el hilo y las lecturas se congelaban)."""
    periodo = 1.0 / FRECUENCIA_HZ
    ultimo_error = None
    while True:
        t0 = time.time()
        try:
            with estado.lock:
                estado.leer()
                estado.auto_registro()
        except Exception as e:
            estado.error = f"{type(e).__name__}: {e}"
            if estado.error != ultimo_error:
                traceback.print_exc()
                ultimo_error = estado.error
            time.sleep(1.0)
        time.sleep(max(0.0, periodo - (time.time() - t0)))


if __name__ == "__main__":
    estado.cal.diagnostico()
    if MODO == "serial":
        if estado.abrir_serial():
            estado.diagnostico_serial()
        else:
            raise SystemExit(f"{estado.error}\n"
                             "Revisa el puerto, el cable y que el Monitor Serie esté cerrado.")
    if MODO in ("simulado", "serial"):
        threading.Thread(target=hilo_lectura, daemon=True).start()
    url = f"http://127.0.0.1:{PUERTO_WEB}"
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"Interfaz en {url}   (Ctrl+C para salir)")
    app.run(host="127.0.0.1", port=PUERTO_WEB, debug=False)