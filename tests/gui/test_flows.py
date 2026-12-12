"""Flujos principales sobre la ventana real. No se ejecutan sueltos: los lanza tests/test_gui.py, que les da un
servidor X, un bus D-Bus y un HOME/XDG temporales (así `pytest` nunca abre ventanas en el escritorio del usuario)."""
import os
import socket
import sys
import threading
import time

import pytest
from gi.repository import Gtk

from telegraph_writer import config as config_module
from telegraph_writer.ui import gui as gui_module


def pump(condition=lambda: False, timeout: float = 15, what: str = ""):
    """Hace girar el bucle de GTK hasta que se cumpla `condition`."""
    context = gui_module.GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"Se agotó el tiempo esperando: {what}")
        if not context.iteration(False):
            time.sleep(0.01)


def settle():
    """Despacha lo que haya quedado pendiente para la interfaz."""
    context = gui_module.GLib.MainContext.default()
    for _ in range(200):
        if not context.iteration(False):
            break


def walk(widget):
    """Recorre un widget y sus descendientes (GTK 4 no tiene get_children())."""
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from walk(child)
        child = child.get_next_sibling()


def toplevel(kind, timeout: float = 5):
    """La ventana/diálogo visible más reciente de ese tipo (p. ej. tras abrir Ajustes o Acerca de)."""
    pump(lambda: any(isinstance(w, kind) and w.get_visible() for w in Gtk.Window.list_toplevels()),
         timeout=timeout, what=f"que se abra {kind.__name__}")
    return next(w for w in Gtk.Window.list_toplevels() if isinstance(w, kind) and w.get_visible())


@pytest.fixture(scope="session")
def app():
    # Salvaguarda: sin el entorno aislado se escribiría sobre los ajustes reales
    assert os.environ.get("TELEGRAPH_WRITER_GUI") == "1"
    assert config_module.CONFIG_FILE.is_relative_to(os.environ["HOME"])
    assert config_module.DRAFT_DIR.is_relative_to(os.environ["HOME"])
    application = gui_module.TelegraphWriter()
    assert application.register(None)
    return application


@pytest.fixture(autouse=True)
def isolation(monkeypatch):
    """Sin red, sin navegador real, sin relanzar el proceso, y cualquier excepción en un callback hace fallar
    la prueba (GTK solo las imprime: la interfaz se quedaría a medias sin avisar)."""
    def refuse(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise OSError(f"las pruebas de interfaz no usan la red: {address}")
        return real_connect(sock, address)

    real_connect = socket.socket.connect
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(gui_module.webbrowser, "open",
                         lambda url: pytest.fail(f"intento de abrir el navegador real: {url}"))
    monkeypatch.setattr(gui_module.subprocess, "Popen",
                         lambda *_args, **_kwargs: pytest.fail("intento de relanzar el proceso"))
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda _type, error, _trace: errors.append(repr(error)))
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(repr(args.exc_value)))
    yield
    assert not errors


@pytest.fixture
def window(app, isolation):
    """La ventana ya presentada, con los ajustes reales (los de esta sesión aislada) limpios de una prueba anterior.

    TelegraphWriter es una Gtk.Application que construye su ventana una sola vez (on_activate no la recrea si ya
    existe), así que en vez de una ventana nueva por prueba como en Comic Identify, cada prueba reinicia su estado."""
    config_module.CONFIG_FILE.unlink(missing_ok=True)
    if not hasattr(app, "window"):
        app.activate()
    else:
        app.window.present()
    if app.preview_visible:
        app.set_preview_visible(False)
    app.draft_dir = config_module.DRAFT_DIR
    app.reset_editor()
    app.pages = []
    app.load_pages()
    settle()
    yield app
    settle()


def test_window_starts_without_a_token(window):
    app = window
    assert app.window.get_visible()
    assert not app.update_button.get_sensitive()
    assert app.statusbar.get_text().startswith("Sin configurar")
    assert app.connection_label.get_text() == "Sin configurar"


def test_load_pages_with_a_token_populates_the_sidebar(window, monkeypatch):
    app = window
    config_module.write_config({"access_token": "tok"})
    pages = [{"path": "a", "title": "Uno", "views": 3}, {"path": "b", "title": "Dos", "views": 0}]
    monkeypatch.setattr(gui_module, "fetch_all_pages", lambda token: (pages, len(pages)))
    app.load_pages()
    settle()
    assert app.connection_label.get_text() == "Conectado"
    assert app.article_count_label.get_text() == "2 artículos"
    rows = [widget for widget in walk(app.article_list) if isinstance(widget, Gtk.ListBoxRow)]
    assert len(rows) == 2


def test_new_article_asks_before_discarding_changes(window):
    app = window
    app.title_entry.set_text("Sin guardar")
    app.new_article()   # hay cambios: pide confirmación (diálogo nativo) en vez de limpiar de inmediato
    settle()
    assert app.title_entry.get_text() == "Sin guardar"

    app.mark_clean()
    app.new_article()   # sin cambios: limpia directamente
    settle()
    assert app.title_entry.get_text() == ""
    assert app.statusbar.get_text() == "Nuevo artículo"


def test_save_and_reopen_a_draft(window, tmp_path):
    app = window
    app.title_entry.set_text("Mi artículo")
    app.editor.get_buffer().set_text("Contenido **fuerte**")
    draft = tmp_path / "articulo.md"

    assert app.write_draft(str(draft))
    assert draft.read_text(encoding="utf-8") == "Contenido **fuerte**"
    assert draft.with_suffix(".telegraph.json").exists()
    app.current_file = str(draft)

    app.reset_editor()
    assert app.title_entry.get_text() == ""

    app.load_draft(draft)
    settle()
    assert app.title_entry.get_text() == "Mi artículo"
    assert app.editor_text() == "Contenido **fuerte**"
    assert app.current_file == str(draft)
    assert not app.is_dirty()


