"""
comun.py - Piezas que comparten el menú de consola y la ventana gráfica.

  EQUIPOS / PRESETS   Simulador y PLC del laboratorio.
  FUNCIONES           Las nueve funciones: qué datos pide cada una y cómo se construye la petición
                      con las clases de practica1/modbus_tcp.py.
  desglosar()         Trama en bytes -> lista de campos (Transaction ID, Length, función...).
  leer_entero(), leer_valores(), referencia_clasica()

Aquí no hay nada de Modbus nuevo: todo se apoya en modbus_tcp.
"""

import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "practica1"))

import modbus_tcp as mb  # noqa: E402

PRESETS = {
    "Simulador (127.0.0.1:5020)": ("127.0.0.1", 5020),
    "PLC laboratorio (10.172.18.120:502)": ("10.172.18.120", 502),
}


# ---------------------------------------------------------------------------
# Funciones disponibles: qué campos pide cada una y cómo se construye la petición
# ---------------------------------------------------------------------------

class Funcion:
    """Describe una función en la ventana.

    campos     Qué entradas se habilitan: "dir", "cant", "valor", "valores", "dir_esc".
    resultado  "bits", "registros" o "escritura" (cómo se muestra la respuesta).
    prefijo    Primera cifra de la referencia clásica: 0 coils, 1 entradas, 3 input, 4 holding.
    """

    def __init__(self, codigo, nombre, campos, resultado, prefijo, construir, ayuda):
        self.codigo = codigo
        self.nombre = nombre
        self.campos = campos
        self.resultado = resultado
        self.prefijo = prefijo
        self.construir = construir
        self.ayuda = ayuda

    @property
    def etiqueta(self):
        return f"{self.codigo:02X} · {self.nombre}"

    @property
    def es_lectura(self):
        return self.codigo in (0x01, 0x02, 0x03, 0x04)

    @property
    def escribe_coils(self):
        return self.codigo in (0x05, 0x0F)


FUNCIONES = [
    Funcion(0x01, "Leer coils", ("dir", "cant"), "bits", 0,
            lambda d: mb.LeerCoils(d["dir"], d["cant"]),
            "Bits de lectura/escritura (salidas %Q en un S7). Máximo 2000."),
    Funcion(0x02, "Leer entradas discretas", ("dir", "cant"), "bits", 1,
            lambda d: mb.LeerEntradasDiscretas(d["dir"], d["cant"]),
            "Bits de solo lectura (entradas %I en un S7). Máximo 2000."),
    Funcion(0x03, "Leer holding registers", ("dir", "cant"), "registros", 4,
            lambda d: mb.LeerHoldingRegisters(d["dir"], d["cant"]),
            "Registros de 16 bits de lectura/escritura (el DB de MB_HOLD_REG). Máximo 125."),
    Funcion(0x04, "Leer input registers", ("dir", "cant"), "registros", 3,
            lambda d: mb.LeerInputRegisters(d["dir"], d["cant"]),
            "Registros de solo lectura (entradas analógicas %IW en un S7). Máximo 125."),
    Funcion(0x05, "Escribir un coil", ("dir", "valor"), "escritura", 0,
            lambda d: mb.EscribirCoil(d["dir"], d["valores_bits"][0]),
            "Valor 1/0 (on/off). ON viaja como FF 00. La respuesta es un eco."),
    Funcion(0x06, "Escribir un registro", ("dir", "valor"), "escritura", 4,
            lambda d: mb.EscribirRegistro(d["dir"], d["valores_regs"][0]),
            "Valor -32768..65535 (decimal o 0x..). Los negativos viajan en complemento a 2."),
    Funcion(0x0F, "Escribir varios coils", ("dir", "valores"), "escritura", 0,
            lambda d: mb.EscribirCoils(d["dir"], d["valores_bits"]),
            "Valores 1/0 separados por espacios. Se empaquetan 8 por byte. Máximo 1968."),
    Funcion(0x10, "Escribir varios registros", ("dir", "valores"), "escritura", 4,
            lambda d: mb.EscribirRegistros(d["dir"], d["valores_regs"]),
            "Valores separados por espacios (decimal o 0x..). Máximo 123."),
    Funcion(0x17, "Leer y escribir registros", ("dir", "cant", "dir_esc", "valores"), "registros", 4,
            lambda d: mb.LeerEscribirRegistros(d["dir"], d["cant"], d["dir_esc"], d["valores_regs"]),
            "El servidor escribe primero los valores y después lee. Lee hasta 125, escribe hasta 121."),
]
FUNCIONES_POR_ETIQUETA = {f.etiqueta: f for f in FUNCIONES}
NOMBRES_FUNCION = {f.codigo: f.nombre for f in FUNCIONES}


def referencia_clasica(prefijo, direccion):
    """Dirección de protocolo (base 0) -> referencia de manual (base 1 con prefijo de tabla)."""
    n = direccion + 1
    return f"{prefijo}{n:04d}" if n <= 9999 else f"{prefijo}{n:05d}"


def leer_entero(texto, nombre):
    texto = texto.strip()
    if not texto:
        raise ValueError(f"falta {nombre}")
    try:
        return int(texto, 0)
    except ValueError:
        raise ValueError(f"{nombre} no es un número: {texto!r}")


