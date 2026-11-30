import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from scipy.interpolate import CubicSpline

# ==============================================================================
# ETAPA 0: CONSTANTES FÍSICAS Y DATOS EXPERIMENTALES DISCRETOS DEL COBRE
# Entrada: Valores tabulados de la literatura (Matula 1979, DeSilva 1998, NIST).
# Salida:  Parámetros geométricos del alambre y tablas discretas de T, rho y cp.
# ==============================================================================

# Geometría del alambre de cobre arrastrado por el cohete
L = 1.0                   # Longitud de referencia del segmento de alambre [m]
radio = 1.0e-4            # Radio del hilo (0.1 mm -> diámetro 0.2 mm) [m]
A = np.pi * radio**2      # Área de la sección transversal [m^2]

# Propiedades físicas constantes de referencia del cobre puro
densidad_cu = 8960.0      # Densidad del cobre sólido a 20 °C [kg/m^3]
masa = densidad_cu * A * L # Masa del segmento de alambre [kg]

T_f = 1358.0              # Temperatura de fusión (1085 °C) [K]
T_v = 2835.0              # Temperatura de vaporización (2562 °C) [K]
L_f = 2.05e5              # Calor latente de fusión [J/kg]
L_v = 4.73e6              # Calor latente de vaporización [J/kg]

# Energías latentes totales que el alambre debe absorber para cambiar de fase [J]
E_latente_fusion = masa * L_f
E_latente_vapor = masa * L_v

# --- Datos discretos de resistividad eléctrica rho(T) [Ohm*m] ---
# Fase sólida (300 K hasta el punto de fusión 1358 K)
T_sol_datos = np.array([300, 400, 600, 800, 1000, 1200, 1358], dtype=float)
rho_sol_datos = np.array([1.72e-8, 2.40e-8, 3.79e-8, 5.26e-8, 6.86e-8, 8.63e-8, 1.02e-7])

# Fase líquida (desde 1358 K hasta el punto de vaporización 2835 K)
# Nótese el salto brusco (casi al doble) en T = 1358 K
T_liq_datos = np.array([1358, 1600, 1900, 2200, 2500, 2835], dtype=float)
rho_liq_datos = np.array([2.11e-7, 2.34e-7, 2.62e-7, 2.91e-7, 3.21e-7, 3.54e-7])

# Datos discretos de calor específico cp(T) [J/(kg*K)]
T_cp_sol = np.array([300, 500, 700, 900, 1100, 1358], dtype=float)
cp_sol_datos = np.array([385.0, 408.0, 425.0, 443.0, 464.0, 495.0])
cp_liq_const = 495.0      # En fase líquida el calor específico es casi constante

# Datos discretos de conductividad sigma(T) [S/m] para vapor neutro y plasma
# (Para reproducir la curva completa que pidió el profesor: sólido -> plasma)
T_vap_datos = np.array([2835, 3100, 3500, 4000, 4500, 5000], dtype=float)
sigma_vap_datos = np.array([2.82e6, 5.0e4, 1.5e3, 1.2e2, 4.0e1, 8.0e1]) # Pausa oscura

T_pla_datos = np.array([5000, 7000, 10000, 14000, 18000, 20000], dtype=float)
sigma_pla_datos = np.array([8.0e1, 1.2e3, 6.5e3, 1.8e4, 3.5e4, 4.8e4])   # Ionización a plasma


# ==============================================================================
# ETAPA 1: INTERPOLACIÓN NUMÉRICA (SPLINES CÚBICOS POR TRAMOS)
# Entrada: Tablas discretas de T, rho(T), sigma(T) y cp(T).
# Proceso: Construye splines cúbicos naturales independientes por cada fase
#          para evitar oscilaciones artificiales (fenómeno de Runge).
# Salida:  Funciones continuas rho(T), sigma(T) y cp(T) para la Etapa 2,
#          y el dataset completo de conductividad vs. temperatura.
# ==============================================================================

# Splines cúbicos naturales ('natural' fija la segunda derivada en los extremos a 0)
spline_rho_sol = CubicSpline(T_sol_datos, rho_sol_datos, bc_type='natural')
spline_rho_liq = CubicSpline(T_liq_datos, rho_liq_datos, bc_type='natural')
spline_cp_sol  = CubicSpline(T_cp_sol, cp_sol_datos, bc_type='natural')

