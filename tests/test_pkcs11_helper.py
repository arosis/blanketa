import base64
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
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


def certificate(is_ca, **key_usage):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "t")])
    usage = dict.fromkeys(
        ["digital_signature", "content_commitment", "key_encipherment", "data_encipherment", "key_agreement",
         "key_cert_sign", "crl_sign", "encipher_only", "decipher_only"], False) | key_usage
    now = datetime.datetime.now(datetime.timezone.utc)
    return (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), True)
            .add_extension(x509.KeyUsage(**usage), True).sign(key, hashes.SHA256()))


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


class TestUnexpectedInput(unittest.TestCase):
    def test_non_hex_key_id_fails_with_czech_message(self):
        result = run_helper("sign", "/nonexistent", "serial", "zz", "rsa-sha256", stdin=b"1234\ndata")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr.decode().strip(), "Neplatné argumenty pomocníka pro karty.")

    def test_pin_that_is_not_utf8_never_reaches_the_output(self):
        result = run_helper("sign", "/nonexistent", "serial", "01", "rsa-sha256", stdin=b"\xc3\x28\xfe\nrest")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr.decode().strip(), "Neplatné argumenty pomocníka pro karty.")
        for secret in (b"\xc3\x28", b"\xfe", b"c3"):
            self.assertNotIn(secret, result.stdout + result.stderr)

    def test_unloadable_module_in_sign_reports_the_token_as_gone(self):
        with tempfile.NamedTemporaryFile(suffix=".so") as not_a_library:
            not_a_library.write(b"not a library")
            not_a_library.flush()
            result = run_helper("sign", not_a_library.name, "serial", "01", "rsa-sha256", stdin=b"1234\ndata")
        self.assertEqual(result.returncode, 2)
        lines = result.stderr.decode().splitlines()
        self.assertEqual(lines[-1], "Karta nebo token nejsou připojené.")
        self.assertEqual(len(lines), 2)
        self.assertIn(not_a_library.name, lines[0])
        self.assertNotIn("1234", result.stderr.decode())


