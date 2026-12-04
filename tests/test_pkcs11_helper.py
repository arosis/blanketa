import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from support import ROOT, TEST_TOKEN_ENV, needs_test_token

import pkcs11_helper

HELPER = ROOT / "pkcs11_helper.py"
TEST_PIN = "1234"


def run_helper(*args, stdin=b"", env=None):
    return subprocess.run(
        [sys.executable, "-I", str(HELPER), *args], input=stdin, capture_output=True,
        env={**os.environ, **(env if env is not None else TEST_TOKEN_ENV)},
    )


def list_tokens():
    result = run_helper("list")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def entry_of_type(key_type):
    return next(entry for entry in list_tokens() if entry["key_type"] == key_type)


def sign(entry, mechanism, data, pin=TEST_PIN):
    return run_helper(
        "sign", entry["module"], entry["serial"], entry["cka_id"], mechanism,
        stdin=pin.encode() + b"\n" + data,
    )


def certificate_of(entry):
    return x509.load_der_x509_certificate(base64.b64decode(entry["certificate"]))


@needs_test_token
class TestTokenSigning(unittest.TestCase):
    def test_list_shows_both_test_certificates(self):
        entries = list_tokens()
        self.assertEqual({entry["key_type"] for entry in entries}, {"rsa", "ec"})
        self.assertEqual(len(entries), 2)
        for entry in entries:
            self.assertEqual(entry["token"], "Blanketa TEST")
            self.assertFalse(entry["hardware"])

    def test_rsa_signature_verifies_with_the_certificate(self):
        entry = entry_of_type("rsa")
        result = sign(entry, "rsa-sha256", b"data")
        self.assertEqual(result.returncode, 0, result.stderr)
        certificate_of(entry).public_key().verify(base64.b64decode(result.stdout), b"data", PKCS1v15(), hashes.SHA256())

    def test_rsa_sha1_signature_verifies_with_the_certificate(self):
        entry = entry_of_type("rsa")
        result = sign(entry, "rsa-sha1", b"data")
        self.assertEqual(result.returncode, 0, result.stderr)
        certificate_of(entry).public_key().verify(base64.b64decode(result.stdout), b"data", PKCS1v15(), hashes.SHA1())

    def test_ecdsa_signature_is_raw_r_and_s_of_the_curve_size(self):
        entry = entry_of_type("ec")
        result = sign(entry, "ecdsa-sha256", b"data")
        self.assertEqual(result.returncode, 0, result.stderr)
        signature = base64.b64decode(result.stdout)
        self.assertEqual(len(signature), 64)
        r, s = int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
        certificate_of(entry).public_key().verify(encode_dss_signature(r, s), b"data", ec.ECDSA(hashes.SHA256()))

    def test_wrong_pin_fails_with_czech_message_and_no_pin(self):
        result = sign(entry_of_type("rsa"), "rsa-sha256", b"data", pin="0000")
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.decode().startswith("Nesprávný PIN."))
        self.assertNotIn(b"0000", result.stderr + result.stdout)

    def test_unknown_key_fails_with_czech_message(self):
        entry = {**entry_of_type("rsa"), "cka_id": "ff"}
        result = sign(entry, "rsa-sha256", b"data")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr.decode().strip(), "Klíč k certifikátu na kartě nebyl nalezen.")

    def test_unknown_token_fails_with_czech_message(self):
        entry = {**entry_of_type("rsa"), "serial": "does-not-exist"}
        result = sign(entry, "rsa-sha256", b"data")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr.decode().strip(), "Karta nebo token nejsou připojené.")


class TestHelperWithoutToken(unittest.TestCase):
    def test_pin_framing_keeps_utf8_and_binary_data(self):
        self.assertEqual(pkcs11_helper.split_pin_and_data("píň\n".encode() + b"\n\x00\xff"), ("píň", b"\n\x00\xff"))

    def test_wrong_pin_on_the_final_try_warns_about_blocking(self):
        from pkcs11 import TokenFlag

        class Token:
            def __init__(self, flags):
                self.flags = flags
                self.slot = self

            def get_token(self):
                return self

        self.assertEqual(pkcs11_helper.final_try_or_wrong_pin_message(Token(TokenFlag.USER_PIN_FINAL_TRY)),
                         "Nesprávný PIN. Další chybný pokus kartu zablokuje.")
        self.assertEqual(pkcs11_helper.final_try_or_wrong_pin_message(Token(TokenFlag.USER_PIN_COUNT_LOW)), "Nesprávný PIN.")

    def test_unloadable_module_is_skipped(self):
        with tempfile.NamedTemporaryFile(suffix=".so") as not_a_library:
            not_a_library.write(b"not a library")
            not_a_library.flush()
            result = run_helper("list", env={"ZFO_TEST_PKCS11_MODULE": not_a_library.name})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [])

    def test_missing_test_module_leaves_no_module_to_load(self):
        with mock.patch.dict(os.environ, {"ZFO_TEST_PKCS11_MODULE": "/nonexistent"}):
            self.assertEqual(pkcs11_helper.module_paths(), [])


if __name__ == "__main__":
    unittest.main()
