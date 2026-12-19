import contextlib
import ctypes
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from ctypes import wintypes
from pathlib import Path

import error_report
from file_names import free_target, is_plain_file_name

FROZEN = hasattr(sys, "_MEIPASS")
IS_WINDOWS = sys.platform == "win32"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
SERVER_START_ATTEMPTS = 300
MAX_RECENT_FILES = 10
ATTACHMENT_URL = re.compile(r"/(?:attachment|container-file)\?s=[A-Za-z0-9_-]+&i=\d+", re.ASCII)
ATTACHMENT_DOWNLOAD_SECONDS = 120
SECONDS_TO_WAIT_FOR_SERVERS = 5
RUNNING_MUTEXES = ("BlanketaRunning", "Global\\BlanketaRunning")
EVERYONE_FULL_ACCESS = "D:(A;;GA;;;WD)"
SDDL_REVISION_1 = 1
SYNCHRONIZE = 0x00100000
ERROR_ACCESS_DENIED = 5
UNSAVED_CHECK = "window.zfoHasUnsavedChanges?.() === true"
APP_ACTIONS = ("about", "check-updates", "report-error", "support")
OPEN_DIALOG_FILE_TYPES = ("Podporované soubory (*.zfo;*.fo;*.pdf;*.asice;*.sce;*.asics;*.scs)", "Všechny soubory (*.*)")


def server_command(args):
    if FROZEN:
        return [sys.executable, "--serve", *args]
    return [sys.executable, str(Path(__file__).with_name("app.py")), *args]


def is_print_file(path):
    path = Path(path).resolve()
    return (path.parent == Path(tempfile.gettempdir()).resolve() and path.name.startswith("zfo-tisk-")
            and path.suffix.lower() == ".pdf" and path.is_file())


def open_with_system(path):
    if IS_WINDOWS:
        os.startfile(path)  # noqa: S606 - a file the app itself wrote, or a mailto: link to the fixed project address
    else:
        subprocess.Popen(["xdg-open", str(path)])


def print_pdf_file(path, window):
    if IS_WINDOWS:
        open_with_system(path)
        return
    import linux_print
    linux_print.run_on_gui_thread(lambda: show_print_preview_or_open(path, window))


A4_INCHES = (8.27, 11.69)


def print_page_to_pdf(window, target, finished):
    if IS_WINDOWS:
        print_page_to_pdf_with_webview2(window, target, finished)
        return
    import linux_print
    linux_print.run_on_gui_thread(lambda: print_page_to_pdf_with_qt(window, target, finished))


def print_page_to_pdf_with_webview2(window, target, finished):
    from System import Action, Boolean, Func, Type
    from System.Threading.Tasks import Task

    def report(task):
        try:
            finished(bool(task.Result))
        except Exception:
            finished(False)

    def start():
        try:
            core = window.native.browser.webview.CoreWebView2
            settings = core.Environment.CreatePrintSettings()
            settings.PageWidth, settings.PageHeight = A4_INCHES
            settings.MarginTop = settings.MarginBottom = settings.MarginLeft = settings.MarginRight = 0
            settings.ShouldPrintBackgrounds = True
            settings.ShouldPrintHeaderAndFooter = False
            core.PrintToPdfAsync(str(target), settings).ContinueWith(Action[Task[Boolean]](report))
        except Exception:
            finished(False)

    window.native.Invoke(Func[Type](start))


def print_page_to_pdf_with_qt(window, target, finished):
    from qtpy.QtCore import QMarginsF
    from qtpy.QtGui import QPageLayout, QPageSize

    page = window.native.webview.page()

    def report(path, success):
        if path != str(target):
            return
        page.pdfPrintingFinished.disconnect(report)
        finished(bool(success))

    page.pdfPrintingFinished.connect(report)
    try:
        page.printToPdf(str(target), QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait, QMarginsF()))
    except Exception:
        page.pdfPrintingFinished.disconnect(report)
        finished(False)


def show_print_preview_or_open(path, window):
    import linux_print
    try:
        linux_print.show_print_preview(path, window.title, window.native)
    except Exception:  # whatever breaks the preview, the system viewer still prints the file
        open_with_system(path)


def reveal_in_file_manager(path):
    if IS_WINDOWS:
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        open_with_system(path.parent)


def attachment_url_is_allowed(url):
    return isinstance(url, str) and ATTACHMENT_URL.fullmatch(url) is not None


