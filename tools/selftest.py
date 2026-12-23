"""Signs a PDF and a ZFO form with an identity from certstore and checks the result, without a window.
Used by CI on every platform:

    python -I tools/selftest.py SOURCE [PASSWORD]

SOURCE is an identity source (system, test, file); the first identity of that source is used. Exits non-zero
when signing or verification fails.
"""
import hashlib
import io
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["ZFO_OFFLINE"] = "1"  # tests never download trusted lists

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from lxml import etree  # noqa: E402
from pypdf import PdfWriter  # noqa: E402

import asic_verify  # noqa: E402
import certstore  # noqa: E402
import pdf_sign  # noqa: E402
import time_stamps  # noqa: E402
import xades_verify  # noqa: E402
import zfo_sign  # noqa: E402
import zfo_verify  # noqa: E402

TOKEN_DIRECTORY = ROOT / "pki" / "softhsm"
TOKEN_PIN = "1234"


def token_identity_id(certificate_file):
    der = x509.load_pem_x509_certificate((ROOT / "pki" / certificate_file).read_bytes()).public_bytes(serialization.Encoding.DER)
    return f"pkcs11:{hashlib.sha1(der).hexdigest()}"


def token_round_trip():
    module_file = TOKEN_DIRECTORY / "module"
    if not module_file.exists():
        print("token: skipped, no test token (tools/make-test-token.sh)")
        return
    os.environ["SOFTHSM2_CONF"] = str(TOKEN_DIRECTORY / "softhsm2.conf")
    os.environ["ZFO_TEST_PKCS11_MODULE"] = module_file.read_text().strip()
    listed = {identity["id"]: identity for identity in certstore.token_identities()}
    print("token identities:", [(i["id"], i["key_type"]) for i in listed.values()])
    form = (ROOT / "samples-pdf/zadost.pdf").read_bytes()
    for certificate_file, key_type in (("user.crt", "rsa"), ("user-ec.crt", "ec")):
        identity_id = token_identity_id(certificate_file)
        assert listed[identity_id]["key_type"] == key_type, f"token key {certificate_file} is not offered as {key_type}"
        key, cert = certstore.load_identity(identity_id, TOKEN_PIN)
        sigs = pdf_sign.describe_signatures(pdf_sign.sign_pdf(form, key, cert))
        print(f"token pdf ({key_type}):", [(s["subject"], s["intact"], s["covers_whole"]) for s in sigs])
        assert sigs and sigs[-1]["intact"] and sigs[-1]["covers_whole"], f"PDF signed with the {key_type} token key does not verify"
        if key_type == "ec":
            continue
        fo = zipfile.ZipFile(ROOT / "samples/cuzk/form.zfo").read("form.fo")
        root = etree.parse(io.BytesIO(zfo_sign.sign_form(fo, key, cert, "sha256")), etree.XMLParser(huge_tree=True)).getroot()
        layers = zfo_verify.describe_signature_layers(root)
        print("token zfo (rsa):", [(l["subject"], l["intact"]) for l in layers])
        assert layers[0]["intact"], "ZFO signed with the RSA token key does not verify"


