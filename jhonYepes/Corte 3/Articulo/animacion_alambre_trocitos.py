import numpy as np
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation
from matplotlib.patches import Rectangle, Patch
from matplotlib.widgets import Slider, Button
from scipy.interpolate import CubicSpline

# ==============================================================================
# 1. CONSTANTES FÍSICAS Y SPLINES DEL COBRE (MISMO MODELO DEL INFORME)
# ==============================================================================
densidad_cu = 8960.0       # [kg/m^3]
T_f = 1358.0               # Temperatura de fusión [K]
T_v = 2835.0               # Temperatura de vaporización [K]
L_f = 2.05e5               # Calor latente de fusión [J/kg]
cp_liq = 495.0             # Calor específico líquido [J/(kg*K)]

T_sol_d = np.array([300, 400, 600, 800, 1000, 1200, 1358], dtype=float)
rho_sol_d = np.array([1.72e-8, 2.40e-8, 3.79e-8, 5.26e-8, 6.86e-8, 8.63e-8, 1.02e-7])

T_liq_d = np.array([1358, 1600, 1900, 2200, 2500, 2835], dtype=float)
rho_liq_d = np.array([2.11e-7, 2.34e-7, 2.62e-7, 2.91e-7, 3.21e-7, 3.54e-7])

T_cp_d = np.array([300, 500, 700, 900, 1100, 1358], dtype=float)
cp_sol_d = np.array([385.0, 408.0, 425.0, 443.0, 464.0, 495.0])

sp_rho_sol = CubicSpline(T_sol_d, rho_sol_d, bc_type='natural')
sp_rho_liq = CubicSpline(T_liq_d, rho_liq_d, bc_type='natural')
sp_cp_sol  = CubicSpline(T_cp_d, cp_sol_d, bc_type='natural')


# ==============================================================================
# 2. DISCRETIZACIÓN DEL ALAMBRE EN "TROCITOS" Y PARÁMETROS DEL CIRCUITO
# ==============================================================================
M = 25                     # Número de trocitos a lo largo del alambre
L_total = 0.05             # Longitud del segmento de referencia: 5 cm [m]
dx = L_total / M
r_alambre = 12.5e-6        # Radio: 12.5 um [m]
A_alambre = np.pi * r_alambre**2
m_celda = densidad_cu * A_alambre * dx
E_lat_f_celda = m_celda * L_f
R_liq_max = rho_liq_d[-1] * (dx / A_alambre)

# Parámetros del circuito RLC acoplado
V0 = 15.0e3                # Voltaje inicial: 15 kV [V]
C_circ = 0.08e-6           # Capacitancia: 0.08 uF [F]
L_circ = 0.5e-6            # Inductancia: 0.5 uH [H]

# Malla temporal (0 a 850 ns)
t_max = 850.0e-9
dt = 0.5e-9
N_pasos = int(t_max / dt)
t = np.linspace(0, t_max, N_pasos + 1)

# Tiempo de tránsito de la onda de energía de un extremo al otro del alambre
# Permite observar claramente el calentamiento y cambio de fase secuencial
t_transito = 45.0e-9       # 45 ns de desfase entre el primer y el último trocito
duracion_pausa = 280.0e-9  # Duración de la pausa oscura antes de ionizarse [s]


# ==============================================================================
# 3. MOTOR FÍSICO: EVOLUCIÓN DEL FRENTE DE ONDA (CIRCUITO RLC ACOPLADO)
# ==============================================================================
T_ref = np.zeros(N_pasos + 1)
fase_ref = np.zeros(N_pasos + 1, dtype=int)
I_hist = np.zeros(N_pasos + 1)

T_act = 300.0
fase_act = 0
e_lat_acum = 0.0
t_vapor = -1.0
V_act = V0
I_act = 0.0