# Para vapor y plasma interpolamos en escala log10(sigma) porque cambia varios
# órdenes de magnitud; así garantizamos que sigma(T) nunca sea negativa.
spline_log_sigma_vap = CubicSpline(T_vap_datos, np.log10(sigma_vap_datos), bc_type='natural')
spline_log_sigma_pla = CubicSpline(T_pla_datos, np.log10(sigma_pla_datos), bc_type='natural')

def obtener_resistividad(T, estado):
    """Evalúa la resistividad continua rho(T) según el estado físico actual."""
    if estado == 'solido':
        return float(spline_rho_sol(np.clip(T, 300.0, T_f)))
    elif estado == 'fusion':
        # Durante la meseta de fusión usamos un promedio entre sólido y líquido
        return 0.5 * (rho_sol_datos[-1] + rho_liq_datos[0])
    elif estado == 'liquido':
        return float(spline_rho_liq(np.clip(T, T_f, T_v)))
    else:
        return rho_liq_datos[-1]  # Al iniciar la vaporización

def obtener_cp(T, estado):
    """Evalúa el calor específico continuo cp(T) según el estado físico."""
    if estado == 'solido':
        return float(spline_cp_sol(np.clip(T, 300.0, T_f)))
    return cp_liq_const

# --- Generación del dataset continuo para la gráfica sigma(T) vs T ---
T_grid_sol = np.linspace(300, T_f, 200)
T_grid_liq = np.linspace(T_f, T_v, 200)
T_grid_vap = np.linspace(T_v, 5000, 150)
T_grid_pla = np.linspace(5000, 20000, 250)

sigma_grid_sol = 1.0 / spline_rho_sol(T_grid_sol)
sigma_grid_liq = 1.0 / spline_rho_liq(T_grid_liq)
sigma_grid_vap = 10.0 ** spline_log_sigma_vap(T_grid_vap)
sigma_grid_pla = 10.0 ** spline_log_sigma_pla(T_grid_pla)

# Guardamos el primer dataset generado (conductividad vs temperatura) en CSV
df_conductividad = pd.DataFrame({
    'Temperatura_K': np.concatenate([T_grid_sol, T_grid_liq, T_grid_vap, T_grid_pla]),
    'Conductividad_S_m': np.concatenate([sigma_grid_sol, sigma_grid_liq, sigma_grid_vap, sigma_grid_pla]),
    'Resistividad_Ohm_m': 1.0 / np.concatenate([sigma_grid_sol, sigma_grid_liq, sigma_grid_vap, sigma_grid_pla]),
    'Fase': (['Solido']*len(T_grid_sol) + ['Liquido']*len(T_grid_liq) +
             ['Vapor_PausaOscura']*len(T_grid_vap) + ['Plasma']*len(T_grid_pla))
})
df_conductividad.to_csv('dataset_conductividad_cobre.csv', index=False)


# ==============================================================================
# ETAPA 2: INTEGRACIÓN NUMÉRICA (TRAPECIO VS. SIMPSON 1/3)
# Entrada: Funciones interpoladas rho(T) y cp(T) de la Etapa 1 + pulso I(t).
# Proceso: Integra la potencia de Joule P(t) = I(t)^2 * R(T) paso a paso para
#          acumular la energía E(t) y actualizar la temperatura T(t) y la fase.
# Salida:  Series temporales de E(t) (Trapecio y Simpson), T(t), y tiempos
#          exactos de fusión (t_f) y vaporización (t_v) para la Etapa 3.
# ==============================================================================

# Definimos la malla temporal (N debe ser PAR para poder aplicar Simpson 1/3)
t_max = 25.0e-6           # Tiempo total de simulación: 25 microsegundos [s]
N = 1000                  # Número de subintervalos (par)
t = np.linspace(0, t_max, N + 1)
h = t[1] - t[0]           # Tamaño del paso temporal [s]

