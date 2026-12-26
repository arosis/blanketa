import base64
import contextlib
import hashlib
import http.client
import io
import json
import shutil
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from asn1crypto import tsp
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from lxml import etree
from support import ROOT, page_data
from time_stamp_service import STAMPED_AT, running_service

import app
import time_stamps
import xades_verify
import zfo_sign
import zfo_verify
from zfo_sign import DS, FM, XADES

KEY = serialization.load_pem_private_key((ROOT / "pki/user.key").read_bytes(), None)
CERT = x509.load_pem_x509_certificate((ROOT / "pki/user.crt").read_bytes())
FORM = zfo_verify.read_form_fo(ROOT / "samples/cssz-onz/form.zfo")
NAMESPACES = {"dsig": DS, "xades": XADES, "fm": FM}
SIGNED_PROPERTIES_TYPE = "http://uri.etsi.org/01903#SignedProperties"


def signed(fo=FORM, **options):
    return etree.fromstring(zfo_sign.sign_form(fo, KEY, CERT, **options))


class XadesLayer(unittest.TestCase):
    def setUp(self):
        self.layer = signed(xades=True)

    def only(self, path):
        [found] = self.layer.xpath(path, namespaces=NAMESPACES)
        return found

    def test_xades_layer_references_its_signed_properties(self):
        references = self.layer.findall(f"{{{DS}}}SignedInfo/{{{DS}}}Reference")
        self.assertEqual(len(references), 2)
        self.assertEqual(references[1].get("Type"), SIGNED_PROPERTIES_TYPE)
        properties = self.only("dsig:Object[@Id]/xades:QualifyingProperties[@Target=$target]/xades:SignedProperties".replace(
            "$target", f"'#{self.layer.get('Id')}'"))
        self.assertEqual(references[1].get("URI"), "#" + properties.get("Id"))

    def test_xades_signed_properties_carry_time_and_certificate(self):
        self.assertEqual(self.only("//xades:SigningTime").text, self.only("dsig:Object/dsig:SignatureProperties//fm:systeminfo/@datetime"))
        der = CERT.public_bytes(serialization.Encoding.DER)
        self.assertEqual(self.only("//xades:SigningCertificateV2/xades:Cert/xades:CertDigest/dsig:DigestValue").text,
                         base64.b64encode(hashlib.sha256(der).digest()).decode())
        data_format = self.only("//xades:DataObjectFormat")
        data_reference = self.layer.find(f"{{{DS}}}SignedInfo/{{{DS}}}Reference")
        self.assertTrue(data_reference.get("Id"))
        self.assertEqual(data_format.get("ObjectReference"), "#" + data_reference.get("Id"))
        self.assertEqual(data_format.findtext(f"{{{XADES}}}MimeType"), "text/xml")

    def test_xades_leaves_the_inner_layers_as_they_were(self):
        inner = self.layer.find(f"{{{DS}}}Object/{{{DS}}}Signature")
        self.assertEqual(etree.tostring(inner, method="c14n"), etree.tostring(etree.fromstring(FORM), method="c14n"))

    def test_xades_object_is_not_taken_for_data(self):
        app.remove_data_objects(self.layer)
        self.assertEqual(len(self.layer.xpath("dsig:Object/xades:QualifyingProperties", namespaces=NAMESPACES)), 1)


class PlainLayer(unittest.TestCase):
    def test_plain_signature_is_unchanged_by_default(self):
        layer = signed()
        self.assertNotIn(XADES.encode(), etree.tostring(layer))
        self.assertEqual(len(layer.findall(f"{{{DS}}}SignedInfo/{{{DS}}}Reference")), 1)

    def test_time_stamper_without_xades_is_refused(self):
        with self.assertRaises(ValueError):
            signed(time_stamper=object())


class StampService:
    def setUp(self):
        self.server, self.url = running_service()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def stamped(self):
        return signed(xades=True, time_stamper=time_stamps.ServiceTimeStamper(self.url))


