"""
cliente_modbus_gui.py - Ventana para usar la biblioteca modbus_tcp sin escribir órdenes.

Es un extra para el laboratorio y la demostración: la entrega de la práctica sigue siendo
practica1/modbus_tcp.py y practica1/modbus_cli.py. Esta ventana no implementa nada de Modbus:
construye las peticiones con las clases de modbus_tcp y muestra lo que viaja por la red.

Partes de la ventana
  Conexión   IP, puerto, Unit ID y timeout. Botones para el simulador y para el PLC del laboratorio.
  Petición   Función (01, 02, 03, 04, 05, 06, 0F, 10, 17), dirección, cantidad y valores.
             Las lecturas se pueden repetir cada N ms (sondeo), como haría un SCADA.
  Resultado  Una fila por bit o por registro: dirección, referencia clásica, sin signo, con signo, hex.
  Tramas     Cada TX y RX en hexadecimal, y el desglose campo a campo de la trama que se seleccione.

La red se usa en un hilo aparte para que la ventana no se congele durante un timeout.
Solo se usa la biblioteca estándar (tkinter).
"""

import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

# La biblioteca está en ../practica1 (o dentro del ejecutable, empaquetada por PyInstaller).
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "practica1"))

import modbus_tcp as mb  # noqa: E402

VERSION = "1.0"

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


# ---------------------------------------------------------------------------
# Cliente que avisa a la ventana de cada trama
# ---------------------------------------------------------------------------

class ClienteConAviso(mb.ClienteModbusTCP):
    """ClienteModbusTCP que, en vez de imprimir la traza, la pasa a una función."""

    def __init__(self, *args, al_trazar=None, **kwargs):
        super().__init__(*args, traza=True, **kwargs)
        self._al_trazar = al_trazar

    def _trazar(self, sentido, trama):
        if self._al_trazar:
            self._al_trazar(sentido, bytes(trama))


# ---------------------------------------------------------------------------
# Ventana
# ---------------------------------------------------------------------------