def write_downloaded(url, target):
    with urllib.request.urlopen(url, timeout=ATTACHMENT_DOWNLOAD_SECONDS) as response:  # noqa: S310 - only our own server
        partial = target.with_name(target.name + ".part")
        try:
            with open(partial, "wb") as file:
                while chunk := response.read(1 << 20):
                    file.write(chunk)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)


class SecurityAttributes(ctypes.Structure):
    _fields_ = (("nLength", wintypes.DWORD), ("lpSecurityDescriptor", wintypes.LPVOID), ("bInheritHandle", wintypes.BOOL))


def hold_running_mutexes():
    if not IS_WINDOWS:
        return []
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.CreateMutexW.restype = kernel32.OpenMutexW.restype = wintypes.HANDLE
    descriptor = wintypes.LPVOID()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            EVERYONE_FULL_ACCESS, SDDL_REVISION_1, ctypes.byref(descriptor), None):
        descriptor = wintypes.LPVOID()
    attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
    try:
        handles = [hold_mutex(kernel32, attributes, name) for name in RUNNING_MUTEXES]
    finally:
        if descriptor:
            kernel32.LocalFree(descriptor)
    return [handle for handle in handles if handle]


def hold_mutex(kernel32, attributes, name):
    handle = kernel32.CreateMutexW(ctypes.byref(attributes), False, name)
    if not handle and ctypes.get_last_error() == ERROR_ACCESS_DENIED:
        handle = kernel32.OpenMutexW(SYNCHRONIZE, False, name)
    return handle


def relaunch_command(files):
    program = [sys.executable] if FROZEN else [sys.executable, str(Path(__file__).resolve())]
    return [*program, *files]


def relaunch_without_installing(files):
    streams = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if IS_WINDOWS:
        subprocess.Popen(relaunch_command(files), creationflags=DETACHED, **streams)
    else:
        subprocess.Popen(relaunch_command(files), start_new_session=True, **streams)


def has_unsaved_changes(window):
    try:
        return window.evaluate_js(UNSAVED_CHECK) is not False
    except Exception:
        return True


def wait_for_servers(servers):
    deadline = time.monotonic() + SECONDS_TO_WAIT_FOR_SERVERS
    for server in servers:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        with contextlib.suppress(subprocess.TimeoutExpired):
            server.wait(timeout=remaining)


def refuse_restart(window, reason):
    window.evaluate_js(f"window.zfoUpdateOffer && zfoUpdateOffer.restartRefused('{reason}')")