class StampedLayer(StampService, unittest.TestCase):
    def test_stamp_covers_the_signature_value(self):
        [stamp] = xades_verify.verify(self.stamped(), lambda uri: None)["stamps"]
        self.assertEqual((stamp["intact"], stamp["at"], stamp["issuer"]), (True, STAMPED_AT.isoformat(), "Blanketa TEST TSA"))

    def test_service_gets_only_a_digest(self):
        self.stamped()
        [(_headers, body)] = self.server.asked
        imprint = tsp.TimeStampReq.load(body)["message_imprint"]["hashed_message"].native
        self.assertEqual(len(imprint), 32)
        self.assertNotIn(b"form", body)

    def test_a_stamp_too_large_for_a_pdf_still_fits(self):
        with mock.patch.object(time_stamps, "ROOM_FOR_TOKEN", 100):
            layer = self.stamped()
        self.assertTrue(xades_verify.verify(layer, lambda uri: None)["stamps"][0]["intact"])

    def test_unavailable_service_raises_before_anything_is_returned(self):
        self.server.answer = lambda _body: (503, b"")
        with self.assertRaises(time_stamps.TimeStampUnavailable):
            self.stamped()


def judged(layer):
    return app.zfo_signatures(etree.tostring(layer))


def outer(signatures, count=1):
    return signatures[:count]


class XadesVerification(unittest.TestCase):
    def test_own_xades_signature_is_intact(self):
        user, *inner = judged(signed(xades=True))
        self.assertEqual((user["intact"], user.get("format")), (True, "XAdES"))
        self.assertTrue(all(signature["intact"] and "format" not in signature for signature in inner))

    def test_altered_signing_time_breaks_the_signature(self):
        layer = signed(xades=True)
        layer.find(f".//{{{XADES}}}SigningTime").text = "2020-01-01T00:00:00Z"
        [user] = outer(judged(layer))
        self.assertFalse(user["intact"])

    def test_foreign_properties_object_does_not_make_a_plain_layer_xades(self):
        layer = signed()
        stray = signed(xades=True).xpath("dsig:Object[xades:QualifyingProperties]", namespaces=NAMESPACES)[0]
        layer.append(stray)
        [user] = outer(judged(layer))
        self.assertNotIn("format", user)
        self.assertTrue(user["intact"])

    def test_xades_one_one_one_is_shown_as_broken(self):
        with mock.patch.object(zfo_sign, "XADES", "http://uri.etsi.org/01903/v1.1.1#"), \
                mock.patch.object(zfo_sign, "SIGNED_PROPERTIES_TYPE", "http://uri.etsi.org/01903/v1.1.1#SignedProperties"):
            layer = signed(xades=True)
        [user] = outer(judged(layer))
        self.assertEqual((user["intact"], user.get("format")), (False, "XAdES"))
        self.assertTrue(user["broken_reason"])

    def test_signer_comes_from_the_signing_certificate_not_the_first_one_listed(self):
        layer = signed(xades=True)
        x509data = layer.find(f"{{{DS}}}KeyInfo/{{{DS}}}X509Data")
        other = x509.load_pem_x509_certificate((ROOT / "pki/ca.crt").read_bytes())
        listed_first = etree.Element(f"{{{DS}}}X509Certificate")
        listed_first.text = base64.b64encode(other.public_bytes(serialization.Encoding.DER)).decode()
        x509data.insert(0, listed_first)
        [user] = outer(judged(layer))
        self.assertEqual(user["certificate"], hashlib.sha256(CERT.public_bytes(serialization.Encoding.DER)).hexdigest())
        self.assertEqual(user["subject"], CERT.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)[0].value)

    def test_a_publisher_certificate_listed_first_does_not_make_the_signer_the_publisher(self):
        [published] = [element for element in zfo_verify.signature_layers(etree.fromstring(FORM))
                       if zfo_verify.describe_signature_layers(element)[0]["role"] == "publication"]
        layer = signed(xades=True)
        listed_first = etree.Element(f"{{{DS}}}X509Certificate")
        listed_first.text = published.findtext(f"{{{DS}}}KeyInfo//{{{DS}}}X509Certificate")
        layer.find(f"{{{DS}}}KeyInfo/{{{DS}}}X509Data").insert(0, listed_first)
        [user] = outer(judged(layer))
        self.assertEqual((user["intact"], user["publisher"], user["role"]), (True, False, None))

    def test_the_command_line_accepts_a_xades_layer_and_refuses_a_changed_one(self):
        layer = signed(xades=True)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertTrue(zfo_verify.print_verification(layer))
        self.assertNotIn("MISMATCH", printed.getvalue())
        layer.find(f".//{{{XADES}}}SigningTime").text = "2020-01-01T00:00:00Z"
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertFalse(zfo_verify.print_verification(layer))
        self.assertIn(xades_verify.CONTENT_CHANGED, printed.getvalue())

    def test_layer_signing_only_its_properties_is_not_intact(self):
        add_reference = zfo_sign.add_reference

        def without_data(signed_info, uri, canonicalization, digest_method, **attributes):
            if "Type" in attributes:
                return add_reference(signed_info, uri, canonicalization, digest_method, **attributes)
            return etree.Element(f"{{{DS}}}DigestValue")
        with mock.patch.object(zfo_sign, "add_reference", without_data):
            layer = signed(xades=True)
        [user] = outer(judged(layer))
        self.assertFalse(user["intact"])
        self.assertTrue(user["broken_reason"])

    def test_signing_a_xades_form_again_keeps_both_layers_intact(self):
        twice = signed(zfo_sign.sign_form(FORM, KEY, CERT, xades=True), xades=True)
        users = outer(judged(twice), 2)
        self.assertEqual([(user["intact"], user.get("format")) for user in users], [(True, "XAdES"), (True, "XAdES")])

    def test_every_sample_is_judged_as_before(self):
        for path in sorted((ROOT / "samples").glob("*/*.zfo")):
            with self.subTest(path.parent.name + "/" + path.name):
                fo = zfo_verify.read_form_fo(path)
                try:
                    before = zfo_verify.describe_signature_layers(app.parse_fo(fo))
                except ValueError:
                    self.assertRaises(ValueError, app.zfo_signatures, fo)
                    continue
                after = app.zfo_signatures(fo)
                self.assertEqual([signature["intact"] for signature in after], [layer["intact"] for layer in before])
                self.assertFalse(any("format" in signature for signature in after))


