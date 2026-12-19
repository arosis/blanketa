"""The desktop host desktop.py: file associations, file dialogs, saving attachments, printing and fonts on Linux."""
import importlib.util
import json
import os
import plistlib
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from support import ROOT, isds_sample

import app
import desktop
import isds_message
import linux_print
import update_install

PYWEBVIEW_FILE_TYPE_PATTERN = r"^([\w ]+)\((\*(?:\.(?:\w+|\*))*(?:;\*(?:\.(?:\w+|\*))*)*)\)$"

class FileAssociations(unittest.TestCase):
    FO_MIME_TYPE = "application/vnd.software602.filler.form+xml"

    def test_macos_declares_the_type_and_the_document(self):
        with open(ROOT / "macapp/Info.plist", "rb") as info:
            plist = plistlib.load(info)
        declared = next(item for item in plist["UTImportedTypeDeclarations"]
                        if item["UTTypeTagSpecification"]["public.filename-extension"] == ["fo"])
        document_types = [content_type for item in plist["CFBundleDocumentTypes"] for content_type in item["LSItemContentTypes"]]
        self.assertIn(declared["UTTypeIdentifier"], document_types)

    def test_windows_registers_the_extension(self):
        script = (ROOT / "packaging/windows/blanketa.iss").read_text(encoding="utf-8")
        self.assertIn(r'Software\Classes\.fo\OpenWithProgids"; ValueType: string; ValueName: "Blanketa.fo"', script)
        self.assertIn(r'Software\Classes\Blanketa.fo\shell\open\command', script)

    def test_linux_packages_declare_the_type(self):
        for name in ("blanketa.desktop", "install.sh"):
            self.assertIn(self.FO_MIME_TYPE, (ROOT / "packaging/linux" / name).read_text(encoding="utf-8"), name)
        for name in ("blanketa-mime.xml", "install.sh"):
            self.assertIn('<glob pattern="*.fo" weight="60"/>', (ROOT / "packaging/linux" / name).read_text(encoding="utf-8"), name)

    ASIC_TYPES = {"application/vnd.etsi.asic-e+zip": ("asice", "sce"), "application/vnd.etsi.asic-s+zip": ("asics", "scs")}

    def test_asic_containers_are_registered_on_every_platform(self):
        with open(ROOT / "macapp/Info.plist", "rb") as info:
            plist = plistlib.load(info)
        document_types = [content_type for item in plist["CFBundleDocumentTypes"] for content_type in item["LSItemContentTypes"]]
        for mime, extensions in self.ASIC_TYPES.items():
            declared = next(item for item in plist["UTImportedTypeDeclarations"]
                            if item["UTTypeTagSpecification"]["public.mime-type"] == mime)
            self.assertEqual(declared["UTTypeTagSpecification"]["public.filename-extension"], list(extensions))
            self.assertIn("public.zip-archive", declared["UTTypeConformsTo"])
            self.assertIn(declared["UTTypeIdentifier"], document_types)
        script = (ROOT / "packaging/windows/blanketa.iss").read_text(encoding="utf-8")
        self.assertIn(r'Software\Classes\Blanketa.asic\shell\open\command', script)
        for extension in ("asice", "sce", "asics", "scs"):
            self.assertIn(rf'Software\Classes\.{extension}\OpenWithProgids"; ValueType: string; ValueName: "Blanketa.asic"', script)
        for extension in ("asice", "asics"):
            self.assertIn(rf'Software\Classes\.{extension}"; ValueType: string; ValueName: ""; ValueData: "Blanketa.asic"; Tasks: asicdefault', script)
        for name in ("blanketa.desktop", "install.sh"):
            text = (ROOT / "packaging/linux" / name).read_text(encoding="utf-8")
            for mime in self.ASIC_TYPES:
                self.assertIn(mime + ";", text, name)
        for name in ("blanketa-mime.xml", "install.sh"):
            text = (ROOT / "packaging/linux" / name).read_text(encoding="utf-8")
            for mime, extensions in self.ASIC_TYPES.items():
                self.assertIn(f'<mime-type type="{mime}">', text, name)
                for extension in extensions:
                    self.assertIn(f'<glob pattern="*.{extension}"/>', text, name)

    def test_zfo_type_names_data_messages_too(self):
        description = "Formulář 602XML nebo datová zpráva (ZFO)"
        for path in ("macapp/Info.plist", "packaging/windows/blanketa.iss", "packaging/linux/blanketa-mime.xml",
                     "packaging/linux/install.sh"):
            text = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn(description, text, path)
            self.assertNotIn("Formulář 602XML (ZFO)", text, path)
        for path in ("packaging/linux/blanketa.desktop", "packaging/linux/install.sh", "packaging/linux/control"):
            self.assertIn("datových zpráv", (ROOT / path).read_text(encoding="utf-8"), path)

    def test_file_dialogs_offer_the_extension(self):
        self.assertTrue(any("*.fo" in file_type for file_type in desktop.OPEN_DIALOG_FILE_TYPES))
        for file_type in desktop.OPEN_DIALOG_FILE_TYPES:
            self.assertRegex(file_type, PYWEBVIEW_FILE_TYPE_PATTERN)
        self.assertIn('UTType(filenameExtension: "fo")', (ROOT / "macapp/main.swift").read_text(encoding="utf-8"))


