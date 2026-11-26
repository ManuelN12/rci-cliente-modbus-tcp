"""
lanzador.py - Punto de entrada del ejecutable ClienteModbus.exe (PyInstaller).

    Doble clic                       -> menú en la terminal (menu_consola)
    ClienteModbus.exe gui            -> interfaz gráfica (cliente_modbus_gui), extra
    ClienteModbus.exe ARGUMENTOS     -> igual que modbus_cli.py, por ejemplo:
        ClienteModbus.exe --ip 10.172.18.120 --puerto 502 --traza leer-holding 0 5

El código Modbus es siempre el de practica1/modbus_tcp.py: aquí solo se elige cómo usarlo.
"""

import os
import sys

CARPETA = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(CARPETA, "..", "practica1"))
sys.path.insert(0, CARPETA)


def main():
    argumentos = sys.argv[1:]
    if not argumentos:
        import menu_consola
        try:
            menu_consola.main()
        except Exception:                            # noqa: BLE001
            # Con doble clic la ventana se cerraría sin dejar ver el error: se muestra y se espera.
            import traceback
            traceback.print_exc()
            input("\nHa ocurrido un error inesperado. Pulsa Enter para cerrar...")
    elif argumentos[0].lower() in ("gui", "--gui", "ventana"):
        import cliente_modbus_gui
        cliente_modbus_gui.main()
    else:
        import modbus_cli
        sys.exit(modbus_cli.main(argumentos))


if __name__ == "__main__":
    main()
