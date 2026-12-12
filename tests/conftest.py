import os
import tempfile

# Las pruebas nunca tocan los datos reales (el config.json con el access token y los borradores de ~/Telegra.ph):
# antes de importar nada del paquete, que fija sus rutas al importarse, HOME apunta a una carpeta temporal.
# También se fija el idioma, para que los textos sean los del idioma fuente (español) vengan los .mo o no.
# tests/test_gui.py ya prepara su propio HOME/XDG temporal para el subproceso de tests/gui: aquí no se toca.
if not os.environ.get("TELEGRAPH_WRITER_GUI"):
    os.environ["HOME"] = tempfile.mkdtemp(prefix="telegraph-writer-tests-")
    os.environ["LANGUAGE"] = "es"

# tests/gui abre una ventana real: solo se recoge dentro del entorno aislado que prepara tests/test_gui.py
collect_ignore = [] if os.environ.get("TELEGRAPH_WRITER_GUI") else ["gui"]
