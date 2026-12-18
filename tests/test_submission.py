"""Preparing a form for submission: which buttons send it, whom the form names, and what gets saved."""
import unittest

from lxml import etree
from support import ROOT  # noqa: F401 - puts the project on the path

from zfoengine import submission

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