class DesktopDataFileDialog(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.window = mock.Mock()

    def saved_file(self, *chosen_names):
        self.window.create_file_dialog.side_effect = [str(self.folder / name) for name in chosen_names]
        bridge = desktop.Bridge(mock.Mock(), mock.Mock())
        bridge._save_file_from_dialog(self.window, {"name": "zadost-data.xfdf", "folder": str(self.folder), "content": "XFDF",
                                                    "contents": {"xfdf": "XFDF", "fdf": "FDF"}})
        self.assertEqual(self.window.create_file_dialog.call_args.kwargs["file_types"], ("XFDF (*.xfdf)", "FDF (*.fdf)"))
        return {path.name: path.read_text(encoding="utf-8") for path in self.folder.iterdir()}

    def test_existing_file_with_the_added_extension_is_asked_about_again(self):
        (self.folder / "data.xfdf").write_text("old", encoding="utf-8")
        self.assertEqual(self.saved_file("data", "data.xfdf"), {"data.xfdf": "XFDF"})
        self.assertEqual(self.window.create_file_dialog.call_args.kwargs["save_filename"], "data.xfdf")

    def test_content_follows_the_chosen_extension(self):
        self.assertEqual(self.saved_file("data.fdf"), {"data.fdf": "FDF"})
        self.assertEqual(self.saved_file("data.XFDF"), {"data.fdf": "FDF", "data.XFDF": "XFDF"})

    def test_name_without_a_known_extension_gets_the_default_one(self):
        self.assertEqual(self.saved_file("data"), {"data.xfdf": "XFDF"})


class DesktopPdfSaving(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.window = mock.Mock()
        printing = mock.patch.object(desktop, "print_page_to_pdf")
        self.print_page_to_pdf = printing.start()
        self.addCleanup(printing.stop)

    def save(self, *chosen):
        self.window.create_file_dialog.side_effect = list(chosen)
        desktop.Bridge(mock.Mock(), mock.Mock())._save_pdf_from_dialog(self.window, {"name": "zadost.pdf", "folder": str(self.folder)})

    def page_call(self):
        reported = threading.Event()
        self.window.evaluate_js.side_effect = lambda script: setattr(self, "reporting_thread", threading.current_thread()) or reported.set()
        return reported

    def finish(self, saved):
        reported = self.page_call()
        self.print_page_to_pdf.call_args.args[2](saved)
        self.assertTrue(reported.wait(5))
        return self.window.evaluate_js.call_args.args[0]

    def test_pdf_result_reaches_the_page_from_another_thread(self):
        self.save(str(self.folder / "zadost.pdf"))
        self.finish(True)
        self.assertIsNot(self.reporting_thread, threading.current_thread())

    def test_pdf_that_fails_to_start_is_reported_on_the_page(self):
        self.print_page_to_pdf.side_effect = RuntimeError("WebView2")
        reported = self.page_call()
        self.save(str(self.folder / "zadost.pdf"))
        self.assertTrue(reported.wait(5))
        self.assertEqual(self.window.evaluate_js.call_args.args[0], "window.zfoPdfFailed && zfoPdfFailed()")

    def test_name_without_extension_asks_again_before_replacing_an_existing_pdf(self):
        (self.folder / "zadost.pdf").write_bytes(b"%PDF old")
        self.save(str(self.folder / "zadost"), None)
        self.assertEqual(self.window.create_file_dialog.call_args.kwargs["save_filename"], "zadost.pdf")
        self.print_page_to_pdf.assert_not_called()

    def test_saving_pdf_asks_where_and_reports_the_saved_file(self):
        self.save(str(self.folder / "zadost.pdf"))
        dialog = self.window.create_file_dialog.call_args.kwargs
        self.assertEqual((dialog["save_filename"], dialog["directory"], dialog["file_types"]),
                         ("zadost.pdf", str(self.folder), ("PDF (*.pdf)",)))
        self.assertEqual(self.print_page_to_pdf.call_args.args[:2], (self.window, self.folder / "zadost.pdf"))
        self.assertEqual(self.finish(True), f"window.zfoPdfSaved && zfoPdfSaved({json.dumps(str(self.folder / 'zadost.pdf'))})")

    def test_cancelled_pdf_dialog_does_nothing(self):
        self.save(None)
        self.print_page_to_pdf.assert_not_called()
        self.window.evaluate_js.assert_not_called()

    def test_failed_pdf_is_reported_on_the_page(self):
        self.save(str(self.folder / "zadost.pdf"))
        self.assertEqual(self.finish(False), "window.zfoPdfFailed && zfoPdfFailed()")

    def test_pdf_name_without_extension_gets_it(self):
        self.save(str(self.folder / "zadost"))
        self.assertEqual(self.print_page_to_pdf.call_args.args[1], self.folder / "zadost.pdf")

    def test_menu_offers_saving_as_pdf(self):
        self.assertIn('page_action("Uložit jako PDF…", "save-pdf")', (ROOT / "desktop.py").read_text(encoding="utf-8"))


class DesktopAttachmentSaving(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        port = self.server.server_address[1]
        self.session = app.new_session({"name": "zprava", "message": isds_message.read_message(isds_sample("prijata"))})
        self.window = mock.Mock()
        self.window.get_current_url.return_value = f"http://127.0.0.1:{port}/"
        self.bridge = desktop.Bridge(mock.Mock(), mock.Mock(home=f"http://127.0.0.1:{port}/", window=self.window))

    def files(self, *indexes):
        names = isds_message.read_message(isds_sample("prijata")).info["attachments"]
        return [{"url": f"/attachment?s={self.session}&i={index}", "name": names[index]["name"]} for index in indexes]

    def test_attachment_url_rule(self):
        self.assertTrue(desktop.attachment_url_is_allowed("/attachment?s=Ab_c-9&i=12"))
        for url in ("http://evil.example/attachment?s=x&i=1", "/pdf?s=x", "/attachment?s=x&i=1&j=2", "/attachment?s=x&i=1#",
                    "//evil.example/attachment?s=x&i=1", "/attachment?s=x&i=-1", 5, None):
            with self.subTest(url=url):
                self.assertFalse(desktop.attachment_url_is_allowed(url))

    def test_free_target_never_overwrites(self):
        (self.folder / "a.pdf").write_bytes(b"1")
        (self.folder / "a (2).pdf").write_bytes(b"2")
        self.assertEqual(desktop.free_target(self.folder, "a.pdf"), self.folder / "a (3).pdf")
        self.assertEqual(desktop.free_target(self.folder, "b"), self.folder / "b")
        for name in ("..", ".", "a/b", "a\\b", "a\x00b", "", "C:x.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                desktop.free_target(self.folder, name)

    def test_desktop_saves_one_attachment_where_the_user_chose(self):
        self.window.create_file_dialog.return_value = str(self.folder / "jinak.pdf")
        self.bridge.message({"action": "saveAttachment", "files": self.files(0), "folder": False})
        self.assertEqual(self.window.create_file_dialog.call_args.kwargs["save_filename"], "rozhodnuti.pdf")
        self.assertEqual((self.folder / "jinak.pdf").read_bytes(), b"%PDF-1.4\n% TEST priloha\n")
        self.window.evaluate_js.assert_called_with(f"window.zfoAttachmentSaved && zfoAttachmentSaved({json.dumps(str(self.folder / 'jinak.pdf'))})")

    def test_desktop_saves_all_into_the_folder(self):
        (self.folder / "data.xml").write_bytes(b"older")
        self.window.create_file_dialog.return_value = (str(self.folder),)
        self.bridge.message({"action": "saveAttachment", "files": self.files(0, 1, 2), "folder": True})
        self.assertEqual(self.window.create_file_dialog.call_args.args[0], self.bridge._app.webview.FileDialog.FOLDER)
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["data (2).xml", "data.xml", "evil.txt", "rozhodnuti.pdf"])
        self.assertEqual((self.folder / "data.xml").read_bytes(), b"older")
        self.window.evaluate_js.assert_called_with(f"window.zfoAttachmentSaved && zfoAttachmentSaved({json.dumps(str(self.folder))})")

    def test_a_form_closes_only_its_own_window(self):
        self.bridge.message({"action": "close"})
        self.window.destroy.assert_called_once_with()
        self.window.reset_mock()
        self.window.get_current_url.return_value = "https://evil.example/"
        self.bridge.message({"action": "close"})
        self.window.destroy.assert_not_called()

    def test_desktop_reports_a_failed_save_on_the_page(self):
        self.window.create_file_dialog.return_value = str(self.folder / "chybi" / "x.pdf")
        self.bridge.message({"action": "saveAttachment", "files": self.files(0), "folder": False})
        self.assertIn("zfoAttachmentFailed", self.window.evaluate_js.call_args.args[0])

    def test_desktop_refuses_foreign_urls_and_names(self):
        self.window.create_file_dialog.return_value = (str(self.folder),)
        for files in ([{"url": "http://evil.example/x", "name": "x"}], [{"url": f"/attachment?s={self.session}&i=0", "name": "../x"}]):
            with self.subTest(files=files):
                self.bridge.message({"action": "saveAttachment", "files": files, "folder": True})
        self.assertEqual(list(self.folder.iterdir()), [])


class DesktopContainerFileSaving(DesktopAttachmentSaving):
    def setUp(self):
        super().setUp()
        self.container = app.new_session({"entries": [b"%PDF-1.7 smlouva", b"data"], "names": ["smlouva.pdf", "data.txt"]})
        self.bridge._app.open_window = mock.Mock()

    def one(self, index=0, name="smlouva.pdf"):
        return [{"url": f"/container-file?s={self.container}&i={index}", "name": name}]

    def test_container_file_url_rule(self):
        self.assertTrue(desktop.attachment_url_is_allowed("/container-file?s=Ab_c-9&i=12"))
        for url in ("/container-file?s=x&i=1&j=2", "//evil.example/container-file?s=x&i=1", "http://127.0.0.1/container-file?s=x&i=1",
                    "/container-file?s=x&i=1#", "/container-file?s=x&i=-1", "/container-files?s=x&i=1",
                    "/container-file?s=x&i=\u0661", "/container-file?s=x&i=1\n"):
            with self.subTest(url=url):
                self.assertFalse(desktop.attachment_url_is_allowed(url))

    def test_saves_a_container_file(self):
        self.window.create_file_dialog.return_value = str(self.folder / "kopie.pdf")
        self.bridge.message({"action": "saveAttachment", "files": self.one(), "folder": False})
        self.assertEqual((self.folder / "kopie.pdf").read_bytes(), b"%PDF-1.7 smlouva")
        self.bridge._app.open_window.assert_not_called()

    def test_open_opens_the_saved_copy_in_a_new_window(self):
        self.window.create_file_dialog.return_value = str(self.folder / "kopie.pdf")
        self.bridge.message({"action": "saveAttachment", "files": self.one(), "folder": False, "open": True})
        self.bridge._app.open_window.assert_called_once_with(self.folder / "kopie.pdf")

    def test_open_with_a_cancelled_dialog_opens_nothing(self):
        self.window.create_file_dialog.return_value = None
        self.bridge.message({"action": "saveAttachment", "files": self.one(), "folder": False, "open": True})
        self.bridge._app.open_window.assert_not_called()

    def test_open_is_refused_for_a_folder_or_several_files(self):
        files = self.one() + self.one(1, "data.txt")
        for request in ({"files": self.one(), "folder": True}, {"files": files, "folder": False}, {"files": files, "folder": True}):
            with self.subTest(request=request):
                self.bridge.message({"action": "saveAttachment", "open": True, **request})
        self.window.create_file_dialog.assert_not_called()
        self.bridge._app.open_window.assert_not_called()

    def test_open_dialog_offers_containers(self):
        self.assertEqual(desktop.OPEN_DIALOG_FILE_TYPES,
                         ("Podporované soubory (*.zfo;*.fo;*.pdf;*.asice;*.sce;*.asics;*.scs)", "Všechny soubory (*.*)"))
        first = desktop.OPEN_DIALOG_FILE_TYPES[0]
        for extension in ("zfo", "fo", "pdf", "asice", "sce", "asics", "scs"):
            self.assertIn(f"*.{extension}", first)
        main = (ROOT / "macapp/main.swift").read_text(encoding="utf-8")
        for extension in ("asice", "sce", "asics", "scs"):
            self.assertIn(f'"{extension}"', main)
        self.assertIn('&i=[0-9]+\\z"#', main)


class DesktopSubmission(unittest.TestCase):
    HOME = "http://127.0.0.1:8602/"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.window = mock.Mock()
        self.window.get_current_url.return_value = self.HOME
        self.bridge = desktop.Bridge(mock.Mock(), mock.Mock(home=self.HOME, window=self.window))
        printing = mock.patch.object(desktop, "print_page_to_pdf")
        self.print_page_to_pdf = printing.start()
        self.addCleanup(printing.stop)

    def choose(self, chosen):
        self.window.create_file_dialog.return_value = chosen
        self.bridge.message({"action": "chooseSubmissionFolder", "folder": "/formulare"})

    def test_a_cancelled_folder_dialog_says_so_to_the_page(self):
        self.choose(None)
        self.window.evaluate_js.assert_called_once_with("window.zfoSubmissionFolderChosen && zfoSubmissionFolderChosen(null)")

    def server_input(self):
        return b"".join(call.args[0] for call in self.bridge._form.server.stdin.write.call_args_list)

    def test_the_chosen_folder_reaches_the_server_before_the_page(self):
        self.window.evaluate_js.side_effect = lambda _: self.assertTrue(self.server_input())
        self.choose((str(self.folder),))
        self.assertEqual(self.server_input(), (json.dumps({"submissionFolder": str(self.folder)}) + "\n").encode())

    def test_a_cancelled_choice_also_reaches_the_server(self):
        self.choose(None)
        self.assertEqual(self.server_input(), b'{"submissionFolder": null}\n')

    def test_the_chosen_folder_reaches_the_page(self):
        self.choose((str(self.folder),))
        self.window.evaluate_js.assert_called_once_with(
            f"window.zfoSubmissionFolderChosen && zfoSubmissionFolderChosen({json.dumps(str(self.folder))})")

    def test_the_pdf_is_printed_only_into_the_chosen_folder(self):
        self.choose(str(self.folder))
        (self.folder / "stary.pdf").write_bytes(b"x")
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        for path in (Path(other.name) / "zadost.pdf", self.folder / "zadost.zfo", self.folder / "stary.pdf",
                     self.folder / "sub" / ".." / "zadost.pdf", "zadost.pdf", None, 5):
            with self.subTest(path=path):
                self.bridge.message({"action": "writeSubmissionPdf", "path": str(path) if isinstance(path, Path) else path})
        self.print_page_to_pdf.assert_not_called()
        self.bridge.message({"action": "writeSubmissionPdf", "path": str(self.folder / "zadost.pdf")})
        self.assertEqual(self.print_page_to_pdf.call_args.args[:2], (self.window, self.folder / "zadost.pdf"))

    def test_the_pdf_of_the_saved_form_is_replaced(self):
        self.choose(str(self.folder))
        (self.folder / "zadost.zfo").write_bytes(b"x")
        (self.folder / "zadost.pdf").write_bytes(b"old")
        self.bridge.message({"action": "formSavedAs", "path": str(self.folder / "zadost.zfo")})
        self.bridge.message({"action": "writeSubmissionPdf", "path": str(self.folder / "zadost.pdf")})
        self.assertEqual(self.print_page_to_pdf.call_args.args[:2], (self.window, self.folder / "zadost.pdf"))

    def test_a_refused_pdf_is_reported_to_the_page(self):
        self.choose(str(self.folder))
        (self.folder / "stary.pdf").write_bytes(b"x")
        for form in (self.folder / "zadost.zfo", None):
            with self.subTest(form=form):
                self.bridge._form.path = form
                self.bridge.message({"action": "writeSubmissionPdf", "path": str(self.folder / "stary.pdf")})
                self.window.evaluate_js.assert_called_with("window.zfoPdfFailed && zfoPdfFailed()")

    def test_no_pdf_before_a_folder_was_chosen(self):
        self.bridge.message({"action": "writeSubmissionPdf", "path": str(self.folder / "zadost.pdf")})
        self.print_page_to_pdf.assert_not_called()

    def test_the_window_is_named_after_the_form_saved_into_the_chosen_folder(self):
        self.choose(str(self.folder))
        self.bridge.message({"action": "formSavedAs", "path": "/jinde/zadost.zfo"})
        self.bridge.message({"action": "formSavedAs", "path": str(self.folder / "zadost.pdf")})
        self.window.set_title.assert_not_called()
        (self.folder / "zadost.zfo").write_bytes(b"x")
        self.bridge.message({"action": "formSavedAs", "path": str(self.folder / "zadost.zfo")})
        self.window.set_title.assert_called_once_with("zadost.zfo")
        self.assertEqual(self.bridge._form.path, self.folder / "zadost.zfo")

    def test_the_form_saved_into_the_chosen_folder_becomes_a_recent_file(self):
        self.choose(str(self.folder))
        (self.folder / "zadost.zfo").write_bytes(b"x")
        self.bridge.message({"action": "formSavedAs", "path": "/jinde/zadost.zfo"})
        self.bridge._app.remember_recent_file.assert_not_called()
        self.bridge.message({"action": "formSavedAs", "path": str(self.folder / "zadost.zfo")})
        self.bridge._app.remember_recent_file.assert_called_once_with(self.folder / "zadost.zfo")

    def test_the_macos_app_remembers_the_saved_form_too(self):
        main = (ROOT / "macapp/main.swift").read_text(encoding="utf-8")
        saved_as = main[main.index('case "formSavedAs":'):main.index('case "saveAttachment":')]
        self.assertIn("RecentFiles.remember(saved)", saved_as)

    def test_a_plain_fo_form_names_the_window_too(self):
        self.choose(str(self.folder))
        (self.folder / "zadost.fo").write_bytes(b"x")
        self.bridge.message({"action": "formSavedAs", "path": str(self.folder / "zadost.fo")})
        self.window.set_title.assert_called_once_with("zadost.fo")


class RecentFiles(unittest.TestCase):
    def test_a_file_reached_through_a_link_is_remembered_once(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        real = Path(home.name).resolve() / "formulare"
        real.mkdir()
        (real / "zadost.zfo").write_bytes(b"x")
        link = Path(home.name) / "odkaz"
        link.symlink_to(real, target_is_directory=True)
        app = desktop.DesktopApp.__new__(desktop.DesktopApp)
        with mock.patch.object(desktop.DesktopApp, "_recent_files_path", return_value=Path(home.name) / "recent.json"):
            app.remember_recent_file(real / "zadost.zfo")
            app.remember_recent_file(link / "zadost.zfo")
            self.assertEqual(app.recent_files(), [str(real / "zadost.zfo")])

    def test_the_macos_app_remembers_the_file_itself(self):
        main = (ROOT / "macapp/main.swift").read_text(encoding="utf-8")
        remember = main[main.index("static func remember(_ url: URL) {"):]
        self.assertIn("let url = url.resolvingSymlinksInPath()", remember[:remember.index("\n    }\n")])


class UpdateInstall(unittest.TestCase):
    UNSAVED_CHECK = "window.zfoHasUnsavedChanges?.() === true"

    def setUp(self):
        with mock.patch.dict(sys.modules, {"webview": mock.Mock()}):
            self.app = desktop.DesktopApp()
        self.documents = [self.form("/doklady/a.zfo"), self.form(None), self.form("/doklady/b.pdf")]
        self.app.windows = list(self.documents)
        self.app.settings_window = self.form(None, kind="settings")
        self.app.servers = [form.server for form in [*self.documents, self.app.settings_window]]
        build_menu = mock.patch.object(self.app, "build_menu")
        build_menu.start()
        self.addCleanup(build_menu.stop)
        self.others = mock.patch.object(update_install, "others_running", return_value=False)
        self.others_running = self.others.start()
        self.addCleanup(self.others.stop)

    def form(self, path, kind="document"):
        form = mock.Mock(kind=kind, path=Path(path) if path else None, home="http://127.0.0.1:1/")
        form.window.get_current_url.return_value = form.home
        form.window.evaluate_js.return_value = False
        return form

    def restart_from(self, form):
        desktop.Bridge(self.app, form).message({"action": "installUpdate", "restart": True})

    def assert_refused(self, form, reason):
        form.window.evaluate_js.assert_called_with(f"window.zfoUpdateOffer && zfoUpdateOffer.restartRefused('{reason}')")
        for each in [*self.documents, self.app.settings_window]:
            each.window.destroy.assert_not_called()
        self.assertFalse(self.app.relaunch)

    def test_restart_refused_with_unsaved_window(self):
        self.documents[2].window.evaluate_js.return_value = True
        self.restart_from(self.documents[0])
        self.assert_refused(self.documents[0], "unsaved")
        self.documents[2].window.show.assert_called_once_with()
        for form in self.documents:
            self.assertIn(mock.call(self.UNSAVED_CHECK), form.window.evaluate_js.call_args_list)

    def test_failed_unsaved_check_counts_as_unsaved(self):
        for answer in (None, Exception("JavaScript error")):
            with self.subTest(answer=answer):
                if isinstance(answer, Exception):
                    self.documents[1].window.evaluate_js.side_effect = answer
                else:
                    self.documents[1].window.evaluate_js.return_value = answer
                self.restart_from(self.documents[0])
                self.assert_refused(self.documents[0], "unsaved")

    def test_restart_refused_with_other_process(self):
        self.others_running.return_value = True
        self.restart_from(self.documents[1])
        self.assert_refused(self.documents[1], "others")

    def test_restart_closes_windows_and_relaunches_with_files(self):
        self.restart_from(self.documents[1])
        for each in [*self.documents, self.app.settings_window]:
            each.window.destroy.assert_called_once_with()
        self.assertTrue(self.app.relaunch)
        self.assertEqual(self.app.relaunch_files, [str(Path("/doklady/a.zfo")), str(Path("/doklady/b.pdf"))])

    def test_quit_starts_pending_install(self):
        calls = mock.Mock()
        with mock.patch.object(update_install, "register_running", calls.register), \
                mock.patch.object(update_install, "unregister_running", calls.unregister), \
                mock.patch.object(update_install, "start_pending_install", calls.install), \
                mock.patch.object(self.app, "open_window"), \
                mock.patch.object(desktop, "hold_running_mutexes", return_value=[]):
            self.app.webview.start.side_effect = calls.start
            for server in self.app.servers:
                server.wait.side_effect = lambda timeout, server=server: calls.wait(server)
            self.app.run([])
            self.assertEqual([name for name, *_ in calls.mock_calls][:3], ["register", "start", "unregister"])
            self.assertEqual([name for name, *_ in calls.mock_calls][3:], ["wait"] * 4 + ["install"])
            calls.install.assert_called_once_with(os.getpid(), False, [])
            calls.reset_mock()
            self.app.webview.start.side_effect = lambda **_: self.restart_from(self.documents[0])
            self.app.run([])
            calls.install.assert_called_once_with(os.getpid(), True, [str(Path("/doklady/a.zfo")), str(Path("/doklady/b.pdf"))])

    def test_restart_reopens_blanketa_when_nothing_installs(self):
        files = [str(Path("/doklady/a.zfo")), str(Path("/doklady/b.pdf"))]
        with mock.patch.object(update_install, "register_running"), \
                mock.patch.object(update_install, "unregister_running"), \
                mock.patch.object(update_install, "start_pending_install") as install, \
                mock.patch.object(desktop.subprocess, "Popen") as started, \
                mock.patch.object(self.app, "open_window"), \
                mock.patch.object(desktop, "hold_running_mutexes", return_value=[]):
            for installs, restart, expected in ((False, True, [desktop.relaunch_command(files)]), (True, True, []), (False, False, [])):
                with self.subTest(installs=installs, restart=restart):
                    install.return_value = installs
                    started.reset_mock()
                    self.app.relaunch = False
                    self.app.webview.start.side_effect = (lambda **_: self.restart_from(self.documents[0])) if restart else None
                    self.app.run([])
                    self.assertEqual([call.args[0] for call in started.call_args_list], expected)

    def test_relaunch_command_starts_this_blanketa(self):
        with mock.patch.object(desktop, "FROZEN", True), mock.patch.object(desktop.sys, "executable", "/opt/Blanketa/Blanketa"):
            self.assertEqual(desktop.relaunch_command(["/doklady/a.zfo"]), ["/opt/Blanketa/Blanketa", "/doklady/a.zfo"])
        with mock.patch.object(desktop, "FROZEN", False), mock.patch.object(desktop.sys, "executable", "/venv/python"):
            self.assertEqual(desktop.relaunch_command([]), ["/venv/python", str((ROOT / "desktop.py").resolve())])

    def test_waiting_for_the_servers_is_bounded(self):
        clock = iter(range(0, 100, 3))
        servers = [mock.Mock() for _ in range(4)]
        for server in servers:
            server.wait.side_effect = desktop.subprocess.TimeoutExpired("zfo-server", 1)
        with mock.patch.object(desktop.time, "monotonic", lambda: next(clock)):
            desktop.wait_for_servers(servers)
        timeouts = [server.wait.call_args.kwargs["timeout"] for server in servers if server.wait.called]
        self.assertLessEqual(sum(timeouts), desktop.SECONDS_TO_WAIT_FOR_SERVERS)
        self.assertTrue(all(timeout > 0 for timeout in timeouts))

    def hold_mutexes(self, created, last_error=0, opened=None):
        kernel32, advapi32 = mock.Mock(), mock.Mock()
        kernel32.CreateMutexW.side_effect = created
        kernel32.OpenMutexW.return_value = opened
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.side_effect = \
            lambda sddl, revision, pointer, size: setattr(pointer._obj, "value", 0x1234) or True
        kernel32.LocalFree.side_effect = lambda descriptor: self.assertEqual(kernel32.CreateMutexW.call_count, 2)
        libraries = {"kernel32": kernel32, "advapi32": advapi32}
        with mock.patch.object(desktop, "IS_WINDOWS", True), \
                mock.patch.object(desktop.ctypes, "WinDLL", lambda name, **_: libraries[name], create=True), \
                mock.patch.object(desktop.ctypes, "get_last_error", return_value=last_error, create=True):
            return desktop.hold_running_mutexes(), kernel32, advapi32

    def test_windows_holds_the_session_and_global_running_mutexes(self):
        handles, kernel32, advapi32 = self.hold_mutexes(["session", "global"])
        self.assertEqual(handles, ["session", "global"])
        self.assertEqual([call.args[1:] for call in kernel32.CreateMutexW.call_args_list],
                         [(False, "BlanketaRunning"), (False, r"Global\BlanketaRunning")])
        self.assertEqual(advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.call_args.args[:2], ("D:(A;;GA;;;WD)", 1))
        for call in kernel32.CreateMutexW.call_args_list:
            attributes = call.args[0]._obj
            self.assertIsInstance(attributes, desktop.SecurityAttributes)
            self.assertEqual(attributes.nLength, desktop.ctypes.sizeof(desktop.SecurityAttributes))
            self.assertFalse(attributes.bInheritHandle)
            self.assertEqual(attributes.lpSecurityDescriptor, 0x1234)
        self.assertEqual(kernel32.LocalFree.call_args.args[0].value, 0x1234)
        kernel32.OpenMutexW.assert_not_called()
        with mock.patch.object(desktop, "IS_WINDOWS", False):
            self.assertEqual(desktop.hold_running_mutexes(), [])

    def test_mutex_held_by_another_user_is_opened_instead(self):
        handles, kernel32, _ = self.hold_mutexes(["session", None], last_error=desktop.ERROR_ACCESS_DENIED, opened="opened")
        self.assertEqual(handles, ["session", "opened"])
        kernel32.OpenMutexW.assert_called_once_with(desktop.SYNCHRONIZE, False, r"Global\BlanketaRunning")

    def test_global_mutex_that_cannot_be_held_is_skipped(self):
        handles, kernel32, _ = self.hold_mutexes(["session", None], last_error=2)
        self.assertEqual(handles, ["session"])
        kernel32.OpenMutexW.assert_not_called()
        handles, _, _ = self.hold_mutexes([None, None], last_error=desktop.ERROR_ACCESS_DENIED, opened=None)
        self.assertEqual(handles, [])


class LinuxPdfPrinting(unittest.TestCase):
    A4 = (595.28, 841.89)

    def test_page_fills_paper_of_its_shape(self):
        placed = linux_print.fit_page_on_paper(self.A4, (4800, 6800), 600)
        self.assertEqual(placed.rotation, 0)
        self.assertEqual((placed.x, placed.width), (0, 4800))
        self.assertAlmostEqual(placed.y * 2 + placed.height, 6800)

    def test_landscape_page_turns_onto_portrait_paper(self):
        placed = linux_print.fit_page_on_paper((self.A4[1], self.A4[0]), (4800, 6800), 600)
        self.assertEqual(placed.rotation, 90)
        self.assertLessEqual(placed.width, 4800)
        self.assertLessEqual(placed.height, 6800)
        self.assertAlmostEqual(placed.width / placed.height, self.A4[0] / self.A4[1])

    def test_image_resolution_stops_at_the_print_limit(self):
        for printer_dpi, image_dpi in ((1200, linux_print.MAX_PRINT_DPI), (150, 150)):
            with self.subTest(printer_dpi=printer_dpi):
                placed = linux_print.fit_page_on_paper(self.A4, (self.A4[0] / 72 * printer_dpi, self.A4[1] / 72 * printer_dpi), printer_dpi)
                self.assertAlmostEqual(placed.render_scale * linux_print.POINTS_PER_INCH, image_dpi)

    def test_failed_preview_opens_the_file_in_the_system_viewer(self):
        path = Path("/tmp/zfo-tisk-x.pdf")
        with mock.patch.object(linux_print, "show_print_preview", side_effect=ImportError), \
                mock.patch.object(desktop, "open_with_system") as open_with_system:
            desktop.show_print_preview_or_open(path, mock.Mock())
        open_with_system.assert_called_once_with(path)


@unittest.skipUnless(importlib.util.find_spec("pypdfium2"), "pypdfium2 is installed only on Linux")
class LinuxFontSubstitution(unittest.TestCase):
    def setUp(self):
        import pypdfium2.raw as pdfium
        self.pdfium = pdfium
        self.substitution = linux_print.FontSubstitution()
        self.substitution._system = mock.Mock()
        self.substitution._system.contents.MapFont.return_value = 0

    def map_font(self, pitch_family, charset=None):
        charset = self.pdfium.FXFONT_ANSI_CHARSET if charset is None else charset
        return self.substitution._map_font(None, 400, 0, charset, pitch_family, b"Helvetica", None)

    def test_missing_sans_serif_font_gets_liberation_sans(self):
        font = self.map_font(0)
        self.assertTrue(font)
        self.assertGreater(self.substitution._get_font_data(None, font, linux_print.WHOLE_FONT_FILE, None, 0), 0)

    def test_fixed_pitch_serif_and_symbol_fonts_stay_with_pdfium(self):
        for pitch_family, charset in ((self.pdfium.FXFONT_FF_FIXEDPITCH, None), (self.pdfium.FXFONT_FF_ROMAN, None),
                                      (0, self.pdfium.FXFONT_SYMBOL_CHARSET)):
            with self.subTest(pitch_family=pitch_family, charset=charset):
                self.assertEqual(self.map_font(pitch_family, charset), 0)

    def test_installed_system_font_wins(self):
        self.substitution._system.contents.MapFont.return_value = 1234
        self.assertEqual(self.map_font(0), 1234)


class ServerLog(unittest.TestCase):
    def test_every_host_keeps_what_the_form_server_reports_in_server_log(self):
        main = (ROOT / "macapp/main.swift").read_text(encoding="utf-8")
        self.assertIn('server.standardError = log', main)
        self.assertIn('ConfigFolder.appendingHandle(to: "server.log")', main)
        self.assertIn('certstore.config_dir() / "server.log"', (ROOT / "desktop.py").read_text(encoding="utf-8"))


class FormServerConnections(unittest.TestCase):
    CONNECTIONS_OF_A_PAGE_AND_ITS_FILES = 30

    def test_takes_every_connection_a_page_opens_at_once_while_busy(self):
        server = app.FormServer(("127.0.0.1", 0), app.Handler)
        self.addCleanup(server.server_close)
        connections = [socket.create_connection(server.server_address, timeout=1)
                       for _ in range(self.CONNECTIONS_OF_A_PAGE_AND_ITS_FILES)]
        for connection in connections:
            connection.close()

    def test_every_window_is_served_by_it(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(app, "ROOT", Path(root)), \
                mock.patch.dict(app.FORMS, clear=True), mock.patch.object(app, "FormServer") as server:
            app.main(["0"])
        server.assert_called_once_with(("127.0.0.1", 0), app.Handler)
        server.return_value.serve_forever.assert_called_once_with()