def free_local_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Bridge:
    # pywebview exposes public attributes to the pages as window.pywebview.api, so everything else stays private.

    def __init__(self, app, form):
        self._app, self._form = app, form
        self._submission_folder = None

    def _is_showing_form_server(self, window):
        return (window.get_current_url() or "").startswith(self._form.home)

    def _ask_for_save_target(self, window, folder, name, file_types):
        chosen = window.create_file_dialog(self._app.webview.FileDialog.SAVE, directory=folder, save_filename=name,
                                           file_types=file_types)
        return Path(chosen if isinstance(chosen, str) else chosen[0]) if chosen else None

    def _save_file_from_dialog(self, window, request):
        contents = request.get("contents") or {}
        default_extension = Path(request["name"]).suffix.lstrip(".").lower()
        extensions = [default_extension, *sorted(set(contents) - {default_extension})] if contents else ["xml"]
        file_types = tuple(f"{extension.upper()} (*.{extension})" for extension in extensions)
        folder, name = request.get("folder") or "", request["name"]
        while (target := self._ask_for_save_target(window, folder, name, file_types)) is not None:
            if not contents or target.suffix.lstrip(".").lower() in contents:
                break
            completed = target.with_name(f"{target.name}.{default_extension}")
            if not completed.exists():
                target = completed
                break
            # The dialog only asked about the name without the extension; asked again, it asks before replacing.
            folder, name = str(completed.parent), completed.name
        if target is None:
            return
        target.write_text(contents.get(target.suffix.lstrip(".").lower(), request["content"]), encoding="utf-8")
        window.evaluate_js(f"window.zfoDataSaved && zfoDataSaved({json.dumps(str(target))})")

    def _save_pdf_from_dialog(self, window, request):
        folder, name = request.get("folder") or "", request["name"]
        while (target := self._ask_for_save_target(window, folder, name, ("PDF (*.pdf)",))) is not None:
            if target.suffix.lower() == ".pdf":
                break
            completed = target.with_name(f"{target.name}.pdf")
            if not completed.exists():
                target = completed
                break
            folder, name = str(completed.parent), completed.name
        if target is not None:
            self._print_pdf(window, target)

    def _print_pdf(self, window, target):
        def report(saved):
            if saved:
                window.evaluate_js(f"window.zfoPdfSaved && zfoPdfSaved({json.dumps(str(target))})")
            else:
                window.evaluate_js("window.zfoPdfFailed && zfoPdfFailed()")

        def report_off_the_gui_thread(saved):
            # Qt's evaluate_js waits for an answer that the GUI thread itself has to deliver.
            threading.Thread(target=report, args=(saved,), daemon=True).start()

        try:
            print_page_to_pdf(window, target, report_off_the_gui_thread)
        except Exception:
            report_off_the_gui_thread(False)

    def _choose_submission_folder(self, window, request):
        chosen = window.create_file_dialog(self._app.webview.FileDialog.FOLDER, directory=request.get("folder") or "")
        self._submission_folder = Path(chosen if isinstance(chosen, str) else chosen[0]) if chosen else None
        folder = json.dumps(str(self._submission_folder)) if self._submission_folder else "null"
        self._tell_server(f'{{"submissionFolder": {folder}}}')
        window.evaluate_js(f"window.zfoSubmissionFolderChosen && zfoSubmissionFolderChosen({folder})")

    def _tell_server(self, message):
        try:
            self._form.server.stdin.write(message.encode() + b"\n")
            self._form.server.stdin.flush()
        except (OSError, ValueError):
            pass

    def _is_new_file_in_submission_folder(self, path, suffixes):
        if self._submission_folder is None or not isinstance(path, str):
            return False
        target = Path(path)
        return (target.parent == self._submission_folder and is_plain_file_name(target.name)
                and target.suffix.lower() in suffixes)

    def _write_submission_pdf(self, window, request):
        path = request.get("path")
        if self._is_new_file_in_submission_folder(path, (".pdf",)) and (
                not Path(path).exists() or self._is_pdf_of_the_open_form(Path(path))):
            self._print_pdf(window, Path(path))
        else:
            window.evaluate_js("window.zfoPdfFailed && zfoPdfFailed()")

    def _is_pdf_of_the_open_form(self, path):
        return self._form.path is not None and path == self._form.path.with_suffix(".pdf")

    def _rename_after_submission(self, window, request):
        path = request.get("path")
        if self._is_new_file_in_submission_folder(path, (".zfo", ".fo")) and Path(path).is_file():
            self._form.path = Path(path)
            window.set_title(self._form.path.name)
            self._app.remember_recent_file(self._form.path)

    def _save_attachments(self, window, request):
        files = request.get("files")
        if not isinstance(files, list) or not files or not all(
                isinstance(file, dict) and attachment_url_is_allowed(file.get("url")) and is_plain_file_name(file.get("name"))
                for file in files):
            return
        open_saved = request.get("open") is True
        if open_saved and (request.get("folder") or len(files) != 1):
            return
        server = self._form.home.rstrip("/")
        try:
            saved = self._save_downloads(window, server, files, request.get("folder"))
        except OSError as error:
            window.evaluate_js(f"window.zfoAttachmentFailed && zfoAttachmentFailed({json.dumps(str(error))})")
            return
        if saved is not None:
            window.evaluate_js(f"window.zfoAttachmentSaved && zfoAttachmentSaved({json.dumps(str(saved))})")
            if open_saved:
                self._app.open_window(saved)

    def _save_downloads(self, window, server, files, into_folder):
        if into_folder:
            chosen = window.create_file_dialog(self._app.webview.FileDialog.FOLDER)
            if not chosen:
                return None
            folder = Path(chosen if isinstance(chosen, str) else chosen[0])
            for file in files:
                write_downloaded(server + file["url"], free_target(folder, file["name"]))
            return folder
        saved = self._ask_for_save_target(window, "", files[0]["name"], ())
        if saved is not None:
            write_downloaded(server + files[0]["url"], saved)
        return saved

    def message(self, msg):
        action, window = msg.get("action"), self._form.window
        if not self._is_showing_form_server(window):
            return
        if action == "open":
            self._app.open_dialog(window)
        elif action == "openFile":
            self._app.open_window(Path(msg["path"]))
        elif action == "recent":
            window.evaluate_js(f"window.zfoRecent && zfoRecent({json.dumps(self._app.recent_files())})")
        elif action == "reveal":
            reveal_in_file_manager(Path(msg["path"]))
        elif action == "printPdf" and is_print_file(msg["path"]):
            print_pdf_file(Path(msg["path"]), window)
        elif action == "openUrl" and str(msg.get("url", "")).startswith(("https://", "http://")):
            webbrowser.open(msg["url"])
        elif action == "reportError" and (link := error_report.mail_link(msg.get("subject"), msg.get("body"))):
            open_with_system(link)
        elif action == "saveFile":
            self._save_file_from_dialog(window, msg)
        elif action == "savePdf":
            self._save_pdf_from_dialog(window, msg)
        elif action == "saveAttachment":
            self._save_attachments(window, msg)
        elif action == "chooseSubmissionFolder":
            self._choose_submission_folder(window, msg)
        elif action == "writeSubmissionPdf":
            self._write_submission_pdf(window, msg)
        elif action == "formSavedAs":
            self._rename_after_submission(window, msg)
        elif action == "installUpdate":
            self._app.install_update(window)
        elif action == "close":
            window.destroy()