def leer_valores(texto, bits):
    """'1 0 on off' o '10, 0x20, -5' -> lista de bits o de enteros."""
    trozos = [t for t in re.split(r"[\s,;]+", texto.strip()) if t]
    if not trozos:
        raise ValueError("faltan valores")
    if bits:
        resultado = []
        for t in trozos:
            t2 = t.lower()
            if t2 in ("1", "on", "true"):
                resultado.append(True)
            elif t2 in ("0", "off", "false"):
                resultado.append(False)
            else:
                raise ValueError(f"valor de coil inválido (usar 1/0 u on/off): {t!r}")
        return resultado
    return [leer_entero(t, "valor") for t in trozos]


# ---------------------------------------------------------------------------
# Desglose de una trama, campo a campo (para la tabla inferior)
# ---------------------------------------------------------------------------

def _palabra(datos, i):
    return int.from_bytes(datos[i:i + 2], "big")


def desglosar(trama, sentido):
    """Trama completa (MBAP + PDU) -> lista de (campo, bytes en hex, significado)."""
    filas = []

    def campo(nombre, desde, hasta, significado):
        filas.append((nombre, mb.a_hex(trama[desde:hasta]), significado))

    if len(trama) < 8:
        return [("Trama", mb.a_hex(trama), "demasiado corta")]
    campo("Transaction ID", 0, 2, f"{_palabra(trama, 0)} · asocia respuesta y petición")
    campo("Protocol ID", 2, 4, f"{_palabra(trama, 2)} · 0 = Modbus")
    campo("Length", 4, 6, f"{_palabra(trama, 4)} bytes detrás (Unit ID + PDU)")
    campo("Unit ID", 6, 7, f"{trama[6]} · equipo de destino")

    fc = trama[7]
    pdu = trama[8:]
    base = 8
    if fc & 0x80:
        original = fc & 0x7F
        campo("Función", 7, 8, f"0x{fc:02X} = 0x{original:02X} + 0x80 → EXCEPCIÓN")
        if pdu:
            nombre = mb.NOMBRES_EXCEPCION.get(pdu[0], "DESCONOCIDA")
            campo("Código de excepción", base, base + 1, f"0x{pdu[0]:02X} {nombre}")
        return filas

    campo("Función", 7, 8, f"0x{fc:02X} {NOMBRES_FUNCION.get(fc, '(desconocida)')}")
    try:
        if sentido == "TX":
            if fc in (0x01, 0x02, 0x03, 0x04):
                campo("Dirección inicial", base, base + 2, str(_palabra(pdu, 0)))
                campo("Cantidad", base + 2, base + 4, str(_palabra(pdu, 2)))
            elif fc == 0x05:
                campo("Dirección", base, base + 2, str(_palabra(pdu, 0)))
                v = _palabra(pdu, 2)
                campo("Valor", base + 2, base + 4, "ON (FF 00)" if v == mb.COIL_ON else "OFF (00 00)")
            elif fc == 0x06:
                campo("Dirección", base, base + 2, str(_palabra(pdu, 0)))
                v = _palabra(pdu, 2)
                campo("Valor", base + 2, base + 4, f"{v} sin signo · {mb.a_con_signo(v)} con signo")
            elif fc in (0x0F, 0x10):
                campo("Dirección inicial", base, base + 2, str(_palabra(pdu, 0)))
                campo("Cantidad", base + 2, base + 4, str(_palabra(pdu, 2)))
                campo("Número de bytes", base + 4, base + 5, str(pdu[4]))
                detalle = "bits empaquetados, el primero en el bit 0" if fc == 0x0F else "2 bytes por registro"
                campo("Valores", base + 5, len(trama), detalle)
            elif fc == 0x17:
                campo("Dirección de lectura", base, base + 2, str(_palabra(pdu, 0)))
                campo("Cantidad a leer", base + 2, base + 4, str(_palabra(pdu, 2)))
                campo("Dirección de escritura", base + 4, base + 6, str(_palabra(pdu, 4)))
                campo("Cantidad a escribir", base + 6, base + 8, str(_palabra(pdu, 6)))
                campo("Número de bytes", base + 8, base + 9, str(pdu[8]))
                campo("Valores", base + 9, len(trama), "2 bytes por registro")
            else:
                campo("Datos", base, len(trama), "")
        else:
            if fc in (0x01, 0x02, 0x03, 0x04, 0x17):
                campo("Número de bytes", base, base + 1, str(pdu[0]))
                detalle = "bits empaquetados, 8 por byte" if fc in (0x01, 0x02) else "2 bytes por registro"
                campo("Datos", base + 1, len(trama), detalle)
            elif fc in (0x05, 0x06):
                campo("Dirección", base, base + 2, str(_palabra(pdu, 0)))
                campo("Valor", base + 2, base + 4, "eco de la petición")
            elif fc in (0x0F, 0x10):
                campo("Dirección inicial", base, base + 2, str(_palabra(pdu, 0)))
                campo("Cantidad escrita", base + 2, base + 4, str(_palabra(pdu, 2)))
            else:
                campo("Datos", base, len(trama), "")
    except IndexError:
        filas.append(("Datos", mb.a_hex(trama[base:]), "incompletos"))
    return filas