class Aplicacion:
    MAX_LINEAS_TRAZA = 3000

    def __init__(self, raiz):
        self.raiz = raiz
        self.cliente = None
        self.ocupado = False
        self.eventos = queue.Queue()     # mensajes del hilo de red a la ventana
        self.tramas = {}                 # id de línea de la traza -> (sentido, bytes)
        self.aviso_coils_dado = False
        self.sondeo_id = None

        raiz.title(f"Cliente Modbus TCP · {mb.AUTOR} · RCI Deusto")
        ancho_pantalla, alto_pantalla = raiz.winfo_screenwidth(), raiz.winfo_screenheight()
        raiz.geometry(f"{min(1200, ancho_pantalla - 40)}x{min(860, alto_pantalla - 80)}+20+10")
        raiz.minsize(1000, 680)
        if alto_pantalla < 900 and sys.platform == "win32":
            raiz.state("zoomed")     # pantallas pequeñas: maximizada para que quepa todo
        self._estilos()
        self._construir()
        self._al_cambiar_funcion()
        self._actualizar_estado()
        raiz.after(50, self._atender_eventos)
        raiz.protocol("WM_DELETE_WINDOW", self._salir)

    # --- Construcción de la ventana ------------------------------------------

    def _estilos(self):
        estilo = ttk.Style(self.raiz)
        if "clam" in estilo.theme_names():
            estilo.theme_use("clam")
        estilo.configure("Titulo.TLabelframe.Label", font=("Segoe UI", 10, "bold"))
        estilo.configure("Enviar.TButton", font=("Segoe UI", 10, "bold"), padding=6)
        estilo.configure("Treeview", rowheight=22)

    def _construir(self):
        r = self.raiz
        r.columnconfigure(0, weight=1)
        r.rowconfigure(1, weight=3, minsize=400)   # el panel de petición necesita ~400 px
        r.rowconfigure(2, weight=2, minsize=200)

        self._construir_conexion(r).grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))

        medio = ttk.Frame(r)
        medio.grid(row=1, column=0, sticky="nsew", padx=8, pady=4)
        medio.columnconfigure(1, weight=1)
        medio.rowconfigure(0, weight=1)
        self._construir_peticion(medio).grid(row=0, column=0, sticky="ns", padx=(0, 6))
        self._construir_resultado(medio).grid(row=0, column=1, sticky="nsew")

        self._construir_tramas(r).grid(row=2, column=0, sticky="nsew", padx=8, pady=4)

        abajo = ttk.Frame(r, relief="sunken")
        abajo.grid(row=3, column=0, sticky="ew")
        abajo.columnconfigure(0, weight=1)
        self.barra = ttk.Label(abajo, text="Listo.", anchor="w", padding=(6, 2))
        self.barra.grid(row=0, column=0, sticky="ew")
        self.contadores = ttk.Label(abajo, text="", foreground="#555", padding=(6, 2))
        self.contadores.grid(row=0, column=1, sticky="e")
        self.n_ok = self.n_exc = self.n_err = 0
        self._actualizar_contadores()

    def _construir_conexion(self, padre):
        f = ttk.LabelFrame(padre, text="Conexión", style="Titulo.TLabelframe", padding=8)
        self.var_ip = tk.StringVar(value="127.0.0.1")
        self.var_puerto = tk.StringVar(value="5020")
        self.var_unidad = tk.StringVar(value="1")
        self.var_timeout = tk.StringVar(value="3")

        def entrada(texto, var, ancho, col):
            ttk.Label(f, text=texto).grid(row=0, column=col, padx=(8, 2))
            e = ttk.Entry(f, textvariable=var, width=ancho)
            e.grid(row=0, column=col + 1, padx=(0, 6))
            return e

        entrada("IP", self.var_ip, 16, 0)
        entrada("Puerto", self.var_puerto, 7, 2)
        entrada("Unit ID", self.var_unidad, 5, 4)
        entrada("Timeout (s)", self.var_timeout, 5, 6)

        ttk.Label(f, text="Equipo").grid(row=0, column=8, padx=(8, 2))
        self.var_preset = tk.StringVar(value="Simulador (127.0.0.1:5020)")
        combo = ttk.Combobox(f, textvariable=self.var_preset, values=list(PRESETS),
                             state="readonly", width=32)
        combo.grid(row=0, column=9, padx=(0, 6))
        combo.bind("<<ComboboxSelected>>", self._aplicar_preset)
        f.columnconfigure(10, weight=1)

        botones = ttk.Frame(f)
        botones.grid(row=1, column=0, columnspan=11, sticky="ew", pady=(8, 0))
        self.btn_conectar = ttk.Button(botones, text="Conectar", command=self._conectar)
        self.btn_conectar.pack(side="left", padx=(8, 4))
        self.btn_desconectar = ttk.Button(botones, text="Desconectar", command=self._desconectar)
        self.btn_desconectar.pack(side="left", padx=4)
        self.lbl_estado = tk.Label(botones, text="", font=("Segoe UI", 10, "bold"))
        self.lbl_estado.pack(side="left", padx=(14, 4))
        ttk.Label(botones, text="(no hace falta conectar antes: Enviar conecta solo)",
                  foreground="#777").pack(side="left", padx=8)
        return f

    def _construir_peticion(self, padre):
        f = ttk.LabelFrame(padre, text="Petición", style="Titulo.TLabelframe", padding=10)

        ttk.Label(f, text="Función").grid(row=0, column=0, sticky="w")
        self.var_funcion = tk.StringVar(value=FUNCIONES[2].etiqueta)
        combo = ttk.Combobox(f, textvariable=self.var_funcion, state="readonly", width=34,
                             values=[fn.etiqueta for fn in FUNCIONES])
        combo.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        combo.bind("<<ComboboxSelected>>", lambda e: self._al_cambiar_funcion())

        self.var_dir = tk.StringVar(value="0")
        self.var_cant = tk.StringVar(value="10")
        self.var_dir_esc = tk.StringVar(value="0")
        self.var_valores = tk.StringVar(value="")
        self.entradas = {}
        filas = [("dir", "Dirección (base 0)", self.var_dir),
                 ("cant", "Cantidad", self.var_cant),
                 ("dir_esc", "Dirección de escritura", self.var_dir_esc),
                 ("valores", "Valor / valores", self.var_valores)]
        for i, (clave, texto, var) in enumerate(filas):
            etiqueta = ttk.Label(f, text=texto)
            etiqueta.grid(row=2 + i, column=0, sticky="w", pady=3)
            e = ttk.Entry(f, textvariable=var, width=18 if clave != "valores" else 24)
            e.grid(row=2 + i, column=1, sticky="ew", pady=3)
            e.bind("<Return>", lambda ev: self._enviar())
            self.entradas[clave] = (etiqueta, e)

        self.lbl_ayuda = ttk.Label(f, text="", wraplength=300, foreground="#555", justify="left")
        self.lbl_ayuda.grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 8))

        self.btn_enviar = ttk.Button(f, text="Enviar  ▶", style="Enviar.TButton", command=self._enviar)
        self.btn_enviar.grid(row=7, column=0, columnspan=2, sticky="ew")

        sondeo = ttk.LabelFrame(f, text="Sondeo, como un SCADA (solo lecturas)", padding=6)
        sondeo.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.var_sondeo = tk.BooleanVar(value=False)
        self.chk_sondeo = ttk.Checkbutton(sondeo, text="Repetir cada", variable=self.var_sondeo,
                                          command=self._al_cambiar_sondeo)
        self.chk_sondeo.grid(row=0, column=0)
        self.var_periodo = tk.StringVar(value="1000")
        ttk.Entry(sondeo, textvariable=self.var_periodo, width=7).grid(row=0, column=1, padx=4)
        ttk.Label(sondeo, text="ms").grid(row=0, column=2)
        return f

    def _construir_resultado(self, padre):
        f = ttk.LabelFrame(padre, text="Resultado", style="Titulo.TLabelframe", padding=6)
        f.columnconfigure(0, weight=1)
        f.rowconfigure(1, weight=1)
        self.lbl_resultado = tk.Label(f, text="Sin peticiones todavía.", anchor="w",
                                      font=("Segoe UI", 11, "bold"), fg="#555")
        self.lbl_resultado.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))

        columnas = ("dir", "clasica", "sin", "con", "hex", "bin")
        self.tabla = ttk.Treeview(f, columns=columnas, show="headings", height=12)
        for col, texto, ancho in [("dir", "Dirección", 90), ("clasica", "Clásica", 90),
                                  ("sin", "Sin signo", 100), ("con", "Con signo", 100),
                                  ("hex", "Hex", 90), ("bin", "Binario", 170)]:
            self.tabla.heading(col, text=texto)
            self.tabla.column(col, width=ancho, anchor="center")
        self.tabla.tag_configure("on", background="#d9f2d9")
        self.tabla.grid(row=1, column=0, sticky="nsew")
        barra = ttk.Scrollbar(f, orient="vertical", command=self.tabla.yview)
        barra.grid(row=1, column=1, sticky="ns")
        self.tabla.configure(yscrollcommand=barra.set)
        return f

    def _construir_tramas(self, padre):
        f = ttk.LabelFrame(padre, text="Tramas (haz clic en una línea para ver su desglose)",
                           style="Titulo.TLabelframe", padding=6)
        f.columnconfigure(0, weight=3)
        f.columnconfigure(2, weight=2)
        f.rowconfigure(0, weight=1)

        self.traza = tk.Text(f, height=8, font=("Consolas", 10), wrap="none",
                             background="#1e1e1e", foreground="#d4d4d4", insertbackground="white",
                             cursor="arrow")
        self.traza.grid(row=0, column=0, sticky="nsew")
        barra = ttk.Scrollbar(f, orient="vertical", command=self.traza.yview)
        barra.grid(row=0, column=1, sticky="ns")
        self.traza.configure(yscrollcommand=barra.set, state="disabled")
        self.traza.tag_configure("TX", foreground="#6cb6ff")
        self.traza.tag_configure("RX", foreground="#7ee787")
        self.traza.tag_configure("error", foreground="#ff7b72")
        self.traza.tag_configure("info", foreground="#9da5b4")
        self.traza.tag_configure("seleccion", background="#3a3d41")
        self.traza.bind("<Button-1>", self._al_clic_traza)

        derecha = ttk.Frame(f)
        derecha.grid(row=0, column=2, sticky="nsew", padx=(8, 0))
        derecha.columnconfigure(0, weight=1)
        derecha.rowconfigure(1, weight=1)
        self.lbl_desglose = ttk.Label(derecha, text="Desglose de la trama", font=("Segoe UI", 9, "bold"))
        self.lbl_desglose.grid(row=0, column=0, sticky="w")
        self.desglose = ttk.Treeview(derecha, columns=("campo", "bytes", "valor"), show="headings", height=7)
        for col, texto, ancho in [("campo", "Campo", 160), ("bytes", "Bytes", 110), ("valor", "Significado", 280)]:
            self.desglose.heading(col, text=texto)
            self.desglose.column(col, width=ancho, anchor="w")
        self.desglose.tag_configure("mbap", background="#eef3fb")
        self.desglose.grid(row=1, column=0, sticky="nsew")
        barra_d = ttk.Scrollbar(derecha, orient="vertical", command=self.desglose.yview)
        barra_d.grid(row=1, column=1, sticky="ns")
        self.desglose.configure(yscrollcommand=barra_d.set)
        ttk.Label(derecha, text="Azul: cabecera MBAP (7 bytes). Blanco: PDU.", foreground="#555").grid(
            row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Button(derecha, text="Limpiar tramas", command=self._limpiar_traza).grid(
            row=2, column=0, columnspan=2, sticky="e", pady=(4, 0))
        return f

    # --- Conexión -------------------------------------------------------------

    def _aplicar_preset(self, _evento=None):
        ip, puerto = PRESETS[self.var_preset.get()]
        self.var_ip.set(ip)
        self.var_puerto.set(str(puerto))
        if self.cliente and (self.cliente.ip, self.cliente.puerto) != (ip, puerto):
            self._desconectar()

    def _parametros(self):
        ip = self.var_ip.get().strip()
        if not ip:
            raise ValueError("falta la IP")
        puerto = leer_entero(self.var_puerto.get(), "puerto")
        unidad = leer_entero(self.var_unidad.get(), "Unit ID")
        try:
            timeout = float(self.var_timeout.get().replace(",", "."))
        except ValueError:
            raise ValueError(f"timeout no válido: {self.var_timeout.get()!r}")
        return ip, puerto, unidad, timeout

    def _cliente_actual(self):
        """Devuelve un cliente con los parámetros de la ventana (lo crea de nuevo si cambiaron)."""
        ip, puerto, unidad, timeout = self._parametros()
        c = self.cliente
        if c is None or (c.ip, c.puerto) != (ip, puerto):
            if c is not None:
                c.cerrar()
            c = ClienteConAviso(ip, puerto, unidad, timeout, al_trazar=self._en_traza)
            self.cliente = c
        else:
            mb._comprobar_entero(unidad, 0, 255, "Unit ID")
            if timeout <= 0:
                raise ValueError(f"el timeout debe ser positivo: {timeout}")
            c.unidad = unidad
            c.timeout = timeout
            if c.conectado:
                c._socket.settimeout(timeout)
        return c

    def _conectar(self):
        if self.ocupado:
            return
        try:
            cliente = self._cliente_actual()
        except ValueError as e:
            self._mostrar_error_argumento(e)
            return
        self._lanzar(lambda: (cliente.conectar(), None)[1], descripcion="Conectar",
                     al_terminar=lambda _r: self._registrar_info(
                         f"Conexión TCP abierta con {cliente.ip}:{cliente.puerto}"))

    def _desconectar(self):
        self._parar_sondeo()
        if self.cliente:
            estaba = self.cliente.conectado
            self.cliente.cerrar()
            if estaba:
                self._registrar_info("Conexión cerrada")
        self._actualizar_estado()

    def _actualizar_estado(self):
        if self.cliente and self.cliente.conectado:
            self.lbl_estado.config(text=f"● Conectado a {self.cliente.ip}:{self.cliente.puerto}", fg="#1a7f37")
        else:
            self.lbl_estado.config(text="● Desconectado", fg="#888888")

    # --- Petición -------------------------------------------------------------

    def _funcion(self):
        return FUNCIONES_POR_ETIQUETA[self.var_funcion.get()]

    def _al_cambiar_funcion(self):
        fn = self._funcion()
        textos = {"dir": "Dirección de lectura (base 0)" if fn.codigo == 0x17 else "Dirección (base 0)",
                  "cant": "Cantidad a leer" if fn.codigo == 0x17 else "Cantidad",
                  "dir_esc": "Dirección de escritura",
                  "valores": "Valor" if "valor" in fn.campos else "Valores"}
        for clave, (etiqueta, entrada) in self.entradas.items():
            activa = clave in fn.campos or (clave == "valores" and "valor" in fn.campos)
            etiqueta.config(text=textos[clave], foreground="black" if activa else "#aaaaaa")
            entrada.config(state="normal" if activa else "disabled")
        self.lbl_ayuda.config(text=fn.ayuda)
        if not fn.es_lectura and self.var_sondeo.get():
            self.var_sondeo.set(False)
            self._parar_sondeo()
        self.chk_sondeo.config(state="normal" if fn.es_lectura else "disabled")

    def _leer_formulario(self, fn):
        d = {"dir": leer_entero(self.var_dir.get(), "dirección")}
        if "cant" in fn.campos:
            d["cant"] = leer_entero(self.var_cant.get(), "cantidad")
        if "dir_esc" in fn.campos:
            d["dir_esc"] = leer_entero(self.var_dir_esc.get(), "dirección de escritura")
        if "valor" in fn.campos or "valores" in fn.campos:
            bits = fn.escribe_coils
            valores = leer_valores(self.var_valores.get(), bits)
            if "valor" in fn.campos and len(valores) != 1:
                raise ValueError("esta función escribe un solo valor")
            d["valores_bits" if bits else "valores_regs"] = valores
        return d

    def _enviar(self, desde_sondeo=False):
        if self.ocupado:
            return
        fn = self._funcion()
        try:
            datos = self._leer_formulario(fn)
            peticion = fn.construir(datos)
            cliente = self._cliente_actual()
        except ValueError as e:
            self._parar_sondeo()
            self._mostrar_error_argumento(e)
            return

        if fn.escribe_coils and not self.aviso_coils_dado and cliente.ip not in ("127.0.0.1", "localhost"):
            seguir = messagebox.askyesno(
                "Escribir coils",
                "En un PLC, los coils son salidas físicas (%Q).\n"
                "Escribirlos puede activar lo que haya conectado.\n\n¿Continuar?")
            if not seguir:
                return
            self.aviso_coils_dado = True

        self._lanzar(lambda: cliente.ejecutar(peticion), descripcion=fn.etiqueta,
                     al_terminar=lambda r: self._mostrar_resultado(fn, peticion, r),
                     desde_sondeo=desde_sondeo)

    # --- Hilo de red ----------------------------------------------------------

    def _lanzar(self, trabajo, descripcion, al_terminar, desde_sondeo=False):
        """Ejecuta `trabajo` en un hilo; el resultado vuelve por la cola a la ventana."""
        self.ocupado = True
        self.btn_enviar.config(state="disabled")
        self.btn_conectar.config(state="disabled")
        if not desde_sondeo:
            self.barra.config(text=f"{descripcion}…")

        def hilo():
            inicio = time.perf_counter()
            try:
                resultado = trabajo()
                self.eventos.put(("fin", al_terminar, resultado, None, time.perf_counter() - inicio))
            except Exception as e:      # noqa: BLE001 - se muestra en la ventana
                self.eventos.put(("fin", al_terminar, None, e, time.perf_counter() - inicio))

        threading.Thread(target=hilo, daemon=True).start()

    def _en_traza(self, sentido, trama):
        """Llamado desde el hilo de red: no se toca la ventana aquí, solo la cola."""
        self.eventos.put(("trama", sentido, trama))

    def _atender_eventos(self):
        try:
            while True:
                evento = self.eventos.get_nowait()
                if evento[0] == "trama":
                    self._registrar_trama(evento[1], evento[2])
                else:
                    _, al_terminar, resultado, error, segundos = evento
                    self.ocupado = False
                    self.btn_enviar.config(state="normal")
                    self.btn_conectar.config(state="normal")
                    if error is None:
                        al_terminar(resultado)
                        if self.barra.cget("text").endswith("…"):
                            self.barra.config(text=f"Hecho en {segundos * 1000:.0f} ms.")
                    else:
                        self._mostrar_error(error)
                    self._actualizar_estado()
        except queue.Empty:
            pass
        self.raiz.after(30, self._atender_eventos)

    # --- Resultados y errores -------------------------------------------------

    def _mostrar_resultado(self, fn, peticion, resultado):
        self.n_ok += 1
        self._actualizar_contadores()
        self.tabla.delete(*self.tabla.get_children())
        hora = time.strftime("%H:%M:%S")
        if fn.resultado == "escritura":
            n = getattr(peticion, "cantidad", 1)
            texto = f"OK · escritura confirmada ({n} elemento{'s' if n != 1 else ''} desde {peticion.direccion})"
            self.lbl_resultado.config(text=f"{texto} · {hora}", fg="#1a7f37")
            self.barra.config(text="OK")
            return
        if fn.resultado == "bits":
            self._columnas_bits()
            for i, v in enumerate(resultado):
                d = peticion.direccion + i
                self.tabla.insert("", "end", values=(d, referencia_clasica(fn.prefijo, d),
                                                     "1  ●" if v else "0  ○"),
                                  tags=("on",) if v else ())
            encendidos = sum(1 for v in resultado if v)
            self.lbl_resultado.config(
                text=f"OK · {len(resultado)} bits leídos, {encendidos} a 1 · {hora}", fg="#1a7f37")
        else:
            self._columnas_registros()
            for i, v in enumerate(resultado):
                d = peticion.direccion + i
                self.tabla.insert("", "end", values=(d, referencia_clasica(fn.prefijo, d), v,
                                                     mb.a_con_signo(v), f"0x{v:04X}",
                                                     f"{v >> 8:08b} {v & 0xFF:08b}"))
            extra = " (después de escribir)" if fn.codigo == 0x17 else ""
            n = len(resultado)
            self.lbl_resultado.config(
                text=f"OK · {n} registro{'s' if n != 1 else ''} leído{'s' if n != 1 else ''}{extra} · {hora}",
                fg="#1a7f37")
        self.barra.config(text="OK")

    def _columnas_bits(self):
        self.tabla.configure(displaycolumns=("dir", "clasica", "sin"))
        self.tabla.heading("sin", text="Valor")

    def _columnas_registros(self):
        self.tabla.configure(displaycolumns=("dir", "clasica", "sin", "con", "hex", "bin"))
        self.tabla.heading("sin", text="Sin signo")

    def _mostrar_error(self, e):
        if isinstance(e, mb.ExcepcionModbus):
            self.n_exc += 1
            texto = f"EXCEPCIÓN 0x{e.codigo:02X} {e.nombre} (función 0x{e.funcion:02X})"
            explicacion = "El servidor recibió y entendió la petición: el problema está en lo que se pide."
            color = "#b35900"
        elif isinstance(e, mb.ErrorTimeout):
            self.n_err += 1
            texto = f"TIMEOUT · {e}"
            explicacion = "No llegó respuesta: revisar red, puerto o Unit ID. Se cerró la conexión."
            color = "#cf222e"
            self._parar_sondeo()
        elif isinstance(e, mb.ErrorConexion):
            self.n_err += 1
            texto = f"ERROR DE CONEXIÓN · {e}"
            explicacion = "No hay conexión TCP con el servidor (¿IP, puerto, servidor arrancado?)."
            color = "#cf222e"
            self._parar_sondeo()
        elif isinstance(e, mb.ErrorProtocolo):
            self.n_err += 1
            texto = f"ERROR DE PROTOCOLO · {e}"
            explicacion = "La respuesta no cumple Modbus. Se cerró la conexión."
            color = "#cf222e"
            self._parar_sondeo()
        elif isinstance(e, ValueError):
            self._mostrar_error_argumento(e)
            return
        else:
            self.n_err += 1
            texto = f"ERROR · {type(e).__name__}: {e}"
            explicacion = ""
            color = "#cf222e"
            self._parar_sondeo()
        self._actualizar_contadores()
        self.tabla.delete(*self.tabla.get_children())
        self.lbl_resultado.config(text=texto, fg=color)
        self.barra.config(text=explicacion)
        self._registrar_linea(f"{texto}", "error")

    def _mostrar_error_argumento(self, e):
        self.tabla.delete(*self.tabla.get_children())
        self.lbl_resultado.config(text=f"ARGUMENTO INVÁLIDO · {e}", fg="#cf222e")
        self.barra.config(text="La petición no se ha enviado: el cliente la rechaza antes de usar la red.")

    def _actualizar_contadores(self):
        self.contadores.config(text=f"Correctas: {self.n_ok}   Excepciones: {self.n_exc}   Errores: {self.n_err}")

    # --- Traza ----------------------------------------------------------------

    def _registrar_linea(self, texto, etiqueta, trama=None):
        hora = time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"
        self.traza.configure(state="normal")
        inicio = self.traza.index("end-1c")
        self.traza.insert("end", f"{hora}  {texto}\n", (etiqueta,))
        if trama is not None:
            linea = int(inicio.split(".")[0])
            self.tramas[linea] = trama
        lineas = int(self.traza.index("end-1c").split(".")[0])
        if lineas > self.MAX_LINEAS_TRAZA:
            sobran = lineas - self.MAX_LINEAS_TRAZA
            self.traza.delete("1.0", f"{sobran + 1}.0")
            self.tramas = {k - sobran: v for k, v in self.tramas.items() if k > sobran}
        self.traza.configure(state="disabled")
        self.traza.see("end")

    def _registrar_info(self, texto):
        self._registrar_linea(texto, "info")

    def _registrar_trama(self, sentido, trama):
        self._registrar_linea(f"{sentido}: {mb.a_hex(trama)}", sentido, trama=(sentido, trama))
        self._mostrar_desglose(sentido, trama)

    def _al_clic_traza(self, evento):
        linea = int(self.traza.index(f"@{evento.x},{evento.y}").split(".")[0])
        if linea in self.tramas:
            self.traza.tag_remove("seleccion", "1.0", "end")
            self.traza.tag_add("seleccion", f"{linea}.0", f"{linea}.end")
            self._mostrar_desglose(*self.tramas[linea])
        return "break"

    def _mostrar_desglose(self, sentido, trama):
        self.desglose.delete(*self.desglose.get_children())
        self.lbl_desglose.config(text=f"Desglose de la trama {sentido} ({len(trama)} bytes: "
                                      f"7 de MBAP + {len(trama) - 7} de PDU)")
        for i, (campo, bytes_hex, valor) in enumerate(desglosar(trama, sentido)):
            self.desglose.insert("", "end", values=(campo, bytes_hex, valor), tags=("mbap",) if i < 4 else ())

    def _limpiar_traza(self):
        self.traza.configure(state="normal")
        self.traza.delete("1.0", "end")
        self.traza.configure(state="disabled")
        self.tramas.clear()
        self.desglose.delete(*self.desglose.get_children())

    # --- Sondeo ---------------------------------------------------------------

    def _al_cambiar_sondeo(self):
        if self.var_sondeo.get():
            self._tic_sondeo()
        else:
            self._parar_sondeo()

    def _tic_sondeo(self):
        if not self.var_sondeo.get():
            return
        try:
            periodo = max(100, leer_entero(self.var_periodo.get(), "periodo"))
        except ValueError:
            periodo = 1000
        self._enviar(desde_sondeo=True)
        self.sondeo_id = self.raiz.after(periodo, self._tic_sondeo)

    def _parar_sondeo(self):
        self.var_sondeo.set(False)
        if self.sondeo_id is not None:
            self.raiz.after_cancel(self.sondeo_id)
            self.sondeo_id = None

    def _salir(self):
        self._parar_sondeo()
        if self.cliente:
            self.cliente.cerrar()
        self.raiz.destroy()


def main():
    raiz = tk.Tk()
    Aplicacion(raiz)
    raiz.mainloop()


if __name__ == "__main__":
    main()