class StampedVerification(StampService, unittest.TestCase):
    def test_stamped_signature_reports_the_stamp(self):
        [user] = outer(judged(self.stamped()))
        self.assertTrue(user["intact"])
        self.assertIsNone(user["proof"])
        self.assertTrue(user["stamp_problem"])


class SavingOnTheServer(StampService, unittest.TestCase):
    def setUp(self):
        super().setUp()
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.source = Path(home.name) / "zadost.zfo"
        shutil.copy(ROOT / "samples/cssz-onz/form.zfo", self.source)
        for patcher in (mock.patch.dict(app.FORMS, {"zadost": self.source}), mock.patch.object(app, "SINGLE_FILE", True),
                        mock.patch.object(app.certstore, "load_identity", return_value=(KEY, CERT))):
            patcher.start()
            self.addCleanup(patcher.stop)
        time_stamps.store_service(time_stamps.OWN_SERVICE, self.url, "")
        self.page = page_data(app.render_zfo_page("zadost"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_address[1]

    def save(self, **request):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        connection.request("POST", f"/save?s={self.page['session']}&cert=test", body=json.dumps(request),
                           headers={"Host": f"127.0.0.1:{self.port}"})
        response = connection.getresponse()
        return response.status, response.read()

    def signed_file(self):
        return self.source.with_name("zadost-podepsany.zfo")

    def test_xades_saved_file_verifies_as_xades(self):
        status, body = self.save(xades=True, time_stamp={"password": None})
        self.assertEqual(status, 200)
        user = json.loads(body)["signatures"][0]
        self.assertEqual((user["intact"], user["format"]), (True, "XAdES"))
        self.assertTrue(user["stamp_problem"])
        self.assertTrue(self.signed_file().exists())

    def test_unavailable_service_writes_nothing(self):
        self.server.answer = lambda _body: (503, b"")
        status, body = self.save(xades=True, time_stamp={"password": None})
        self.assertEqual(status, app.TIME_STAMP_UNAVAILABLE)
        self.assertIn("503", body.decode())
        self.assertFalse(self.signed_file().exists())

    def test_stamp_without_xades_is_refused(self):
        status, body = self.save(time_stamp={"password": None})
        self.assertEqual(status, 400)
        self.assertIn("XAdES", body.decode())
        self.assertFalse(self.signed_file().exists())

    def test_plain_signature_stays_the_default(self):
        status, body = self.save()
        self.assertEqual(status, 200)
        self.assertNotIn("format", json.loads(body)["signatures"][0])

    def test_shell_page_knows_the_time_stamp_setting(self):
        self.assertEqual(self.page["time_stamp"]["service"], time_stamps.OWN_SERVICE)


if __name__ == "__main__":
    unittest.main()
