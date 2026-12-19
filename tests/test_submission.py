"""Preparing a form for submission: which buttons send it, whom the form names, and what gets saved."""
import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from lxml import etree
from support import ROOT, form_with_stylesheets, page_data, stylesheet

import app
from zfoengine import api as engine
from zfoengine import form_scripts, submission

FM = "http://software602.cz/forms"
ISDS = "http://isds.czechpoint.cz/v20/MessageCreate"


def profile(identifier, method, action):
    element = etree.Element(f"{{{FM}}}submit", Id=identifier, method=method)
    element.set("action", action)
    return element


def form_root(profiles):
    root = etree.Element("{http://www.w3.org/1999/XSL/Format}root", nsmap={"fm": FM})
    parameters = etree.SubElement(root, f"{{{FM}}}formparams")
    for identifier, method, action in profiles:
        parameters.append(profile(identifier, method, action))
    return root


def envelope(databox, subject):
    return etree.fromstring(
        f'<d:root xmlns:d="urn:x" xmlns:p="{ISDS}"><p:dmDm><p:MessageCreate><p:dmEnvelope>'
        f"<p:dbIDRecipient>{databox}</p:dbIDRecipient><p:dmAnnotation>{subject}</p:dmAnnotation>"
        "</p:dmEnvelope></p:MessageCreate></p:dmDm></d:root>")


PROFILES = [
    ("save_data", "file", ""),
    ("govtalk_send", "govtalk", "https://example.org/govtalk"),
    ("CreateMessage", "soap", "https://ws1.mojedatovaschranka.cz/DS/dz"),
    ("Odhlaseni", "soap", "$(Eval(//@isds_send_get))"),
]


class SubmissionProfiles(unittest.TestCase):
    def test_sending_profiles_are_submissions(self):
        for method in ("soap", "http", "govtalk", "email", "SOAP"):
            self.assertTrue(submission.is_submission_profile(
                profile("CreateMessage", method, "https://ws1.mojedatovaschranka.cz/DS/dz")), method)

    def test_logout_saving_and_loading_are_not(self):
        for element in (profile("Odhlaseni", "soap", "$(Eval(//@isds_send_get))"),
                        profile("x", "soap", "https://www.mojedatovaschranka.cz/as/processLogout?uri=x"),
                        profile("save_data", "file", ""),
                        profile("save_xml", "http", "https://example.org"),
                        profile("load_data", "http", "https://example.org"),
                        profile("y", "", "https://example.org")):
            self.assertFalse(submission.is_submission_profile(element), element.get("Id"))

    def test_profiles_of_a_form_in_document_order(self):
        self.assertEqual(submission.submission_profiles(form_root(PROFILES)), ["govtalk_send", "CreateMessage"])


class Recipient(unittest.TestCase):
    def test_data_box_and_subject_of_the_envelope(self):
        self.assertEqual(submission.recipient(envelope("5ffu6xk", "Oznámení o nástupu do zaměstnání")),
                         {"databox": "5ffu6xk", "subject": "Oznámení o nástupu do zaměstnání"})

    def test_a_form_without_an_envelope_names_nobody(self):
        self.assertEqual(submission.recipient(etree.fromstring("<d:root xmlns:d='urn:x'/>")),
                         {"databox": None, "subject": None})

    def test_anything_but_a_data_box_id_is_not_shown(self):
        for text in ("", "5ffu6x", "5FFU6XK", "&lt;b&gt;5ffu6xk&lt;/b&gt;", "5ffu6xk1", "5ffu 6xk"):
            self.assertIsNone(submission.recipient(envelope(text, "x"))["databox"], text)

    def test_subject_is_plain_and_short(self):
        self.assertEqual(submission.recipient(envelope("5ffu6xk", "  a\n  b  "))["subject"], "a b")
        self.assertEqual(len(submission.recipient(envelope("5ffu6xk", "a " * 400))["subject"]), 255)
        self.assertIsNone(submission.recipient(envelope("5ffu6xk", "  "))["subject"])

    def test_an_envelope_of_another_namespace_names_nobody(self):
        data = etree.fromstring('<d:root xmlns:d="urn:x"><d:dbIDRecipient>5ffu6xk</d:dbIDRecipient></d:root>')
        self.assertIsNone(submission.recipient(data)["databox"])


