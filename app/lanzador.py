"""
lanzador.py - Punto de entrada del ejecutable ClienteModbus.exe (PyInstaller).

    Doble clic                      -> abre la ventana (cliente_modbus_gui)
    ClienteModbus.exe ARGUMENTOS    -> funciona igual que modbus_cli.py, por ejemplo:
        ClienteModbus.exe --ip 10.172.18.120 --puerto 502 --traza leer-holding 0 5

El código Modbus es siempre el de practica1/modbus_tcp.py: aquí solo se elige cómo usarlo.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "practica1"))


def _ocultar_consola_propia():
    """En Windows, con doble clic, oculta la ventana negra de consola que abre el .exe.

    Si el .exe se lanzó desde una consola ya abierta (cmd, PowerShell), esa consola es del
    usuario y no se oculta: se detecta porque hay más de un proceso usándola.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        ventana = kernel32.GetConsoleWindow()
        if not ventana:
            return
        procesos = (ctypes.c_uint * 8)()
        if kernel32.GetConsoleProcessList(procesos, 8) <= 1:
            ctypes.windll.user32.ShowWindow(ventana, 0)   # SW_HIDE
    except Exception:   # noqa: BLE001 - si falla, la consola simplemente se queda visible
        pass


def main():
    if len(sys.argv) > 1:
        import modbus_cli
        sys.exit(modbus_cli.main(sys.argv[1:]))
    _ocultar_consola_propia()
    import cliente_modbus_gui
    cliente_modbus_gui.main()


if __name__ == "__main__":
    main()