class FormWindow:
    def __init__(self, app, path=None, kind="document"):
        self.path, self.kind = path, kind
        # The port is chosen here: a windowed Windows build has no stdout to report one on.
        port = free_local_port()
        self.server = self._start_server(port)
        self.server_stop_requested = False
        threading.Thread(target=self._record_unexpected_server_exit, daemon=True).start()
        self.home = f"http://127.0.0.1:{port}/"
        if kind == "settings":
            title, size = "Nastavení", {"width": 520, "height": 460, "resizable": False}
        else:
            title, size = path.name if path else "Blanketa", {"width": 1280, "height": 900}
        self.window = app.webview.create_window(title, self.home, js_api=Bridge(app, self), text_select=True, **size)
        self.window.events.closed += self.stop_server
        self.window.events.loaded += self.return_to_form_server

    def _start_server(self, port):
        import certstore
        env = dict(os.environ, ZFO_DESKTOP="1", ZFO_WATCH_STDIN="1")
        if self.kind == "settings":
            mode = ["--settings"]
        else:
            mode = ["--file", str(self.path)] if self.path else ["--empty"]
        args = mode + [str(port)]
        log = certstore.config_dir() / "server.log"
        with open(log, "ab") as errors:
            server = subprocess.Popen(server_command(args), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                      stderr=errors, env=env, creationflags=NO_WINDOW)
        self._wait_for_server(server, port, log)
        return server

    @staticmethod
    def _wait_for_server(server, port, log):
        for _ in range(SERVER_START_ATTEMPTS):
            if server.poll() is not None:
                raise RuntimeError(f"Server formuláře se nespustil, podrobnosti jsou v {log}")
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)

    def return_to_form_server(self):
        if not (self.window.get_current_url() or self.home).startswith(self.home):
            self.window.load_url(self.home)

    def _record_unexpected_server_exit(self):
        exit_code = self.server.wait()
        if not self.server_stop_requested:
            import crash_report
            crash_report.record_server_exit(exit_code)

    def stop_server(self):
        self.server_stop_requested = True
        if self.server.poll() is None:
            self.server.stdin.close()
            self.server.terminate()