# Perfil de corriente del rayo: Modelo analítico doble exponencial
I_0 = 15.0e3              # Amplitud de corriente: 15 kA [A]
alpha = 1.5e4             # Tasa de decaimiento [1/s]
beta = 5.0e5              # Tasa de subida rápida [1/s]
I = I_0 * (np.exp(-alpha * t) - np.exp(-beta * t))

# Arreglos vacíos para almacenar la evolución en el tiempo
T = np.zeros(N + 1)
P = np.zeros(N + 1)       # Potencia instantánea disipada P(t) = I(t)^2 * R(T) [W]
E_trap = np.zeros(N + 1)  # Energía acumulada con Trapecio [J]
E_simp = np.zeros(N + 1)  # Energía acumulada con Simpson 1/3 [J]

# Condiciones iniciales (t = 0)
T[0] = 300.0              # Temperatura ambiente (~27 °C) [K]
estado = 'solido'
energia_latente_acum = 0.0
t_inicio_fusion = None
t_fin_fusion = None
t_inicio_vapor = None

# Bucle temporal paso a paso (acoplando calentamiento y cambio de resistencia)
for i in range(N):
    # 1. Calculamos resistencia y potencia actual usando la interpolación (Etapa 1)
    rho_actual = obtener_resistividad(T[i], estado)
    R_actual = rho_actual * (L / A)
    P[i] = (I[i] ** 2) * R_actual

    # Estimamos la potencia en el siguiente paso para integrar con Trapecio
    P_sig_est = (I[i + 1] ** 2) * R_actual
    dE = 0.5 * h * (P[i] + P_sig_est)  # Incremento de energía en este paso [J]
    E_trap[i + 1] = E_trap[i] + dE

    # 2. Actualizamos temperatura T[i+1] y controlamos las transiciones de fase
    if estado == 'solido':
        dT = dE / (masa * obtener_cp(T[i], 'solido'))
        if T[i] + dT >= T_f:
            T[i + 1] = T_f
            estado = 'fusion'
            t_inicio_fusion = t[i + 1]
        else:
            T[i + 1] = T[i] + dT

    elif estado == 'fusion':
        # Meseta isotérmica: T se mantiene en 1358 K hasta absorber L_f
        energia_latente_acum += dE
        if energia_latente_acum >= E_latente_fusion:
            estado = 'liquido'
            t_fin_fusion = t[i + 1]
            exceso = energia_latente_acum - E_latente_fusion
            T[i + 1] = T_f + exceso / (masa * obtener_cp(T_f, 'liquido'))
            energia_latente_acum = 0.0
        else:
            T[i + 1] = T_f

    elif estado == 'liquido':
        dT = dE / (masa * obtener_cp(T[i], 'liquido'))
        if T[i] + dT >= T_v:
            T[i + 1] = T_v
            estado = 'vaporizacion'
            t_inicio_vapor = t[i + 1]
        else:
            T[i + 1] = T[i] + dT

    else:
        # En vaporización la temperatura se mantiene en T_v hasta completar L_v
        T[i + 1] = T_v

# Último punto de potencia
P[N] = (I[N] ** 2) * (obtener_resistividad(T[N], estado) * L / A)

# --- Cálculo de la integral acumulada con Regla de Simpson 1/3 Compuesta ---
# Comparamos Simpson O(h^4) contra Trapecio O(h^2) sobre la misma curva P(t)
def simpson_13_compuesto(y, paso):
    """Implementación manual de la regla de Simpson 1/3 compuesta."""
    n = len(y) - 1
    if n < 2 or n % 2 != 0:
        return 0.0
    suma_impares = np.sum(y[1:n:2])
    suma_pares = np.sum(y[2:n-1:2])
    return (paso / 3.0) * (y[0] + 4.0 * suma_impares + 2.0 * suma_pares + y[n])

# Evaluamos Simpson en todos los índices pares (y promediamos en los impares)
for k in range(2, N + 1, 2):
    E_simp[k] = simpson_13_compuesto(P[:k + 1], h)
    E_simp[k - 1] = 0.5 * (E_simp[k - 2] + E_simp[k])


