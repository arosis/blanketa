import base64
import hashlib
import unittest

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from lxml import etree
from support import ROOT

import app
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
        signed_object = self.layer.find(f"{{{DS}}}SignedInfo/{{{DS}}}Reference").get("URI")
        self.assertEqual(data_format.get("ObjectReference"), signed_object)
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


if __name__ == "__main__":
    unittest.main()
