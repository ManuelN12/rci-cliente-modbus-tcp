"""
menu_consola.py - Menú de terminal para usar la biblioteca modbus_tcp paso a paso.

Es lo que abre ClienteModbus.exe con doble clic:
  1. Se elige el equipo (simulador, PLC del laboratorio u otra IP).
  2. Se elige qué hacer: leer o escribir con cualquiera de las nueve funciones, repetir una lectura
     (sondeo), ver el desglose de la última trama o cambiar de equipo.

Todas las peticiones van por la MISMA conexión TCP, así que el Transaction ID va subiendo
(1, 2, 3...), y después de una excepción la siguiente petición sigue funcionando.
"""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "practica1"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import modbus_tcp as mb  # noqa: E402
from comun import FUNCIONES, desglosar, leer_entero, leer_valores, referencia_clasica  # noqa: E402

LINEA = "=" * 66

EQUIPOS = [
    ("Simulador (Ubuntu/WSL)", "127.0.0.1", 5020),
    ("PLC del laboratorio S7-1500", "10.172.18.120", 502),
]

EXPLICACION = {
    mb.ExcepcionModbus: "El servidor recibió y entendió la petición: el problema está en lo que se pide.",
    mb.ErrorTimeout: "No llegó respuesta: revisar red, puerto o Unit ID. La conexión se ha cerrado.",
    mb.ErrorConexion: "No hay conexión TCP: ¿IP y puerto correctos? ¿servidor arrancado?",
    mb.ErrorProtocolo: "La respuesta no cumple Modbus. La conexión se ha cerrado.",
}