def test_publish_without_a_title_shows_a_message(window):
    app = window
    config_module.write_config({"access_token": "tok"})
    app.editor.get_buffer().set_text("Hola")
    app.publish()
    dialog = toplevel(Gtk.MessageDialog)
    assert "título" in dialog.get_property("text")
    dialog.emit("response", Gtk.ResponseType.OK)
    settle()
    assert app.current_path is None


def test_publish_creates_an_article(window, monkeypatch):
    app = window
    config_module.write_config({"access_token": "tok"})
    app.title_entry.set_text("Nuevo artículo")
    app.editor.get_buffer().set_text("Hola")

    def fake_api(method, params, path=None):
        assert method == "createPage" and params["access_token"] == "tok"
        return {"path": "p1", "url": "https://telegra.ph/p1"}

    monkeypatch.setattr(gui_module, "telegraph_api", fake_api)
    monkeypatch.setattr(gui_module, "fetch_all_pages", lambda token: ([], 0))
    app.publish()
    settle()
    assert app.current_path == "p1" and app.current_url == "https://telegra.ph/p1"
    assert app.update_button.get_sensitive()
    assert not app.is_dirty()
    # publish() recarga la lista al terminar: lo último en el estado es ese recuento, no el aviso de publicado
    assert app.statusbar.get_text() == "0 artículos cargados"

    # Publicar un artículo ya publicado no debe crear un duplicado
    app.publish()
    dialog = toplevel(Gtk.MessageDialog)
    assert "ya existe" in dialog.get_property("text")
    dialog.emit("response", Gtk.ResponseType.OK)
    settle()


def test_update_article_rewrites_the_open_draft(window, monkeypatch, tmp_path):
    app = window
    config_module.write_config({"access_token": "tok"})
    draft = tmp_path / "articulo.md"
    app.current_file = str(draft)
    app.current_path = "p1"
    app.title_entry.set_text("Título editado")
    app.editor.get_buffer().set_text("Texto editado")

    monkeypatch.setattr(gui_module, "telegraph_api",
                         lambda method, params, path=None: {"url": "https://telegra.ph/p1-editado"})
    monkeypatch.setattr(gui_module, "fetch_all_pages", lambda token: ([], 0))
    app.update_article()
    settle()
    assert app.current_url == "https://telegra.ph/p1-editado"
    assert draft.read_text(encoding="utf-8") == "Texto editado"
    # update_article() también recarga la lista al terminar
    assert app.statusbar.get_text() == "0 artículos cargados"


def test_settings_dialog_saves_the_token_and_the_draft_folder(window, tmp_path):
    app = window
    app.settings()
    dialog = toplevel(Gtk.Dialog)
    entries = [widget for widget in walk(dialog) if isinstance(widget, Gtk.Entry)]
    buttons = {widget.get_label(): widget for widget in walk(dialog) if isinstance(widget, Gtk.Button)}
    folder = tmp_path / "borradores"
    folder.mkdir()
    entries[0].set_text("  token-secreto  ")
    entries[1].set_text(str(folder))

    buttons["Guardar"].emit("clicked")
    pump(lambda: not dialog.get_visible(), what="que se cierren los Ajustes")
    settle()

    saved = config_module.read_config()
    assert saved["access_token"] == "token-secreto"
    assert saved["draft_dir"] == str(folder)
    assert app.draft_dir == folder


def test_insert_image_shows_the_error_from_catbox(window, monkeypatch, tmp_path):
    """El selector de archivos no se simula: se llama directamente al método que atiende su resultado."""
    app = window
    image = tmp_path / "foto.jpg"
    image.write_bytes(b"no hace falta que sea una imagen real: upload_image esta sustituido")

    class FakeFile:
        def get_path(self):
            return str(image)

    class FakeDialog:
        def open_finish(self, _result):
            return FakeFile()

    monkeypatch.setattr(gui_module, "upload_image",
                         lambda path: (_ for _ in ()).throw(RuntimeError("Catbox rechazó la imagen: boom")))
    app.image_selected(FakeDialog(), None)
    dialog = toplevel(Gtk.MessageDialog)
    assert "boom" in dialog.get_property("text")
    dialog.emit("response", Gtk.ResponseType.OK)
    settle()
    assert app.statusbar.get_text() == "Error al subir la imagen"


def test_preview_panel_or_browser_fallback(window, monkeypatch):
    app = window
    opened = []
    monkeypatch.setattr(gui_module.webbrowser, "open", lambda url: opened.append(url))
    app.editor.get_buffer().set_text("Texto de prueba sin imágenes")

    if gui_module.webkit_available():
        app.preview_button.set_active(True)
        pump(lambda: app.preview_ready, what="que cargue la vista previa")
        assert app.preview_visible
        app.preview_button.set_active(False)
        assert not app.preview_visible
        assert not opened
    else:
        app.preview_button.emit("clicked")
        settle()
        assert opened and opened[0].startswith("file://")


def test_about_dialog(window):
    app = window
    before = set(Gtk.Window.list_toplevels())
    app.about()
    settle()
    about = [w for w in set(Gtk.Window.list_toplevels()) - before if isinstance(w, Gtk.AboutDialog)]
    assert len(about) == 1
    assert about[0].get_version()
    about[0].destroy()