for i in range(N_pasos):
    T_ref[i] = T_act
    fase_ref[i] = fase_act
    I_hist[i] = I_act

    # 1. Resistencia de un trocito de referencia según su fase actual
    if fase_act == 0:      # Sólido
        rho = float(sp_rho_sol(np.clip(T_act, 300.0, T_f)))
        R_celda = rho * (dx / A_alambre)
    elif fase_act == 1:    # Líquido
        rho = float(sp_rho_liq(np.clip(T_act, T_f, T_v)))
        R_celda = rho * (dx / A_alambre)
    elif fase_act == 2:    # Vapor neutro (rampa rápida de 12 ns a aislante)
        frac_vap = np.clip((t[i] - t_vapor) / 12.0e-9, 0.0, 1.0)
        R_celda = R_liq_max + 800.0 * (frac_vap ** 2)
    else:                  # Plasma ionizado
        R_celda = 0.85 / M

    R_total = M * R_celda

    # 2. Actualizar corriente y voltaje del circuito RLC
    I_sig = (I_act + (dt / L_circ) * V_act) / (1.0 + (dt / L_circ) * R_total)
    V_sig = V_act - (dt / C_circ) * I_sig

    # 3. Transferencia de energía por efecto Joule al elemento
    dE = (I_sig**2) * R_celda * dt

    if fase_act == 0:      # SÓLIDO
        cp = float(sp_cp_sol(np.clip(T_act, 300.0, T_f)))
        dT = dE / (m_celda * cp)
        if T_act + dT >= T_f:
            T_act = T_f
            e_lat_acum += dE
            if e_lat_acum >= E_lat_f_celda:
                fase_act = 1
        else:
            T_act += dT

    elif fase_act == 1:    # LÍQUIDO
        dT = dE / (m_celda * cp_liq)
        if T_act + dT >= T_v:
            T_act = T_v
            fase_act = 2
            t_vapor = t[i]
        else:
            T_act += dT

    elif fase_act == 2:    # VAPOR / PAUSA OSCURA
        T_act = T_v
        if (t[i] - t_vapor) >= duracion_pausa:
            fase_act = 3
            T_act = 14000.0

    else:                  # PLASMA IONIZADO
        T_act = 14000.0 + 1500.0 * (I_sig / 5000.0)

    I_act, V_act = I_sig, V_sig

T_ref[-1], fase_ref[-1], I_hist[-1] = T_act, fase_act, I_act

# ==============================================================================
# 4. PROPAGACIÓN SECUENCIAL A LO LARGO DE LOS M TROCITOS (TIEMPO RETARDADO)
#    Cada trocito j recibe el frente de corriente con retardo t_j = x_j / v
# ==============================================================================
T_hist = np.full((N_pasos + 1, M), 300.0)
fase_hist = np.zeros((N_pasos + 1, M), dtype=int)

for j in range(M):
    retardo_pasos = int(round((j / (M - 1)) * (t_transito / dt)))
    if retardo_pasos == 0:
        T_hist[:, j] = T_ref
        fase_hist[:, j] = fase_ref
    else:
        T_hist[retardo_pasos:, j] = T_ref[:-retardo_pasos]
        fase_hist[retardo_pasos:, j] = fase_ref[:-retardo_pasos]


# ==============================================================================
# 5. ANIMACIÓN INTERACTIVA CON CÁMARA LENTA, PLAY/PAUSA Y BARRA DE TIEMPO
# ==============================================================================
fig, (ax_wire, ax_plot) = plt.subplots(2, 1, figsize=(10.5, 7.8),
                                       gridspec_kw={'height_ratios': [1.15, 1.25]})
plt.subplots_adjust(bottom=0.24, hspace=0.40)

# --- Panel Superior: Alambre en M trocitos ---
ax_wire.set_xlim(0, M)
ax_wire.set_ylim(-1.7, 1.7)
ax_wire.set_yticks([])
ax_wire.set_xlabel('Segmentos ("trocitos") del alambre  —  Propagación de la corriente $\\rightarrow$')
ax_wire.set_title('Simulación 1D Secuencial: Propagación y Cambio de Fase del Cobre', fontsize=11)
ax_wire.set_facecolor('#111111')

rectangulos = []
for j in range(M):
    rect = Rectangle((j, -0.35), 0.96, 0.70, facecolor='#b87333', edgecolor='#222222', lw=0.6)
    ax_wire.add_patch(rect)
    rectangulos.append(rect)

texto_estado = ax_wire.text(0.015, 0.85, '', transform=ax_wire.transAxes,
                            color='white', fontsize=9.5, fontweight='bold',
                            bbox=dict(facecolor='black', alpha=0.70, edgecolor='gray'))

# Leyenda de colores de las 4 fases
leyenda_fases = [
    Patch(facecolor='#b87333', label='Sólido'),
    Patch(facecolor='#ffa500', label='Líquido'),
    Patch(facecolor='#474752', label='Vapor (Pausa)'),
    Patch(facecolor='#bf40ff', label='Plasma')
]
ax_wire.legend(handles=leyenda_fases, loc='lower right', ncol=4, fontsize=8,
               facecolor='#1c1c1c', edgecolor='gray', labelcolor='white')