def main(source, password=None):
    found = [i for i in certstore.signing_identities() if i["source"] == source]
    print("identities:", [(i["id"], i["subject"]) for i in certstore.signing_identities()])
    if not found:
        sys.exit(f"no identity from source {source!r}")
    key, cert = certstore.load_identity(found[0]["id"], password)

    pdf = pdf_sign.sign_pdf(pdf_sign.fill_form_fields((ROOT / "samples-pdf/zadost.pdf").read_bytes(), {"jmeno": "Jana Nováková"}), key, cert)
    sigs = pdf_sign.describe_signatures(pdf)
    print("pdf:", [(s["subject"], s["intact"], s["covers_whole"]) for s in sigs])
    assert sigs and sigs[-1]["intact"] and sigs[-1]["covers_whole"], "PDF signature does not verify"

    # Government forms are often encrypted with an owner password only; they must fill and sign the same way.
    writer = PdfWriter(clone_from=io.BytesIO((ROOT / "samples-pdf/zadost.pdf").read_bytes()))
    writer.encrypt(user_password="", owner_password="selftest", algorithm="AES-128")
    encrypted = io.BytesIO()
    writer.write(encrypted)
    pdf = pdf_sign.sign_pdf(pdf_sign.fill_form_fields(encrypted.getvalue(), {"jmeno": "Jana Nováková"}), key, cert)
    sigs = pdf_sign.describe_signatures(pdf)
    print("encrypted pdf:", [(s["subject"], s["intact"], s["covers_whole"]) for s in sigs],
          pdf_sign.form_fields(pdf).get("jmeno"))
    assert sigs and sigs[-1]["intact"] and pdf_sign.form_fields(pdf).get("jmeno") == "Jana Nováková", \
        "encrypted PDF does not fill or verify"

    sys.path.insert(0, str(ROOT / "tests"))
    import time_stamp_service
    service, address = time_stamp_service.running_service()
    pdf = pdf_sign.sign_pdf((ROOT / "samples-pdf/zadost.pdf").read_bytes(), key, cert,
                            time_stamper=time_stamps.ServiceTimeStamper(address))
    sigs = pdf_sign.describe_signatures(pdf)
    print("pdf with a time stamp:", [(s["intact"], [(stamp["intact"], stamp["issuer"]) for stamp in s["stamps"]]) for s in sigs])
    assert sigs[-1]["intact"] and [(stamp["intact"], stamp["issuer"]) for stamp in sigs[-1]["stamps"]] \
        == [(True, time_stamp_service.SERVICE_NAME)], "PDF signature with a time stamp does not verify"

    fo = zipfile.ZipFile(ROOT / "samples/cuzk/form.zfo").read("form.fo")
    signed = zfo_sign.sign_form(fo, key, cert, "sha256")
    root = etree.parse(io.BytesIO(signed), etree.XMLParser(huge_tree=True)).getroot()
    layers = zfo_verify.describe_signature_layers(root)
    print("zfo:", [(l["subject"], l["intact"]) for l in layers])
    assert layers[0]["intact"] and layers[0]["subject"] == found[0]["subject"], "ZFO signature does not verify"

    signed = zfo_sign.sign_form(fo, key, cert, "sha256", xades=True, time_stamper=time_stamps.ServiceTimeStamper(address))
    service.shutdown()
    layer = xades_verify.zfo_layer(etree.fromstring(signed, etree.XMLParser(huge_tree=True)))
    print("zfo xades with a time stamp:", (layer["subject"], layer["intact"], [stamp["intact"] for stamp in layer["stamps"]]))
    assert layer["intact"] and layer["subject"] == found[0]["subject"] and [stamp["intact"] for stamp in layer["stamps"]] == [True], \
        "ZFO signed as XAdES with a time stamp does not verify"

    import asic_samples
    files = {"smlouva.pdf": b"%PDF-1.7 selftest"}
    signatures = asic_samples.signatures_xml(asic_samples.xades_signature(files, key=key, cert=cert))
    description, _ = asic_verify.describe(asic_samples.asic_e(files, {"signatures.xml": signatures}))
    print("asic:", [(s["subject"], s["intact"]) for s in description["signatures"]], [f["state"] for f in description["files"]])
    assert description["signatures"][0]["intact"] and description["files"][0]["state"] == "signed", "ASiC signature does not verify"
    description, _ = asic_verify.describe(asic_samples.asic_e({"smlouva.pdf": b"%PDF-1.7 Selftest"}, {"signatures.xml": signatures}))
    assert description["files"][0]["state"] == "changed" and not description["signatures"][0]["intact"], \
        "a changed ASiC file is not detected"

    print("trust:", certstore.trust_verdicts([der for der in [l["der"] for l in layers[:1]]]))
    token_round_trip()
    print("selftest ok")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