class ClienteMenu(mb.ClienteModbusTCP):
    """Cliente que guarda la última TX y RX y las imprime solo si la traza está activada."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mostrar_traza = True
        self.ultima = {}

    def _trazar(self, sentido, trama):
        self.ultima[sentido] = bytes(trama)
        if self.mostrar_traza:
            print(f"   {sentido}: {mb.a_hex(trama)}")


# ---------------------------------------------------------------------------
# Entrada por teclado
# ---------------------------------------------------------------------------

class Volver(Exception):
    """Ctrl+C dentro de una pregunta: volver al menú."""


def preguntar(texto, por_defecto=None):
    sufijo = f" [{por_defecto}]" if por_defecto not in (None, "") else ""
    try:
        respuesta = input(f"   {texto}{sufijo}: ").strip()
    except KeyboardInterrupt:
        print()
        raise Volver
    return respuesta if respuesta else ("" if por_defecto is None else str(por_defecto))


def pausa():
    try:
        input("\n   Pulsa Enter para volver al menú...")
    except KeyboardInterrupt:
        print()


# ---------------------------------------------------------------------------
# Menú
# ---------------------------------------------------------------------------

class Menu:
    def __init__(self):
        self.cliente = None
        self.recuerdo = {"dir": "0", "cant": "10", "dir_esc": "0", "valores": "", "periodo": "1000"}

    # --- Conexión -------------------------------------------------------------

    def elegir_equipo(self):
        print(f"\n{LINEA}\n ELEGIR EQUIPO (SERVIDOR MODBUS)\n{LINEA}")
        for i, (nombre, ip, puerto) in enumerate(EQUIPOS, 1):
            print(f"  {i}. {nombre:30s} {ip}:{puerto}")
        print(f"  {len(EQUIPOS) + 1}. Otro (escribir IP y puerto)")
        actual = self.cliente
        opcion = preguntar("Opción", "1" if actual is None else "")
        if not opcion and actual is not None:
            return
        if opcion.isdigit() and 1 <= int(opcion) <= len(EQUIPOS):
            _, ip, puerto = EQUIPOS[int(opcion) - 1]
        else:
            ip = preguntar("IP", "127.0.0.1")
            puerto = self._entero_o_aviso(preguntar("Puerto", "502"), "puerto")
            if puerto is None:
                return
        unidad = self._entero_o_aviso(preguntar("Unit ID", "1"), "Unit ID")
        timeout = preguntar("Timeout en segundos", "3")
        try:
            timeout = float(timeout.replace(",", "."))
            nuevo = ClienteMenu(ip, puerto, 1 if unidad is None else unidad, timeout)
        except ValueError as e:
            print(f"\n   ARGUMENTO INVALIDO: {e}")
            return
        if self.cliente:
            nuevo.mostrar_traza = self.cliente.mostrar_traza
            self.cliente.cerrar()
        self.cliente = nuevo
        print(f"\n   Conectando con {ip}:{puerto}...")
        try:
            self.cliente.conectar()
            print("   Conexión TCP abierta.")
        except mb.ErrorConexion as e:
            print(f"   ERROR DE CONEXION: {e}")
            print("   (Puedes seguir: cada petición intentará conectar de nuevo.)")

    @staticmethod
    def _entero_o_aviso(texto, nombre):
        try:
            return leer_entero(texto, nombre)
        except ValueError as e:
            print(f"\n   ARGUMENTO INVALIDO: {e}")
            return None

    def cabecera(self):
        c = self.cliente
        estado = "conectado" if c.conectado else "desconectado"
        traza = "SI" if c.mostrar_traza else "NO"
        print(f"\n{LINEA}")
        print(f" CLIENTE MODBUS TCP  ·  {mb.AUTOR}  ·  RCI Deusto")
        print(LINEA)
        print(f" Equipo: {c.ip}:{c.puerto} ({estado})   Unit ID {c.unidad}   "
              f"Timeout {c.timeout:g} s   Traza {traza}")
        print("-" * 66)
        print("  LECTURAS                           ESCRITURAS")
        print("  1. Leer coils              (01)    5. Escribir un coil          (05)")
        print("  2. Leer entradas discretas (02)    6. Escribir un registro      (06)")
        print("  3. Leer holding registers  (03)    7. Escribir varios coils     (0F)")
        print("  4. Leer input registers    (04)    8. Escribir varios registros (10)")
        print("                                     9. Leer y escribir registros (17)")
        print("-" * 66)
        print("  S. Sondeo: repetir una lectura cada N ms (Ctrl+C para parar)")
        print("  D. Desglosar la última trama TX/RX campo a campo")
        print("  T. Activar/desactivar la traza TX/RX")
        print("  C. Cambiar de equipo o de Unit ID / timeout")
        print("  G. Abrir la interfaz gráfica (extra)")
        print("  0. Salir")

    # --- Peticiones -----------------------------------------------------------

    def pedir_datos(self, fn):
        """Pregunta los datos que necesita la función (recordando los últimos usados)."""
        r = self.recuerdo
        d = {}
        texto_dir = "Dirección de lectura (base 0)" if fn.codigo == 0x17 else "Dirección (base 0)"
        r["dir"] = preguntar(texto_dir, r["dir"])
        d["dir"] = leer_entero(r["dir"], "dirección")
        if "cant" in fn.campos:
            r["cant"] = preguntar("Cantidad a leer" if fn.codigo == 0x17 else "Cantidad", r["cant"])
            d["cant"] = leer_entero(r["cant"], "cantidad")
        if "dir_esc" in fn.campos:
            r["dir_esc"] = preguntar("Dirección de escritura", r["dir_esc"])
            d["dir_esc"] = leer_entero(r["dir_esc"], "dirección de escritura")
        if "valor" in fn.campos or "valores" in fn.campos:
            if fn.escribe_coils:
                pista = "1/0 u on/off"
            else:
                pista = "decimal, negativo o 0x.."
            if "valores" in fn.campos:
                pista += ", separados por espacios"
            texto = preguntar(f"{'Valor' if 'valor' in fn.campos else 'Valores'} ({pista})")
            valores = leer_valores(texto, fn.escribe_coils)
            if "valor" in fn.campos and len(valores) != 1:
                raise ValueError("esta función escribe un solo valor")
            d["valores_bits" if fn.escribe_coils else "valores_regs"] = valores
        return d

    def ejecutar_funcion(self, fn):
        print(f"\n {fn.etiqueta}  ·  {fn.ayuda}")
        try:
            datos = self.pedir_datos(fn)
            peticion = fn.construir(datos)
        except ValueError as e:
            print(f"\n   ARGUMENTO INVALIDO: {e}")
            print("   (La petición no se ha enviado: el cliente la rechaza antes de usar la red.)")
            return
        if fn.escribe_coils and self.cliente.ip not in ("127.0.0.1", "localhost"):
            if preguntar("En un PLC los coils son salidas físicas (%Q). ¿Escribir? (s/n)", "n").lower() != "s":
                print("   Cancelado.")
                return
        print()
        resultado = self.enviar(peticion)
        if resultado is not _ERROR:
            self.imprimir_resultado(fn, peticion, resultado)

    def enviar(self, peticion):
        """Envía y muestra los errores. Devuelve el resultado o _ERROR."""
        inicio = time.perf_counter()
        try:
            resultado = self.cliente.ejecutar(peticion)
        except mb.ErrorModbus as e:
            if isinstance(e, mb.ExcepcionModbus):
                print(f"\n   EXCEPCION 0x{e.codigo:02X} {e.nombre}")
            elif isinstance(e, mb.ErrorTimeout):
                print("\n   TIMEOUT")
            elif isinstance(e, mb.ErrorConexion):
                print(f"\n   ERROR DE CONEXION: {e}")
            else:
                print(f"\n   ERROR DE PROTOCOLO: {e}")
            print(f"   {EXPLICACION.get(type(e), '')}")
            return _ERROR
        self.ultimo_ms = (time.perf_counter() - inicio) * 1000
        return resultado

    def imprimir_resultado(self, fn, peticion, resultado):
        if fn.resultado == "escritura":
            print(f"\n   OK  (escritura confirmada por el servidor, {self.ultimo_ms:.0f} ms)")
            return
        print()
        if fn.resultado == "bits":
            print("   Dirección  Clásica  Valor")
            for i, v in enumerate(resultado):
                d = peticion.direccion + i
                print(f"   {d:>9}  {referencia_clasica(fn.prefijo, d):>7}  {int(v)}{'  ●' if v else ''}")
        else:
            print("   Dirección  Clásica  Sin signo  Con signo     Hex   Binario")
            for i, v in enumerate(resultado):
                d = peticion.direccion + i
                print(f"   {d:>9}  {referencia_clasica(fn.prefijo, d):>7}  {v:>9}  {mb.a_con_signo(v):>9}"
                      f"  0x{v:04X}   {v >> 8:08b} {v & 0xFF:08b}")
        n = len(resultado)
        print(f"\n   OK  ({n} {'leído' if n == 1 else 'leídos'} en {self.ultimo_ms:.0f} ms)")

    # --- Sondeo ---------------------------------------------------------------

    def sondeo(self):
        print("\n SONDEO: el servidor nunca avisa; el cliente pregunta una y otra vez (como un SCADA).")
        lecturas = [fn for fn in FUNCIONES if fn.es_lectura]
        for i, fn in enumerate(lecturas, 1):
            print(f"   {i}. {fn.etiqueta}")
        opcion = preguntar("Qué lectura repetir", "3")
        if not (opcion.isdigit() and 1 <= int(opcion) <= len(lecturas)):
            print("   Opción no válida.")
            return
        fn = lecturas[int(opcion) - 1]
        try:
            datos = self.pedir_datos(fn)
            peticion = fn.construir(datos)
            self.recuerdo["periodo"] = preguntar("Cada cuántos ms", self.recuerdo["periodo"])
            periodo = max(100, leer_entero(self.recuerdo["periodo"], "periodo")) / 1000
        except ValueError as e:
            print(f"\n   ARGUMENTO INVALIDO: {e}")
            return

        traza_antes = self.cliente.mostrar_traza
        self.cliente.mostrar_traza = False      # una línea por lectura, sin TX/RX
        print(f"\n   Leyendo {fn.nombre.lower().replace('leer ', '')} {peticion.direccion}..{peticion.direccion + peticion.cantidad - 1}"
              f" cada {periodo * 1000:.0f} ms. Ctrl+C para parar.\n")
        n = 0
        try:
            while True:
                resultado = self.enviar(peticion)
                if resultado is _ERROR:
                    break
                n += 1
                if fn.resultado == "bits":
                    valores = " ".join(str(int(v)) for v in resultado)
                else:
                    valores = "  ".join(f"{peticion.direccion + i}={v}" for i, v in enumerate(resultado))
                print(f"   {time.strftime('%H:%M:%S')}  #{n:<4} {valores}")
                time.sleep(periodo)
        except KeyboardInterrupt:
            print(f"\n   Sondeo parado tras {n} lecturas.")
        finally:
            self.cliente.mostrar_traza = traza_antes

    # --- Otros ----------------------------------------------------------------

    def desglose(self):
        if not self.cliente.ultima:
            print("\n   Todavía no se ha enviado ninguna trama.")
            return
        for sentido in ("TX", "RX"):
            trama = self.cliente.ultima.get(sentido)
            if trama is None:
                print(f"\n   {sentido}: no hubo (¿timeout?)")
                continue
            print(f"\n   {sentido}: {mb.a_hex(trama)}   ({len(trama)} bytes = 7 de MBAP + {len(trama) - 7} de PDU)")
            print(f"   {'Campo':24} {'Bytes':16} Significado")
            for i, (campo, bytes_hex, significado) in enumerate(desglosar(trama, sentido)):
                if i == 4:
                    print("   " + "- " * 10 + "(fin de la MBAP, empieza la PDU)")
                print(f"   {campo:24} {bytes_hex:16} {significado}")

    def abrir_ventana(self):
        print("\n   Abriendo la interfaz gráfica... (al cerrarla vuelves aquí)")
        try:
            import cliente_modbus_gui
            cliente_modbus_gui.main()
        except Exception as e:      # noqa: BLE001
            print(f"   No se pudo abrir la ventana: {e}")

    def bucle(self):
        while True:
            self.cabecera()
            try:
                opcion = preguntar("Opción").upper()
            except Volver:
                continue
            try:
                if opcion == "0":
                    break
                if opcion.isdigit() and 1 <= int(opcion) <= len(FUNCIONES):
                    # se borran las tramas anteriores para que D muestre las de esta petición
                    self.cliente.ultima = {}
                    self.ejecutar_funcion(FUNCIONES[int(opcion) - 1])
                elif opcion == "S":
                    self.sondeo()
                elif opcion == "D":
                    self.desglose()
                elif opcion == "T":
                    self.cliente.mostrar_traza = not self.cliente.mostrar_traza
                    print(f"\n   Traza {'activada' if self.cliente.mostrar_traza else 'desactivada'}.")
                    continue
                elif opcion == "C":
                    self.elegir_equipo()
                elif opcion == "G":
                    self.abrir_ventana()
                    continue
                else:
                    print("\n   Opción no válida.")
                    continue
            except Volver:
                print("   Cancelado.")
                continue
            pausa()


_ERROR = object()


def main():
    print(LINEA)
    print(" CLIENTE MODBUS TCP escrito a mano (solo socket y struct)")
    print(f" {mb.AUTOR} · Redes de Comunicaciones Industriales · Universidad de Deusto")
    print(LINEA)
    menu = Menu()
    try:
        while menu.cliente is None:
            menu.elegir_equipo()
        menu.bucle()
    except (Volver, EOFError, KeyboardInterrupt):
        pass
    if menu.cliente:
        menu.cliente.cerrar()
    print("\n   Conexión cerrada. ¡Hasta luego!")


if __name__ == "__main__":
    main()