class EmailConfirmation(unittest.TestCase):
    def test_captions(self):
        self.assertTrue(submission.is_email_confirmation("Odeslat potvrzení na e-mail"))
        self.assertTrue(submission.is_email_confirmation("Potvrzení na EMAIL"))
        self.assertFalse(submission.is_email_confirmation("Odeslat žádost"))
        self.assertFalse(submission.is_email_confirmation(""))


class PreparingOnTheServer(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.source = Path(home.name) / "zadost.zfo"
        shutil.copy(ROOT / "samples/cssz-onz/form.zfo", self.source)
        self.folder = Path(home.name) / "podani"
        self.folder.mkdir()
        for patcher in (mock.patch.dict(app.FORMS, {"zadost": self.source}), mock.patch.object(app, "SINGLE_FILE", True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.page = page_data(app.render_zfo_page("zadost"))
        self.session = app.SESSIONS[self.page["session"]]

    def prepare(self, keep_signed=False, with_pdf=True, folder=None):
        app.host_chose_submission_folder(str(folder or self.folder))
        return app.prepare_submission(self.session, str(folder or self.folder), keep_signed, with_pdf)

    def test_a_folder_the_host_did_not_choose_is_refused(self):
        app.host_chose_submission_folder(None)
        other = self.folder.parent / "jinam"
        other.mkdir()
        for chosen in (None, str(self.folder)):
            with self.subTest(chosen=chosen):
                app.host_chose_submission_folder(chosen)
                with mock.patch.object(app, "HOST_CHOICE_WAIT", 0.01), self.assertRaisesRegex(ValueError, "Složku pro podání"):
                    app.prepare_submission(self.session, str(other), False, True)
                self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(app.form_path("zadost"), self.source)

    def test_the_host_tells_the_server_its_choice_on_its_own_line(self):
        read, write = os.pipe()
        os.write(write, (json.dumps({"submissionFolder": str(self.folder)}) + "\n").encode())
        os.write(write, b"not json\n" + json.dumps({"submissionFolder": None}).encode()[:5])
        os.close(write)
        with mock.patch.object(app, "host_chose_submission_folder") as chose:
            app.read_host_messages(read)
        os.close(read)
        chose.assert_called_once_with(str(self.folder))

    def test_a_choice_arriving_a_moment_late_is_waited_for(self):
        app.host_chose_submission_folder(None)
        threading.Timer(0.05, app.host_chose_submission_folder, (str(self.folder),)).start()
        result = app.prepare_submission(self.session, str(self.folder), False, False)
        self.assertEqual(Path(result["saved"]), self.folder / "zadost.zfo")

    def post(self, server, path, body=b"{}"):
        port = server.server_address[1]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        connection.request("POST", f"{path}?s={self.page['session']}", body=body, headers={"Host": f"127.0.0.1:{port}"})
        return connection.getresponse().status

    def test_waiting_for_the_host_leaves_the_form_usable(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        app.host_chose_submission_folder(None)
        waiting = threading.Thread(target=self.post, args=(server, "/prepare-submission", json.dumps({"folder": str(self.folder)})))
        waiting.start()
        time.sleep(0.2)
        started = time.monotonic()
        self.assertEqual(self.post(server, "/submission"), 200)
        self.assertLess(time.monotonic() - started, 1)
        app.host_chose_submission_folder(str(self.folder))
        waiting.join()
        self.assertTrue((self.folder / "zadost.zfo").exists())

    def test_info_names_the_files_and_the_recipient(self):
        self.assertEqual(app.submission_info(self.session),
                         {"zfo": "zadost.zfo", "pdf": "zadost.pdf", "signedZfo": "zadost.zfo", "signedPdf": "zadost.pdf",
                          "signAgainZfo": "zadost-podepsany.zfo", "databox": "5ffu6xk",
                          "subject": "Oznámení o nástupu do zaměstnání"})

    def test_the_form_is_saved_into_the_folder_and_becomes_the_open_form(self):
        result = self.prepare()
        self.assertEqual(Path(result["saved"]), self.folder / "zadost.zfo")
        self.assertEqual(Path(result["pdf"]), self.folder / "zadost.pdf")
        self.assertFalse((self.folder / "zadost.pdf").exists())
        self.assertEqual(app.form_path("zadost"), self.folder / "zadost.zfo")
        self.assertEqual(zipfile.ZipFile(result["saved"]).read("form.fo"), app.filled_form(self.session))
        self.assertEqual(result["signatures"], app.zfo_signatures(app.filled_form(self.session)))

    def test_nothing_in_the_folder_is_overwritten(self):
        (self.folder / "zadost.zfo").write_bytes(b"x")
        (self.folder / "zadost.pdf").write_bytes(b"y")
        result = self.prepare()
        self.assertEqual(Path(result["saved"]).name, "zadost (2).zfo")
        self.assertEqual(Path(result["pdf"]).name, "zadost (2).pdf")
        self.assertEqual((self.folder / "zadost.zfo").read_bytes(), b"x")

    def test_the_pdf_takes_the_name_the_form_got(self):
        (self.folder / "zadost.zfo").write_bytes(b"x")
        result = self.prepare()
        self.assertEqual((Path(result["saved"]).name, Path(result["pdf"]).name), ("zadost (2).zfo", "zadost (2).pdf"))

    def test_a_pdf_alone_in_the_folder_moves_the_form_to_a_name_free_for_both(self):
        (self.folder / "zadost.pdf").write_bytes(b"y")
        result = self.prepare()
        self.assertEqual((Path(result["saved"]).name, Path(result["pdf"]).name), ("zadost (2).zfo", "zadost (2).pdf"))
        self.assertEqual((self.folder / "zadost.pdf").read_bytes(), b"y")

    def test_without_its_pdf_the_form_keeps_its_name_next_to_another_pdf(self):
        (self.folder / "zadost.pdf").write_bytes(b"y")
        self.assertEqual(Path(self.prepare(with_pdf=False)["saved"]).name, "zadost.zfo")

    def test_a_copied_signed_form_and_its_pdf_share_the_name(self):
        (self.folder / "zadost.pdf").write_bytes(b"y")
        result = self.prepare(keep_signed=True)
        self.assertEqual((Path(result["saved"]).name, Path(result["pdf"]).name), ("zadost (2).zfo", "zadost (2).pdf"))

    def test_a_form_signed_since_its_last_change_is_copied_byte_for_byte(self):
        result = self.prepare(keep_signed=True, with_pdf=False)
        self.assertEqual(Path(result["saved"]).read_bytes(), self.source.read_bytes())
        self.assertIsNone(result["pdf"])

    def sign(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test")])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(datetime(2020, 1, 1))
                .not_valid_after(datetime(2040, 1, 1)).sign(key, hashes.SHA256()))
        with mock.patch.object(app.certstore, "load_identity", return_value=(key, cert)):
            return Path(app.save_zfo(self.session, "test")["saved"])

    def test_info_names_the_signed_form_it_would_keep(self):
        signed = self.sign()
        info = app.submission_info(self.session)
        self.assertEqual((info["signedZfo"], info["signedPdf"]), (signed.name, f"{signed.stem}.pdf"))
        self.assertEqual(info["zfo"], "zadost.zfo")

    def test_preparing_right_after_signing_saves_the_signed_form(self):
        signed = self.sign()
        result = self.prepare(keep_signed=True, with_pdf=False)
        self.assertEqual(Path(result["saved"]).read_bytes(), signed.read_bytes())
        self.assertIn("Test", [signature.get("subject") for signature in result["signatures"]])

    def test_the_folder_of_the_form_saves_the_form_itself(self):
        result = self.prepare(folder=self.source.parent)
        self.assertEqual(Path(result["saved"]), self.source)
        self.assertEqual(Path(result["pdf"]), self.source.with_suffix(".pdf"))
        self.assertFalse(self.source.with_name("zadost (2).zfo").exists())

    def test_the_form_saved_in_its_place_replaces_its_own_pdf(self):
        self.source.with_suffix(".pdf").write_bytes(b"old")
        result = self.prepare(folder=self.source.parent)
        self.assertEqual(Path(result["pdf"]), self.source.with_suffix(".pdf"))

    def test_the_form_saved_in_its_place_is_named_inside_the_chosen_folder(self):
        link = self.folder / "odkaz"
        link.symlink_to(self.source.parent, target_is_directory=True)
        result = self.prepare(folder=link)
        self.assertEqual((Path(result["saved"]), Path(result["pdf"])), (link / "zadost.zfo", link / "zadost.pdf"))
        self.assertEqual(app.form_path("zadost"), self.source)

    def test_the_folder_of_a_signed_form_keeps_the_signed_file(self):
        signed = self.sign()
        before = sorted(self.source.parent.iterdir())
        result = self.prepare(keep_signed=True, with_pdf=False, folder=self.source.parent)
        self.assertEqual(Path(result["saved"]), signed)
        self.assertEqual(sorted(self.source.parent.iterdir()), before)

    def test_a_plain_fo_form_keeps_its_kind(self):
        plain = self.source.with_name("prostý.fo")
        plain.write_bytes(zipfile.ZipFile(self.source).read("form.fo"))
        with mock.patch.dict(app.FORMS, {"prosty": plain}):
            session = app.SESSIONS[page_data(app.render_zfo_page("prosty"))["session"]]
            self.assertEqual(app.submission_info(session)["zfo"], "prostý.fo")
            app.host_chose_submission_folder(str(self.folder))
            saved = Path(app.prepare_submission(session, str(self.folder), False, False)["saved"])
        self.assertEqual(saved.name, "prostý.fo")
        self.assertFalse(zipfile.is_zipfile(saved))

    def test_a_folder_that_does_not_exist_is_refused(self):
        for folder in (self.folder / "nic", Path("relativni")):
            with self.assertRaises(ValueError):
                self.prepare(folder=folder)
        self.assertEqual(app.form_path("zadost"), self.source)

    def test_page_data_lists_the_submission_profiles(self):
        self.assertEqual(self.page["submissionProfiles"], ["govtalk_send", "CreateMessage"])


PROFILES_OF_THE_FORM = ('<fm:submit Id="CreateMessage" method="soap" action="https://ws1.mojedatovaschranka.cz/DS/dz"/>'
                        '<fm:submit Id="Odhlaseni" method="soap" action="$(Eval(//@isds_send_get))"/>')
EXPORT = stylesheet("XmlExport", "<d:Data><xsl:value-of select='/d:root/d:a'/></d:Data>")
PDF_OF_THE_FORM = ("var doc = GetDocument(); var o = new DataParam(); o.requiredFormat = VarFFo; o.flags = GFD_ORIGINAL;"
                   "var aux = doc.OpenAux(doc.GetFormData(o)); var d = new DataParam(); d.xslName = 'XmlExport';"
                   "aux.LoadFormData(doc.GetFormData(d)); var p = new DataParam(); p.requiredFormat = VarFPdf; var pdf = aux.GetFormData(p);"
                   "doc.GetElement().SetDataTo('a', VariantToBase64(pdf));")


class EngineOffersTheSubmission(unittest.TestCase):
    def clicked(self, command):
        doc = engine.open_document(form_with_stylesheets("", (PROFILES_OF_THE_FORM,)))
        return engine.handle(doc, "perform_click", {"command": command})

    def test_a_submission_profile_asks_the_page_to_prepare_it(self):
        answers = self.clicked("SendAppEvent(submit,CreateMessage)")
        self.assertIn('"prepareSubmission": true', answers[0]["data"])
        self.assertFalse([answer for answer in answers if answer.get("info_area") == "message_area"])

    def test_another_profile_says_what_it_did_as_before(self):
        answers = self.clicked("SendAppEvent(submit,Odhlaseni)")
        self.assertNotIn("prepareSubmission", answers[0]["data"])
        self.assertTrue([answer for answer in answers if answer.get("info_area") == "message_area"])

    def button(self, script, caption="Odeslat"):
        form = form_with_stylesheets(script, (EXPORT,), "Jana").replace(b"<![CDATA[Tlacitko]]>", f"<![CDATA[{caption}]]>".encode())
        return form_scripts.run_button_script(engine.open_document(form), 0, "", [])

    def test_a_button_attaching_the_pdf_of_the_form_prepares_the_submission_with_it(self):
        result = self.button(PDF_OF_THE_FORM)
        self.assertEqual(result["refused"], "VariantToBase64")
        self.assertEqual(result["prepareSubmission"], {"pdf": True})

    def test_a_confirmation_by_email_is_no_submission(self):
        result = self.button(PDF_OF_THE_FORM, "Odeslat potvrzení na e-mail")
        self.assertEqual(result["refused"], "VariantToBase64")
        self.assertNotIn("prepareSubmission", result)

    def test_other_stops_stay_as_they_were(self):
        self.assertNotIn("prepareSubmission", self.button("GetDocument().SendData(new Variant(VarStr, 'x'), new SendParam());"))