# ==============================================================================
# ETAPA 3: DERIVACIÓN NUMÉRICA (DIFERENCIAS FINITAS CENTRADAS)
# Entrada: Series temporales T(t) e I(t) producidas en la Etapa 2.
# Proceso: Aplica diferencias centradas O(h^2) en nodos internos y diferencias
#          hacia adelante/atrás O(h) en los extremos.
# Salida:  Tasa de calentamiento dT/dt [K/s] y rapidez de corriente dI/dt [A/s].
# ==============================================================================

def derivar_diferencias_centradas(y, paso):
    """Calcula la derivada numérica dy/dt usando diferencias centradas O(h^2)."""
    dy = np.zeros_like(y)
    # Extremo inicial: diferencia hacia adelante O(h)
    dy[0] = (y[1] - y[0]) / paso
    # Nodos internos: diferencia centrada O(h^2)
    dy[1:-1] = (y[2:] - y[:-2]) / (2.0 * paso)
    # Extremo final: diferencia hacia atrás O(h)
    dy[-1] = (y[-1] - y[-2]) / paso
    return dy

dT_dt = derivar_diferencias_centradas(T, h)
dI_dt = derivar_diferencias_centradas(I, h)


# ==============================================================================
# ETAPA 4: EXPORTACIÓN DEL NUEVO DATASET Y RESUMEN DE RESULTADOS
# Entrada: Todos los resultados calculados en las Etapas 1, 2 y 3.
# Salida:  Archivo CSV con el dataset completo y resumen en consola.
# ==============================================================================

df_simulacion = pd.DataFrame({
    'Tiempo_us': t * 1e6,
    'Corriente_kA': I / 1e3,
    'Potencia_MW': P / 1e6,
    'Energia_Trapecio_J': E_trap,
    'Energia_Simpson_J': E_simp,
    'Diferencia_Trap_Simp_J': np.abs(E_trap - E_simp),
    'Temperatura_K': T,
    'dT_dt_K_por_us': dT_dt * 1e-6,
    'dI_dt_kA_por_us': dI_dt * 1e-9
})
df_simulacion.to_csv('dataset_simulacion_rayo.csv', index=False)

print("=== RESUMEN DE LA SIMULACIÓN ===")
print(f"Masa del alambre (L={L} m, r={radio*1e3:.2f} mm): {masa*1e3:.4f} g")
if t_inicio_fusion:
    print(f"Inicio de fusión (1358 K):       {t_inicio_fusion*1e6:.2f} us")
if t_fin_fusion:
    print(f"Fin de fusión (100% líquido):    {t_fin_fusion*1e6:.2f} us")
if t_inicio_vapor:
    print(f"Inicio de vaporización (2835 K): {t_inicio_vapor*1e6:.2f} us")
print(f"Energía total (Trapecio):        {E_trap[-1]:.4f} J")
print(f"Energía total (Simpson 1/3):     {E_simp[-1]:.4f} J")
print(f"Diferencia relativa Trap/Simp:   {abs(E_trap[-1]-E_simp[-1])/E_simp[-1]*100:.5f} %")
print("Archivos guardados: 'dataset_conductividad_cobre.csv' y 'dataset_simulacion_rayo.csv'")


# ==============================================================================
# ETAPA 5: VISUALIZACIÓN Y GENERACIÓN DE GRÁFICAS PARA EL INFORME (OVERLEAF)
# ==============================================================================

# --- GRÁFICA 1: Curva completa de Conductividad sigma(T) vs Temperatura ---
plt.figure(figsize=(8.5, 5.2))  # Sin dpi=300 aquí para que no se agrande en pantalla

plt.semilogy(T_grid_sol, sigma_grid_sol, 'b-', lw=2, label='Sólido (Spline cúbico)')
plt.semilogy(T_grid_liq, sigma_grid_liq, 'g-', lw=2, label='Líquido (Spline cúbico)')
plt.semilogy(T_grid_vap, sigma_grid_vap, 'r-', lw=2, label='Vapor neutro / Pausa oscura')
plt.semilogy(T_grid_pla, sigma_grid_pla, 'm-', lw=2, label='Plasma ionizado')