class TestHelperWithoutToken(unittest.TestCase):
    def test_pin_framing_keeps_utf8_and_binary_data(self):
        self.assertEqual(pkcs11_helper.split_pin_and_data("píň\n".encode() + b"\n\x00\xff"), ("píň", b"\n\x00\xff"))

    def test_listing_does_not_need_standard_input(self):
        real_fdopen = os.fdopen

        def fdopen_without_stdin(descriptor, *args, **kwargs):
            if descriptor == 0:
                raise OSError("bad file descriptor")
            return real_fdopen(descriptor, *args, **kwargs)

        with (mock.patch.object(sys, "stdin", None), mock.patch.object(os, "fdopen", fdopen_without_stdin),
              mock.patch.object(pkcs11_helper, "run_list", return_value=0)):
            self.assertEqual(0, pkcs11_helper.main(["list"]))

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

    def locked_token_failure(self, flags, open_raises=None):
        import pkcs11

        class Token:
            def open(self, user_pin):
                raise pkcs11.PinLocked()

        token = Token()
        token.flags = flags
        token.open_attempts = []
        if open_raises is None:
            def open(user_pin):
                token.open_attempts.append(user_pin)
                raise AssertionError("login attempted")
            token.open = open
        with mock.patch.object(pkcs11_helper, "find_token", return_value=token):
            with self.assertRaises(pkcs11_helper.KnownFailure) as raised:
                pkcs11_helper.sign_with_token("module", "serial", b"\x01", "rsa-sha256", "1234", b"data", io.BytesIO())
        return str(raised.exception), token.open_attempts

    def test_token_with_a_locked_pin_is_refused_before_any_login(self):
        from pkcs11 import TokenFlag

        message, attempts = self.locked_token_failure(TokenFlag.LOGIN_REQUIRED | TokenFlag.USER_PIN_LOCKED)
        self.assertEqual(message, "PIN je zablokovaný. Odblokujte ho nástrojem od vydavatele karty.")
        self.assertEqual(attempts, [])

    def test_pin_that_gets_locked_during_login_reports_the_same_message(self):
        from pkcs11 import TokenFlag

        message, _attempts = self.locked_token_failure(TokenFlag.LOGIN_REQUIRED, open_raises=True)
        self.assertEqual(message, "PIN je zablokovaný. Odblokujte ho nástrojem od vydavatele karty.")

    def test_locked_pin_ends_the_helper_with_exit_code_2_and_the_message_last(self):
        from pkcs11 import TokenFlag

        class Token:
            flags = TokenFlag.USER_PIN_LOCKED

        stderr = io.BytesIO()
        stdout = io.BytesIO()
        with (mock.patch.object(pkcs11_helper, "find_token", return_value=Token()),
              mock.patch.object(pkcs11_helper, "binary_stream", side_effect=[stdout, stderr, io.BytesIO(b"1234\ndata")])):
            self.assertEqual(2, pkcs11_helper.main(["sign", "module", "serial", "01", "rsa-sha256"]))
        self.assertEqual(stderr.getvalue().decode().strip(), "PIN je zablokovaný. Odblokujte ho nástrojem od vydavatele karty.")
        self.assertEqual(stdout.getvalue(), b"")

    def test_ca_and_non_signing_certificates_are_not_listed(self):
        self.assertTrue(pkcs11_helper.is_listable(certificate(False, content_commitment=True), True, False))
        self.assertTrue(pkcs11_helper.is_listable(certificate(False, digital_signature=True), False, True))
        self.assertFalse(pkcs11_helper.is_listable(certificate(True, digital_signature=True, key_cert_sign=True), True, True))
        self.assertFalse(pkcs11_helper.is_listable(certificate(False, key_encipherment=True), True, True))
        self.assertFalse(pkcs11_helper.is_listable(certificate(False, digital_signature=True), False, False))

    def test_one_broken_certificate_does_not_hide_the_others(self):
        from pkcs11 import Attribute, SlotFlag, TokenFlag

        class Session:
            def __init__(self, certificate_objects):
                self.certificate_objects = certificate_objects

            def __enter__(self):
                return self

            def __exit__(self, *exception):
                return False

            def get_objects(self, attributes):
                return self.certificate_objects if attributes.get(Attribute.CLASS).name == "CERTIFICATE" else []

        class Token:
            label = "Fake"
            serial = b"1"
            flags = TokenFlag.LOGIN_REQUIRED

            class slot:
                flags = SlotFlag(0)

            def open(self):
                return Session(objects)

        good_der = certificate(False, digital_signature=True).public_bytes(serialization.Encoding.DER)
        objects = [
            {Attribute.ID: b"\x01", Attribute.VALUE: b"not a certificate"},
            {Attribute.VALUE: good_der},
            {Attribute.ID: b"\x02", Attribute.VALUE: good_der},
        ]
        stderr = io.BytesIO()
        entries = pkcs11_helper.listed_certificates("module", Token(), stderr)
        self.assertEqual([entry["cka_id"] for entry in entries], ["02"])
        self.assertEqual(len(stderr.getvalue().splitlines()), 2)

    def test_empty_pin_uses_the_protected_authentication_path_only_where_the_token_has_one(self):
        import pkcs11
        from pkcs11 import TokenFlag

        class Token:
            def __init__(self, flags):
                self.flags = flags

        with_pin_pad = Token(TokenFlag.PROTECTED_AUTHENTICATION_PATH)
        self.assertIs(pkcs11_helper.login_credential(with_pin_pad, ""), pkcs11.PROTECTED_AUTH)
        self.assertEqual(pkcs11_helper.login_credential(with_pin_pad, "1234"), "1234")
        self.assertEqual(pkcs11_helper.login_credential(Token(TokenFlag.LOGIN_REQUIRED), ""), "")

    def test_unloadable_module_is_skipped(self):
        with tempfile.NamedTemporaryFile(suffix=".so") as not_a_library:
            not_a_library.write(b"not a library")
            not_a_library.flush()
            result = run_helper("list", env={"ZFO_TEST_PKCS11_MODULE": not_a_library.name})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [])
        self.assertIn(not_a_library.name, result.stderr.decode())

    def test_missing_test_module_leaves_no_module_to_load(self):
        with mock.patch.dict(os.environ, {"ZFO_TEST_PKCS11_MODULE": "/nonexistent"}):
            self.assertEqual(pkcs11_helper.module_paths(), [])


if __name__ == "__main__":
    unittest.main()