# --- Panel Inferior: Curva de Corriente I(t) ---
t_ns = t * 1e9
ax_plot.plot(t_ns, I_hist / 1e3, color='lightgray', lw=1.5, linestyle='--', label='Trayectoria completa')
linea_I, = ax_plot.plot([], [], color='tab:blue', lw=2.2, label='Corriente en entrada $I(t)$')
punto_I, = ax_plot.plot([], [], 'ro', markersize=6)
ax_plot.set_xlim(0, t_ns[-1])
ax_plot.set_ylim(-0.2, np.max(I_hist / 1e3) * 1.12)
ax_plot.set_xlabel('Tiempo [ns]')
ax_plot.set_ylabel('Corriente $I$ [kA]')
ax_plot.grid(True, alpha=0.35)
ax_plot.legend(loc='upper left', fontsize=9)

nombres_fase = {
    0: 'SÓLIDO',
    1: 'LÍQUIDO (Fundido)',
    2: 'VAPOR (Pausa Oscura)',
    3: 'PLASMA (Ionizado)'
}

def color_y_grosor(fase, temp):
    if fase == 0:
        frac = np.clip((temp - 300.0) / (T_f - 300.0), 0.0, 1.0)
        return (0.72 + 0.28 * frac, 0.45 * (1 - 0.5 * frac), 0.20 * (1 - frac)), 0.70
    elif fase == 1:
        frac = np.clip((temp - T_f) / (T_v - T_f), 0.0, 1.0)
        return (1.0, 0.45 + 0.50 * frac, 0.10 + 0.30 * frac), 0.85
    elif fase == 2:
        return (0.28, 0.28, 0.32), 1.45
    else:
        return (0.75, 0.25, 1.0), 1.85

# --- Variables de control (inicia en cámara lenta: 1.0x = 0.5 ns por cuadro) ---
estado_ctrl = {'idx_f': 0.0, 'vel': 1.0, 'pausado': False, 'actualizando_slider': False}

def dibujar_instante(idx):
    idx = int(np.clip(idx, 0, N_pasos))
    for j in range(M):
        col, alto = color_y_grosor(fase_hist[idx, j], T_hist[idx, j])
        rectangulos[j].set_facecolor(col)
        rectangulos[j].set_y(-alto / 2.0)
        rectangulos[j].set_height(alto)

    fase_dom = int(np.median(fase_hist[idx]))
    T_prom = np.mean(T_hist[idx])
    texto_estado.set_text(
        f"Tiempo: {t_ns[idx]:5.1f} ns  |  T prom: {T_prom:7.0f} K  |  Estado predominante: {nombres_fase[fase_dom]}"
    )

    linea_I.set_data(t_ns[:idx+1], I_hist[:idx+1] / 1e3)
    punto_I.set_data([t_ns[idx]], [I_hist[idx] / 1e3])

# --- Panel de Controles: Tiempo, Velocidad (Cámara Lenta) y Botón Play/Pausa ---
ax_slider_t = plt.axes([0.16, 0.11, 0.60, 0.032])
slider_t = Slider(ax_slider_t, 'Tiempo [ns]', 0.0, t_ns[-1], valinit=0.0, valstep=dt*1e9)

ax_slider_v = plt.axes([0.16, 0.055, 0.60, 0.032])
slider_v = Slider(ax_slider_v, 'Velocidad (x)', 0.2, 5.0, valinit=1.0, valstep=0.2)

ax_btn = plt.axes([0.80, 0.065, 0.13, 0.065])
btn_pausa = Button(ax_btn, 'Pausar', color='#e0e0e0', hovercolor='#cccccc')

def al_mover_tiempo(val):
    if estado_ctrl['actualizando_slider']:
        return
    idx_nuevo = int(round(val / (dt * 1e9)))
    estado_ctrl['idx_f'] = float(idx_nuevo)
    dibujar_instante(idx_nuevo)
    fig.canvas.draw_idle()

def al_mover_velocidad(val):
    estado_ctrl['vel'] = val

def al_pulsar_boton(event):
    estado_ctrl['pausado'] = not estado_ctrl['pausado']
    btn_pausa.label.set_text('Reanudar' if estado_ctrl['pausado'] else 'Pausar')
    fig.canvas.draw_idle()

slider_t.on_changed(al_mover_tiempo)
slider_v.on_changed(al_mover_velocidad)
btn_pausa.on_clicked(al_pulsar_boton)

def actualizar(_frame):
    if not estado_ctrl['pausado']:
        estado_ctrl['idx_f'] = (estado_ctrl['idx_f'] + estado_ctrl['vel']) % (N_pasos + 1)
        idx = int(estado_ctrl['idx_f'])
        dibujar_instante(idx)
        estado_ctrl['actualizando_slider'] = True
        slider_t.set_val(t_ns[idx])
        estado_ctrl['actualizando_slider'] = False
    return rectangulos + [texto_estado, linea_I, punto_I]

dibujar_instante(0)
anim = FuncAnimation(fig, actualizar, interval=40, blit=False, cache_frame_data=False)

plt.show()