# Línea vertical que conecta visualmente el salto físico en la fusión (1358 K)
plt.semilogy([T_f, T_f], [sigma_grid_sol[-1], sigma_grid_liq[0]],
             color='teal', linestyle='--', lw=1.8, label='Salto en fusión ($T_f$)')

# Puntos discretos originales de referencia
plt.scatter(T_sol_datos, 1/rho_sol_datos, color='navy', s=22, zorder=5)
plt.scatter(T_liq_datos, 1/rho_liq_datos, color='darkgreen', s=22, zorder=5)
plt.scatter(T_vap_datos, sigma_vap_datos, color='darkred', s=22, zorder=5)
plt.scatter(T_pla_datos, sigma_pla_datos, color='purple', s=22, zorder=5)

# Líneas guía de las temperaturas de transición
plt.axvline(T_f, color='gray', linestyle='--', alpha=0.5)
plt.axvline(T_v, color='black', linestyle=':', alpha=0.6, label=f'Vaporización ($T_v={T_v:.0f}$ K)')

plt.title('Conductividad eléctrica del cobre $\\sigma(T)$ en sus transiciones de fase', fontsize=11)
plt.xlabel('Temperatura $T$ [K]', fontsize=10)
plt.ylabel('Conductividad $\\sigma(T)$ [S/m] (escala log)', fontsize=10)
plt.grid(True, which='both', linestyle='--', alpha=0.35)
plt.legend(fontsize=8.5, loc='upper right')
plt.tight_layout()
plt.savefig('grafica_conductividad_sigma.png', dpi=300, bbox_inches='tight')

# --- GRÁFICA 2: Panel completo del Pipeline (I, E, T y Derivadas) ---
fig, axs = plt.subplots(2, 2, figsize=(11, 7.2), constrained_layout=True)
t_us = t * 1e6

# Panel A: Corriente del rayo I(t)
axs[0, 0].plot(t_us, I / 1e3, color='tab:blue', lw=2)
axs[0, 0].set_title('1. Entrada: Pulso de corriente $I(t)$', fontsize=10.5)
axs[0, 0].set_xlabel('Tiempo [$\\mu$s]', fontsize=9.5)
axs[0, 0].set_ylabel('Corriente [kA]', fontsize=9.5)
axs[0, 0].grid(True, alpha=0.4)

# Panel B: Energía acumulada (Trapecio vs Simpson)
axs[0, 1].plot(t_us, E_trap, 'k--', lw=2, label='Trapecio $\\mathcal{O}(h^2)$')
axs[0, 1].plot(t_us, E_simp, 'r-', lw=1.5, alpha=0.8, label='Simpson 1/3 $\\mathcal{O}(h^4)$')
axs[0, 1].set_title('2. Integración: Energía de Joule $E(t)$', fontsize=10.5)
axs[0, 1].set_xlabel('Tiempo [$\\mu$s]', fontsize=9.5)
axs[0, 1].set_ylabel('Energía acumulada [J]', fontsize=9.5)
axs[0, 1].legend(fontsize=8.5)
axs[0, 1].grid(True, alpha=0.4)

# Panel C: Evolución térmica T(t) y mesetas de cambio de fase
axs[1, 0].plot(t_us, T, color='tab:orange', lw=2)
axs[1, 0].axhline(T_f, color='gray', linestyle='--', label='Fusión (1358 K)')
axs[1, 0].axhline(T_v, color='red', linestyle=':', label='Vaporización (2835 K)')
axs[1, 0].set_title('3. Evolución térmica $T(t)$ y cambios de fase', fontsize=10.5)
axs[1, 0].set_xlabel('Tiempo [$\\mu$s]', fontsize=9.5)
axs[1, 0].set_ylabel('Temperatura [K]', fontsize=9.5)
axs[1, 0].legend(fontsize=8.5)
axs[1, 0].grid(True, alpha=0.4)