class DesktopApp:
    def __init__(self):
        import webview
        self.webview = webview
        self.windows = []
        self.settings_window = None
        self.relaunch, self.relaunch_files = False, []
        self.servers = []

    def _recent_files_path(self):
        import certstore
        return certstore.config_dir() / "recent.json"

    def recent_files(self):
        path = self._recent_files_path()
        remembered = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        return [file for file in remembered if Path(file).exists()][:MAX_RECENT_FILES]

    def remember_recent_file(self, path):
        path = Path(path).resolve()
        others = [file for file in self.recent_files() if file != str(path)]
        self._recent_files_path().write_text(json.dumps([str(path)] + others), encoding="utf-8")

    def open_window(self, path=None):
        path = path.resolve() if path else None
        empty_windows = [form for form in self.windows if form.kind == "document" and form.path is None] if path else []
        form = FormWindow(self, path)
        self.servers.append(form.server)
        self.windows.append(form)
        form.window.events.closed += lambda: self.windows.remove(form)
        if path:
            self.remember_recent_file(path)
        for empty_window in empty_windows:
            empty_window.window.destroy()
        return form

    def open_settings(self):
        self._note_active_document_window()
        if self.settings_window:
            self.settings_window.window.restore()
            self.settings_window.window.show()
            return
        self.settings_window = FormWindow(self, kind="settings")
        self.servers.append(self.settings_window.server)
        self.settings_window.window.events.closed += self._forget_settings_window

    def _forget_settings_window(self):
        self.settings_window = None

    def _settings_window_is_active(self):
        return self.settings_window is not None and self.webview.active_window() is self.settings_window.window

    def _note_active_document_window(self):
        active = self.webview.active_window()
        for form in self.windows:
            if form.window is active:
                self.windows.remove(form)
                self.windows.append(form)
                return form
        return None

    def open_dialog(self, window):
        chosen = window.create_file_dialog(self.webview.FileDialog.OPEN, allow_multiple=True,
                                           file_types=OPEN_DIALOG_FILE_TYPES)
        for path in chosen or []:
            self.open_window(Path(path))

    def _send_action_to_page(self, name):
        if self._settings_window_is_active() and name not in APP_ACTIONS:
            return
        script = f"window.zfoAction && zfoAction({json.dumps(name)})"
        active = self._note_active_document_window()
        form = active or (self.windows[-1] if self.windows else None)
        if form:
            if not active:
                form.window.restore()
                form.window.show()
            form.window.evaluate_js(script)
            return
        if name not in APP_ACTIONS:
            return
        form, unsent = self.open_window(), [script]
        form.window.events.loaded += lambda: unsent and form.window.evaluate_js(unsent.pop())

    def install_update(self, requesting):
        import update_install
        if update_install.others_running():
            refuse_restart(requesting, "others")
            return
        unsaved = [form for form in self.windows if form.kind == "document" and has_unsaved_changes(form.window)]
        if unsaved:
            unsaved[0].window.restore()
            unsaved[0].window.show()
            refuse_restart(requesting, "unsaved")
            return
        self.relaunch_files = [str(form.path) for form in self.windows if form.kind == "document" and form.path]
        self.relaunch = True
        for form in [*self.windows, *([self.settings_window] if self.settings_window else [])]:
            form.window.destroy()

    def build_menu(self):
        from webview.menu import Menu, MenuAction, MenuSeparator

        def page_action(title, name):
            return MenuAction(title, lambda: self._send_action_to_page(name))

        return [
            Menu("Soubor", [
                MenuAction("Otevřít…", lambda: self.open_dialog(self.webview.active_window())),
                MenuSeparator(),
                MenuAction("Nastavení…", self.open_settings),
                MenuSeparator(),
                page_action("Uložit bez podpisu (Ctrl+S)", "save-plain"),
                page_action("Podepsat a uložit… (Ctrl+Shift+S)", "save"),
                MenuSeparator(),
                page_action("Tisk… (Ctrl+P)", "print"),
                page_action("Uložit jako PDF…", "save-pdf"),
                page_action("Připravit k odeslání…", "prepare-submission"),
            ]),
            Menu("Formulář", [
                page_action("Přepočítat hodnoty (F9)", "recalc"),
                page_action("Zkontrolovat formulář (Shift+F9)", "check"),
                MenuSeparator(),
                page_action("Obnovit výchozí hodnotu pole", "reset-field"),
                page_action("Obnovit výchozí hodnoty v celém formuláři…", "reset"),
                MenuSeparator(),
                page_action("Import dat do formuláře…", "import-data"),
                page_action("Uložit data do souboru…", "export-data"),
            ]),
            Menu("Zobrazení", [
                page_action("Najít… (Ctrl+F)", "find"),
                MenuSeparator(),
                page_action("Zvětšit (Ctrl++)", "zoom-in"),
                page_action("Zmenšit (Ctrl+-)", "zoom-out"),
                page_action("Přizpůsobit šířce okna", "zoom-fit"),
                MenuSeparator(),
                page_action("Nápověda k poli", "help"),
                page_action("Informace o formuláři a podpisech", "panel"),
            ]),
            Menu("Nápověda", [
                page_action("O aplikaci Blanketa", "about"),
                page_action("Zkontrolovat aktualizace…", "check-updates"),
                page_action("Nahlásit chybu…", "report-error"),
                page_action("Podpořit Blanketu…", "support"),
            ]),
        ]

    def run(self, paths):
        import certstore
        import update_install
        with contextlib.suppress(OSError):
            update_install.register_running()
        self.running_mutexes = hold_running_mutexes()
        for path in paths or [None]:
            self.open_window(path)
        try:
            self.webview.start(gui="qt" if sys.platform.startswith("linux") else None, menu=self.build_menu(), private_mode=False,
                               storage_path=str(certstore.config_dir() / "webview"))
        finally:
            update_install.unregister_running()
        wait_for_servers(self.servers)
        if not update_install.start_pending_install(os.getpid(), self.relaunch, self.relaunch_files) and self.relaunch:
            relaunch_without_installing(self.relaunch_files)


def main(argv):
    if argv[:1] == ["--serve"]:
        import app
        app.main(argv[1:])
        return
    DesktopApp().run([Path(argument) for argument in argv if not argument.startswith("-")])


if __name__ == "__main__":
    main(sys.argv[1:])
