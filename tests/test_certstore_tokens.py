import base64
import hashlib
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from support import ROOT, TEST_TOKEN_ENV, needs_test_token

import certstore

TEST_PIN = "1234"
NO_TOKEN_MESSAGE = "Karta nebo token nejsou připojené."
TIMEOUT_MESSAGE = "Karta neodpověděla. Zkuste ji vytáhnout a znovu vložit."


def thumbprint(name):
    certificate = x509.load_pem_x509_certificate((ROOT / "pki" / name).read_bytes())
    return hashlib.sha1(certificate.public_bytes(serialization.Encoding.DER)).hexdigest()


def system_entry(sha1, key_type):
    return {"id": f"system:{sha1}", "key_type": key_type, "source": "system"}


@needs_test_token
class TokenIdentitiesTest(unittest.TestCase):
    def setUp(self):
        for patcher in (mock.patch.dict(os.environ, TEST_TOKEN_ENV), mock.patch.dict(certstore.LISTED_TOKEN_ENTRIES, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.rsa, self.ec = thumbprint("user.crt"), thumbprint("user-ec.crt")

    def listed(self, system=()):
        with mock.patch.object(certstore, "signing_identities", return_value=list(system)):
            return {entry["id"]: entry for entry in certstore.token_identities()}

    def test_token_identities_list_the_test_token(self):
        listed = self.listed()
        self.assertEqual({f"pkcs11:{self.rsa}", f"pkcs11:{self.ec}"}, set(listed))
        for entry in listed.values():
            self.assertEqual("pkcs11", entry["source"])
            self.assertTrue(entry["software"])
            self.assertFalse(entry["token"])
            self.assertTrue(entry["needs_password"])
            self.assertNotIn("replaces", entry)
        self.assertEqual("rsa", listed[f"pkcs11:{self.rsa}"]["key_type"])
        self.assertEqual("ec", listed[f"pkcs11:{self.ec}"]["key_type"])

    def test_rsa_certificate_offered_by_the_system_is_not_repeated(self):
        listed = self.listed([system_entry(self.rsa, "rsa")])
        self.assertEqual({f"pkcs11:{self.ec}"}, set(listed))

    def test_ec_certificate_offered_by_the_system_replaces_it(self):
        listed = self.listed([system_entry(self.ec, "ec")])
        self.assertEqual(f"system:{self.ec}", listed[f"pkcs11:{self.ec}"]["replaces"])
        self.assertNotIn("replaces", listed[f"pkcs11:{self.rsa}"])

    def test_same_certificate_from_two_modules_is_listed_once(self):
        entries = certstore._helper_entries()
        twice = entries + [{**entry, "module": entry["module"] + ".other"} for entry in entries]
        with mock.patch.object(certstore, "_helper_entries", return_value=twice):
            self.assertEqual(2, len(self.listed()))

    def test_loaded_token_key_signs_like_a_file_key(self):
        key, certificate = certstore.load_identity(f"pkcs11:{self.rsa}", TEST_PIN)
        signature = key.sign(b"x", PKCS1v15(), hashes.SHA256())
        certificate.public_key().verify(signature, b"x", PKCS1v15(), hashes.SHA256())

    def test_loaded_ec_token_key_signs_in_der(self):
        from cryptography.hazmat.primitives.asymmetric import ec
        key, certificate = certstore.load_identity(f"pkcs11:{self.ec}", TEST_PIN)
        signature = key.sign(b"x", ec.ECDSA(hashes.SHA256()))
        certificate.public_key().verify(signature, b"x", ec.ECDSA(hashes.SHA256()))

    def test_wrong_pin_reaches_the_user_in_czech(self):
        key, _ = certstore.load_identity(f"pkcs11:{self.rsa}", "0000")
        with self.assertRaisesRegex(RuntimeError, "^Nesprávný PIN"):
            key.sign(b"x", PKCS1v15(), hashes.SHA256())


class TokenHelperWithoutTokenTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(certstore.LISTED_TOKEN_ENTRIES, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_hanging_module_is_killed_at_the_time_limit(self):
        sleeper = [sys.executable, "-c", "import time; time.sleep(5)"]
        started = time.monotonic()
        with (mock.patch.object(certstore, "helper_command", return_value=sleeper),
              mock.patch.object(certstore, "PKCS11_LIST_TIMEOUT", 1)):
            with self.assertRaises(RuntimeError) as raised:
                certstore.token_identities()
        self.assertEqual(TIMEOUT_MESSAGE, str(raised.exception))
        self.assertLess(time.monotonic() - started, 3)

    def test_removed_token_is_reported_in_czech(self):
        with mock.patch.object(certstore, "_helper_entries", return_value=[]):
            with self.assertRaises(LookupError) as raised:
                certstore.load_identity(f"pkcs11:{'a' * 40}", TEST_PIN)
        self.assertEqual(NO_TOKEN_MESSAGE, str(raised.exception))

    def entry_of_user_certificate(self, protected_auth):
        der = x509.load_pem_x509_certificate((ROOT / "pki" / "user.crt").read_bytes()).public_bytes(serialization.Encoding.DER)
        return {"certificate": base64.b64encode(der).decode(), "module": "module", "serial": "serial", "cka_id": "01",
                "key_type": "rsa", "protected_auth": protected_auth, "hardware": True}

    def test_empty_pin_is_refused_before_it_reaches_the_token(self):
        entry = self.entry_of_user_certificate(protected_auth=False)
        with mock.patch.object(certstore, "_helper_entries", return_value=[entry]):
            for pin in (None, ""):
                with self.assertRaises(ValueError) as raised:
                    certstore.load_identity(f"pkcs11:{thumbprint('user.crt')}", pin)
                self.assertEqual("Zadejte PIN.", str(raised.exception))

    def test_empty_pin_is_allowed_for_a_pin_pad(self):
        entry = self.entry_of_user_certificate(protected_auth=True)
        with mock.patch.object(certstore, "_helper_entries", return_value=[entry]):
            key, _certificate = certstore.load_identity(f"pkcs11:{thumbprint('user.crt')}", None)
        self.assertTrue(key.protected_auth)

    def test_signing_uses_the_card_listed_for_the_dialog(self):
        entry = self.entry_of_user_certificate(protected_auth=False)
        with mock.patch.object(certstore, "_helper_entries", return_value=[entry]), \
             mock.patch.object(certstore, "signing_identities", return_value=[]):
            certstore.token_identities()
        with mock.patch.object(certstore, "_helper_entries", side_effect=AssertionError("listed again")):
            key, _certificate = certstore.load_identity(f"pkcs11:{thumbprint('user.crt')}", TEST_PIN)
        self.assertEqual(("module", "serial", "01"), (key.module, key.serial, key.cka_id))

    def test_certificate_missing_from_the_last_listing_is_looked_up_on_the_cards(self):
        entry = self.entry_of_user_certificate(protected_auth=False)
        with mock.patch.object(certstore, "_helper_entries", return_value=[entry]) as listing:
            certstore.load_identity(f"pkcs11:{thumbprint('user.crt')}", TEST_PIN)
        listing.assert_called_once()

    def test_pin_is_not_on_the_command_line(self):
        key = certstore.Pkcs11Key("module", "serial", "01", "rsa", False, TEST_PIN)
        finished = subprocess.CompletedProcess([], 0, b"c2ln", b"")
        with mock.patch.object(subprocess, "run", return_value=finished) as run:
            key.sign(b"data", PKCS1v15(), hashes.SHA256())
        self.assertTrue(run.called)
        for call in run.mock_calls:
            self.assertNotIn(TEST_PIN, [str(part) for part in call.args[0]])
            self.assertNotIn(TEST_PIN, str(call.kwargs.get("env", "")))
        self.assertTrue(run.call_args.kwargs["input"].startswith(TEST_PIN.encode() + b"\n"))

    def test_protected_authentication_path_sends_an_empty_pin_and_waits_longer(self):
        key = certstore.Pkcs11Key("module", "serial", "01", "rsa", True, TEST_PIN)
        finished = subprocess.CompletedProcess([], 0, b"c2ln", b"")
        with mock.patch.object(subprocess, "run", return_value=finished) as run:
            key.sign(b"data", PKCS1v15(), hashes.SHA256())
        self.assertEqual(b"\ndata", run.call_args.kwargs["input"])
        self.assertEqual(certstore.PKCS11_PROTECTED_SIGN_TIMEOUT, run.call_args.kwargs["timeout"])

    def helper_result(self, returncode, stdout=b"", stderr=b""):
        return mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], returncode, stdout, stderr))

    def test_only_the_last_line_of_a_known_failure_reaches_the_user(self):
        stderr = b"APDU 00 a4 04 00\nAPDU 90 00\nKarta podpis odm\xc3\xadtla.\n\n"
        with self.helper_result(certstore.HELPER_KNOWN_FAILURE, stderr=stderr):
            with self.assertRaises(RuntimeError) as raised:
                certstore._run_pkcs11_helper(["list"], b"", 1)
        self.assertEqual("Karta podpis odmítla.", str(raised.exception))

    def test_empty_signature_from_the_helper_is_a_failure(self):
        key = certstore.Pkcs11Key("module", "serial", "01", "rsa", False, TEST_PIN)
        for output in (b"", b"\n", b"not base64!"):
            with self.helper_result(0, output):
                with self.assertRaises(RuntimeError) as raised:
                    key.sign(b"data", PKCS1v15(), hashes.SHA256())
            self.assertEqual("Práce s kartou selhala.", str(raised.exception))

    def test_unreadable_listing_from_the_helper_is_a_failure(self):
        for output in (b"", b"{broken", b"{}"):
            with self.helper_result(0, output):
                with self.assertRaises(RuntimeError) as raised:
                    certstore._helper_entries()
            self.assertEqual("Práce s kartou selhala.", str(raised.exception))

    def test_unsupported_hash_is_refused(self):
        key = certstore.Pkcs11Key("module", "serial", "01", "rsa", False, TEST_PIN)
        with self.assertRaises(ValueError):
            key.sign(b"data", PKCS1v15(), hashes.SHA512())

    def test_helper_command_per_host(self):
        with mock.patch.object(certstore, "FROZEN", True), mock.patch.object(certstore, "IS_MAC", True):
            self.assertEqual([sys.executable, "--pkcs11"], certstore.helper_command())
        with mock.patch.object(certstore, "FROZEN", True), mock.patch.object(certstore, "IS_MAC", False):
            self.assertEqual([sys.executable, "--serve", "--pkcs11"], certstore.helper_command())

    def test_system_ec_identity_is_marked_unusable(self):
        ec_certificate = x509.load_pem_x509_certificate((ROOT / "pki" / "user-ec.crt").read_bytes())
        offered = [{"sha1": thumbprint("user-ec.crt"), "subject": "EC", "cert": ec_certificate, "token": False}]
        with (mock.patch.object(certstore, "IS_MAC", True), mock.patch.object(certstore.keychain, "signing_identities",
                                                                             return_value=offered),
              mock.patch.object(certstore, "TEST_KEYCHAIN", ROOT / "missing.keychain-db"),
              mock.patch.object(certstore, "_files_index", return_value=(None, []))):
            [entry] = certstore.signing_identities()
        self.assertEqual("ec", entry["key_type"])
        self.assertEqual("Tento certifikát zatím nejde použít k\u00a0podpisu.", entry["unusable"])


if __name__ == "__main__":
    unittest.main()