# Panel D: Derivadas numéricas (dT/dt y dI/dt)
ax_dT = axs[1, 1]
ax_dI = ax_dT.twinx()
l1 = ax_dT.plot(t_us, dT_dt * 1e-6, color='tab:red', lw=1.8, label='$dT/dt$ [K/$\\mu$s]')
l2 = ax_dI.plot(t_us, dI_dt * 1e-9, color='tab:purple', lw=1.5, linestyle='--', label='$dI/dt$ [kA/$\\mu$s]')
ax_dT.set_title('4. Derivación: Tasas de cambio ($dT/dt$ y $dI/dt$)', fontsize=10.5)
ax_dT.set_xlabel('Tiempo [$\\mu$s]', fontsize=9.5)
ax_dT.set_ylabel('$dT/dt$ [K/$\\mu$s]', color='tab:red', fontsize=9.5)
ax_dI.set_ylabel('$dI/dt$ [kA/$\\mu$s]', color='tab:purple', fontsize=9.5)
ax_dT.grid(True, alpha=0.4)

# Leyenda combinada para ambos ejes Y
lineas = l1 + l2
etiquetas = [l.get_label() for l in lineas]
ax_dT.legend(lineas, etiquetas, loc='upper right', fontsize=8.5)

plt.savefig('grafica_pipeline_rayo.png', dpi=300, bbox_inches='tight')

# ==============================================================================
# ETAPA 6: ANÁLISIS DE DISEÑO (GROSOR ÓPTIMO PARA UNA ALTURA REAL L_real)
# Entrada: Altura objetivo del cohete (L_real) y rango de radios a probar.
# Proceso: Recalcula el tiempo de vaporización t_v y la masa total del hilo
#          para distintos grosores, comparando t_v contra el tiempo de viaje.
# Salida:  Gráfica de diseño (Tiempo de supervivencia vs. Peso del cable).
# ==============================================================================

L_real = 300.0  # Altura típica de disparo del cohete [m]
c = 3.0e8  # Velocidad de la luz [m/s]
v_p = 0.9 * c  # Velocidad de propagación en cobre sólido [m/s]
t_viaje_us = (L_real / v_p) * 1e6  # Tiempo mínimo de viaje del pulso [us]

radios_mm = np.linspace(0.06, 0.25, 20)  # Probamos radios de 0.06 mm a 0.25 mm
tiempos_vap_us = []
masas_totales_g = []

for r_mm in radios_mm:
    r_m = r_mm * 1e-3
    A_p = np.pi * r_m ** 2
    m_metro = densidad_cu * A_p * 1.0  # Masa por metro [kg/m]
    E_lat_f = m_metro * L_f

    # Simulación rápida para hallar t_v con este radio
    T_sim = 300.0
    est = 'solido'
    e_lat = 0.0
    t_v_encontrado = np.nan

    for i in range(N):
        rho_act = obtener_resistividad(T_sim, est)
        R_act = rho_act * (1.0 / A_p)
        dE_p = 0.5 * h * ((I[i] ** 2 + I[i + 1] ** 2) * R_act)

        if est == 'solido':
            dT_p = dE_p / (m_metro * obtener_cp(T_sim, 'solido'))
            if T_sim + dT_p >= T_f:
                T_sim, est = T_f, 'fusion'
            else:
                T_sim += dT_p
        elif est == 'fusion':
            e_lat += dE_p
            if e_lat >= E_lat_f:
                est = 'liquido'
                T_sim = T_f + (e_lat - E_lat_f) / (m_metro * cp_liq_const)
        elif est == 'liquido':
            dT_p = dE_p / (m_metro * cp_liq_const)
            if T_sim + dT_p >= T_v:
                t_v_encontrado = t[i + 1] * 1e6
                break
            else:
                T_sim += dT_p

    tiempos_vap_us.append(t_v_encontrado)
    masas_totales_g.append(m_metro * L_real * 1e3)  # Masa total para L_real [g]

# --- GRÁFICA 3: Compromiso entre tiempo de supervivencia y masa total ---
fig, ax1 = plt.subplots(figsize=(8.5, 5))

l1 = ax1.plot(radios_mm, tiempos_vap_us, 'b-o', lw=2, markersize=4,
              label='Tiempo hasta vaporización $t_v$ [$\\mu$s]')
l2 = ax1.axhline(t_viaje_us, color='red', linestyle='--', lw=1.8,
                 label=f'Tiempo de viaje del pulso ($L={L_real:.0f}$ m): {t_viaje_us:.2f} $\\mu$s')
