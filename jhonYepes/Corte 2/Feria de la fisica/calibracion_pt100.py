import numpy as np

class Calibracion:
    def __init__(self):
        # Relación de conversión: 100 °C / 5 V = 20.0
        self.pendiente = 20.0
        self.ordenada = 0.0

    def voltaje_a_temperatura(self, v):
        return float(self.pendiente * v + self.ordenada)

    def incertidumbre_expandida_T(self, s, n):
        return float(2.0 * np.hypot(s / np.sqrt(n), 0.5))

    def diagnostico(self):
        print("Calibración PT100 (0-5V -> 0-100°C) cargada correctamente.")