ax1.set_xlabel('Radio del alambre de cobre $r$ [mm]', fontsize=10)
ax1.set_ylabel('Tiempo [$\\mu$s]', color='b', fontsize=10)
ax1.grid(True, alpha=0.35)

ax2 = ax1.twinx()
l3 = ax2.plot(radios_mm, masas_totales_g, 'g--s', lw=1.8, markersize=4,
              label=f'Masa total del hilo ({L_real:.0f} m) [g]')
ax2.set_ylabel('Masa total a levantar por el cohete [g]', color='g', fontsize=10)

plt.title(f'Diseño del calibre del alambre para una altura de {L_real:.0f} m', fontsize=11)
lineas = l1 + [l2] + l3
etiquetas = [l.get_label() for l in lineas]
ax1.legend(lineas, etiquetas, loc='upper left', fontsize=8.5)

plt.tight_layout()
plt.savefig('grafica_diseno_grosor.png', dpi=300, bbox_inches='tight')


# ==============================================================================
# ETAPA 7: MODELO ACOPLADO DE CIRCUITO RLC (PAUSA DE CORRIENTE Y PLASMA)
# Entrada: Propiedades del cobre (Etapa 0 y 1) + parámetros de descarga RLC.
# Proceso: Resuelve el circuito acoplado donde R(T) realimenta y frena a I(t)
#          durante la explosión de fase (vapor neutro), hasta que ocurre la
#          ruptura secundaria (ionización a plasma).
# Salida:  Gráfica I(t) idéntica a la literatura experimental y archivo CSV.
# ==============================================================================

# Parámetros típicos de laboratorio para explosión de alambre de cobre en aire
# (Diámetro 25 um, longitud 5 cm, similar al artículo de referencia)
L_exp = 0.05                # Longitud del alambre [m]
r_exp = 12.5e-6             # Radio del alambre (12.5 micrómetros) [m]
A_exp = np.pi * r_exp**2    # Área transversal [m^2]
m_exp = densidad_cu * A_exp * L_exp
E_lat_f_exp = m_exp * L_f

# Parámetros del circuito de descarga (Capacitor cargado + inductancia)
V0 = 15.0e3                 # Voltaje inicial de descarga: 15 kV [V]
C_circ = 0.08e-6            # Capacitancia: 0.08 uF [F]
L_circ = 0.5e-6             # Inductancia del circuito: 0.5 uH [H]

# Malla temporal en nanosegundos (0 a 900 ns)
t_rlc_max = 900.0e-9
dt = 0.2e-9                 # Paso de 0.2 ns para capturar la explosión de fase
N_rlc = int(t_rlc_max / dt)
t_rlc = np.linspace(0, t_rlc_max, N_rlc + 1)

I_rlc = np.zeros(N_rlc + 1)
V_rlc = np.zeros(N_rlc + 1)
R_rlc = np.zeros(N_rlc + 1)
T_rlc = np.zeros(N_rlc + 1)

# Condiciones iniciales
V_rlc[0] = V0
T_rlc[0] = 300.0
estado_rlc = 'solido'
e_lat_rlc = 0.0
t_explosion = None
t_breakdown = None
duracion_pausa = 320.0e-9   # Tiempo de expansión del vapor hasta ionizarse [s]

for i in range(N_rlc):
    # 1. Determinamos la resistencia R(T) según la fase actual
    if estado_rlc in ('solido', 'fusion', 'liquido'):
        rho_i = obtener_resistividad(T_rlc[i], estado_rlc)
        R_i = rho_i * (L_exp / A_exp)
    elif estado_rlc == 'vapor':
        # Al vaporizarse, el gas neutro se vuelve aislante (resistencia enorme)
        R_i = 2.0e4  # [Ohm] -> ahoga la corriente (pausa oscura)
    else:
        # Plasma ionizado: vuelve a conducir (menor que metal sólido, ~0.8 Ohm)
        R_i = 0.85

    R_rlc[i] = R_i

    # 2. Actualización semi-implícita de la corriente (estable aunque R_i sea gigante)
    #    De: L*(I_{i+1} - I_i)/dt + R_i * I_{i+1} = V_i
    I_rlc[i + 1] = (I_rlc[i] + (dt / L_circ) * V_rlc[i]) / (1.0 + (dt / L_circ) * R_i)
    V_rlc[i + 1] = V_rlc[i] - (dt / C_circ) * I_rlc[i + 1]

    # 3. Calentamiento por efecto Joule y transición de fases
    dE_i = (I_rlc[i + 1] ** 2) * R_i * dt

    if estado_rlc == 'solido':
        dT_i = dE_i / (m_exp * obtener_cp(T_rlc[i], 'solido'))
        if T_rlc[i] + dT_i >= T_f:
            T_rlc[i + 1] = T_f
            estado_rlc = 'fusion'
        else:
            T_rlc[i + 1] = T_rlc[i] + dT_i

    elif estado_rlc == 'fusion':
        e_lat_rlc += dE_i
        if e_lat_rlc >= E_lat_f_exp:
            estado_rlc = 'liquido'
            T_rlc[i + 1] = T_f + (e_lat_rlc - E_lat_f_exp) / (m_exp * cp_liq_const)
        else:
            T_rlc[i + 1] = T_f

    elif estado_rlc == 'liquido':
        dT_i = dE_i / (m_exp * cp_liq_const)
        if T_rlc[i] + dT_i >= T_v:
            T_rlc[i + 1] = T_v
            estado_rlc = 'vapor'
            t_explosion = t_rlc[i + 1]
        else:
            T_rlc[i + 1] = T_rlc[i] + dT_i

    elif estado_rlc == 'vapor':
        T_rlc[i + 1] = T_v
        # Cuando el vapor se expande lo suficiente bajo el alto voltaje, se ioniza
        if (t_rlc[i + 1] - t_explosion) >= duracion_pausa:
            estado_rlc = 'plasma'
            t_breakdown = t_rlc[i + 1]

    else:
        # En fase de plasma la temperatura sube rápidamente por encima de 10000 K
        T_rlc[i + 1] = 15000.0

R_rlc[N_rlc] = R_rlc[N_rlc - 1]

# Guardamos el nuevo dataset de la pausa de corriente
df_pausa = pd.DataFrame({
    'Tiempo_ns': t_rlc * 1e9,
    'Corriente_kA': I_rlc / 1e3,
    'Voltaje_kV': V_rlc / 1e3,
    'Resistencia_Ohm': R_rlc,
    'Temperatura_K': T_rlc
})
df_pausa.to_csv('dataset_pausa_corriente.csv', index=False)

# --- GRÁFICA 4: Reproducción de Pausa de Corriente y Ruptura a Plasma ---
plt.figure(figsize=(8.5, 5.2))
plt.plot(t_rlc * 1e9, I_rlc / 1e3, 'k-', lw=2, label='Corriente simulada $I(t)$')

if t_explosion:
    idx_exp = int(t_explosion / dt)
    plt.annotate('Inicio de explosión de fase\n(vaporización)',
                 xy=(t_explosion * 1e9, I_rlc[idx_exp] / 1e3),
                 xytext=(t_explosion * 1e9 + 60, max(I_rlc / 1e3) * 0.55),
                 arrowprops=dict(arrowstyle='->', color='red', lw=1.5),
                 fontsize=9, color='darkred')

if t_breakdown:
    plt.annotate('Ruptura secundaria\n(formación de plasma)',
                 xy=(t_breakdown * 1e9, 0.05),
                 xytext=(t_breakdown * 1e9 - 180, max(I_rlc / 1e3) * 0.35),
                 arrowprops=dict(arrowstyle='->', color='blue', lw=1.5),
                 fontsize=9, color='navy')

plt.title('Simulación de pausa de corriente y ruptura a plasma en alambre de cobre', fontsize=11)
plt.xlabel('Tiempo [ns]', fontsize=10)
plt.ylabel('Corriente $I$ [kA]', fontsize=10)
plt.grid(True, alpha=0.35)
plt.legend(loc='upper left', fontsize=9)
plt.tight_layout()
plt.savefig('grafica_pausa_corriente.png', dpi=300, bbox_inches='tight')

plt.show()