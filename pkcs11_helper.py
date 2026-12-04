"""Lists and signs with certificates on smart cards and tokens through PKCS#11, in a process of its own.

    pkcs11_helper.py list
    pkcs11_helper.py sign MODULE SERIAL CKA_ID_HEX MECHANISM     stdin: PIN, a newline, the data to sign

A vendor module can crash or hang, so the app runs this file as a subprocess. The PIN travels only on stdin.
"""
import base64
import hashlib
import json
import os
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, rsa

TEST_MODULE_VARIABLE = "ZFO_TEST_PKCS11_MODULE"
LINUX_P11_KIT_PROXIES = [
    "/usr/lib/x86_64-linux-gnu/p11-kit-proxy.so",
    "/usr/lib/aarch64-linux-gnu/p11-kit-proxy.so",
    "/usr/lib64/p11-kit-proxy.so",
    "/usr/lib/p11-kit-proxy.so",
]
WINDOWS_DIRECTORY = Path(os.environ.get("SystemRoot", r"C:\Windows"))
SYSTEM_MODULES = {
    "linux": [
        *LINUX_P11_KIT_PROXIES,
        "/usr/lib/x86_64-linux-gnu/libeop2v1czep11.so",
        "/usr/lib/x86_64-linux-gnu/libeopczep11.so",
    ],
    "darwin": [
        "/usr/local/lib/eOPCZE/libeop2v1czep11.dylib",
        "/usr/local/lib/eOPCZE/libeopczep11.dylib",
        "/Library/OpenSC/lib/opensc-pkcs11.so",
    ],
    "win32": [
        r"C:\Program Files\OpenSC Project\OpenSC\pkcs11\opensc-pkcs11.dll",
        str(WINDOWS_DIRECTORY / "System32" / "eop2v1czep11.dll"),
        str(WINDOWS_DIRECTORY / "System32" / "eopczep11.dll"),
    ],
}
DIGEST_INFO_PREFIXES = {
    "sha1": bytes.fromhex("3021300906052b0e03021a05000414"),
    "sha256": bytes.fromhex("3031300d060960864801650304020105000420"),
}
MECHANISM_HASHES = {"rsa-sha1": "sha1", "rsa-sha256": "sha256", "ecdsa-sha256": "sha256"}

MESSAGE_WRONG_PIN = "Nesprávný PIN."
MESSAGE_FINAL_TRY = "Nesprávný PIN. Další chybný pokus kartu zablokuje."
MESSAGE_PIN_LOCKED = "PIN je zablokovaný. Odblokujte ho nástrojem od vydavatele karty."
MESSAGE_TOKEN_GONE = "Karta nebo token nejsou připojené."
MESSAGE_KEY_GONE = "Klíč k certifikátu na kartě nebyl nalezen."
MESSAGE_SIGNING_FAILED = "Karta podpis odmítla."
MESSAGE_BAD_ARGUMENTS = "Neplatné argumenty pomocníka pro karty."


class KnownFailure(Exception):
    pass


def module_paths():
    test_module = os.environ.get(TEST_MODULE_VARIABLE)
    candidates = [test_module] if test_module else SYSTEM_MODULES.get(sys.platform, [])
    return [path for path in candidates if Path(path).is_file()]


def split_pin_and_data(raw):
    pin, _, data = raw.partition(b"\n")
    try:
        return pin.decode("utf-8"), data
    except UnicodeDecodeError:
        raise KnownFailure(MESSAGE_BAD_ARGUMENTS) from None


def binary_stream(stream, file_descriptor, mode):
    return stream.buffer if stream is not None else os.fdopen(file_descriptor, mode, closefd=False)


def key_type_of(certificate):
    public_key = certificate.public_key()
    if isinstance(public_key, rsa.RSAPublicKey):
        return "rsa"
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        return "ec"
    return None


def is_end_entity_signing_certificate(certificate):
    try:
        if certificate.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
            return False
    except x509.ExtensionNotFound:
        pass
    try:
        key_usage = certificate.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        return True
    return key_usage.digital_signature or key_usage.content_commitment


def is_listable(certificate, has_visible_key, is_login_required):
    return (has_visible_key or is_login_required) and is_end_entity_signing_certificate(certificate)


def login_credential(token, pin):
    import pkcs11

    if not pin and token.flags & pkcs11.TokenFlag.PROTECTED_AUTHENTICATION_PATH:
        return pkcs11.PROTECTED_AUTH
    return pin


def token_serial(token):
    return token.serial.decode("ascii", "replace").strip()


def has_visible_key(session, key_id):
    from pkcs11 import Attribute, ObjectClass

    for key_class in (ObjectClass.PRIVATE_KEY, ObjectClass.PUBLIC_KEY):
        if list(session.get_objects({Attribute.CLASS: key_class, Attribute.ID: key_id})):
            return True
    return False


def listed_entry(module, token, session, certificate_object, is_login_required):
    import pkcs11
    from pkcs11 import Attribute, TokenFlag

    key_id = certificate_object[Attribute.ID]
    der = certificate_object[Attribute.VALUE]
    certificate = x509.load_der_x509_certificate(der)
    key_type = key_type_of(certificate)
    if key_type is None or not is_listable(certificate, has_visible_key(session, key_id), is_login_required):
        return None
    return {
        "module": module,
        "token": token.label.strip(),
        "serial": token_serial(token),
        "hardware": bool(token.slot.flags & pkcs11.SlotFlag.HW_SLOT),
        "protected_auth": bool(token.flags & TokenFlag.PROTECTED_AUTHENTICATION_PATH),
        "cka_id": key_id.hex(),
        "certificate": base64.b64encode(der).decode("ascii"),
        "key_type": key_type,
    }


def listed_certificates(module, token, stderr):
    from pkcs11 import Attribute, CertificateType, ObjectClass, TokenFlag

    entries = []
    is_login_required = bool(token.flags & TokenFlag.LOGIN_REQUIRED)
    with token.open() as session:
        certificate_objects = list(session.get_objects(
            {Attribute.CLASS: ObjectClass.CERTIFICATE, Attribute.CERTIFICATE_TYPE: CertificateType.X_509}
        ))
        for certificate_object in certificate_objects:
            try:
                entry = listed_entry(module, token, session, certificate_object, is_login_required)
            except Exception as failure:
                note_skipped(module, failure, stderr)
                continue
            if entry:
                entries.append(entry)
    return entries


def note_skipped(module, failure, stderr):
    stderr.write(f"{module}: {type(failure).__name__}\n".encode("utf-8"))


def list_entries(stderr):
    import pkcs11

    entries = []
    for module in module_paths():
        try:
            for slot in pkcs11.lib(module).get_slots(token_present=True):
                try:
                    entries.extend(listed_certificates(module, slot.get_token(), stderr))
                except Exception as failure:
                    note_skipped(module, failure, stderr)
        except Exception as failure:
            note_skipped(module, failure, stderr)
    return entries


def find_token(module, serial):
    import pkcs11

    try:
        for slot in pkcs11.lib(module).get_slots(token_present=True):
            token = slot.get_token()
            if token_serial(token) == serial:
                return token
    except Exception:
        pass
    raise KnownFailure(MESSAGE_TOKEN_GONE)


def digest_to_sign(mechanism, data):
    hash_name = MECHANISM_HASHES[mechanism]
    digest = hashlib.new(hash_name, data).digest()
    if mechanism.startswith("rsa-"):
        return DIGEST_INFO_PREFIXES[hash_name] + digest
    return digest


def final_try_or_wrong_pin_message(token):
    from pkcs11 import TokenFlag

    try:
        flags = token.slot.get_token().flags
    except Exception:
        return MESSAGE_WRONG_PIN
    return MESSAGE_FINAL_TRY if flags & TokenFlag.USER_PIN_FINAL_TRY else MESSAGE_WRONG_PIN


def sign_with_token(module, serial, key_id, mechanism, pin, data):
    import pkcs11
    from pkcs11 import Attribute, Mechanism, ObjectClass, TokenFlag

    token = find_token(module, serial)
    if token.flags & TokenFlag.USER_PIN_LOCKED:
        raise KnownFailure(MESSAGE_PIN_LOCKED)
    to_sign = digest_to_sign(mechanism, data)
    pkcs11_mechanism = Mechanism.RSA_PKCS if mechanism.startswith("rsa-") else Mechanism.ECDSA
    try:
        with token.open(user_pin=login_credential(token, pin)) as session:
            keys = list(session.get_objects({Attribute.CLASS: ObjectClass.PRIVATE_KEY, Attribute.ID: key_id}))
            if not keys:
                raise KnownFailure(MESSAGE_KEY_GONE)
            return keys[0].sign(to_sign, mechanism=pkcs11_mechanism)
    except pkcs11.PinLocked:
        raise KnownFailure(MESSAGE_PIN_LOCKED) from None
    except (pkcs11.PinIncorrect, pkcs11.PinInvalid, pkcs11.PinLenRange):
        raise KnownFailure(final_try_or_wrong_pin_message(token)) from None
    except (pkcs11.TokenNotPresent, pkcs11.DeviceRemoved, pkcs11.NoSuchToken, pkcs11.SessionHandleInvalid):
        raise KnownFailure(MESSAGE_TOKEN_GONE) from None
    except pkcs11.PKCS11Error:
        raise KnownFailure(MESSAGE_SIGNING_FAILED) from None


def run_list(stdout, stderr):
    stdout.write(json.dumps(list_entries(stderr)).encode("ascii"))
    return 0


def run_sign(arguments, stdin, stdout):
    if len(arguments) != 4 or arguments[3] not in MECHANISM_HASHES:
        raise KnownFailure(MESSAGE_BAD_ARGUMENTS)
    module, serial, key_id_hex, mechanism = arguments
    try:
        key_id = bytes.fromhex(key_id_hex)
    except ValueError:
        raise KnownFailure(MESSAGE_BAD_ARGUMENTS) from None
    pin, data = split_pin_and_data(stdin.read())
    signature = sign_with_token(module, serial, key_id, mechanism, pin, data)
    stdout.write(base64.b64encode(signature))
    return 0


def main(args):
    stdin = binary_stream(sys.stdin, 0, "rb")
    stdout = binary_stream(sys.stdout, 1, "wb")
    stderr = binary_stream(sys.stderr, 2, "wb")
    try:
        if args[:1] == ["list"] and len(args) == 1:
            return run_list(stdout, stderr)
        if args[:1] == ["sign"]:
            return run_sign(args[1:], stdin, stdout)
        raise KnownFailure(MESSAGE_BAD_ARGUMENTS)
    except KnownFailure as failure:
        stderr.write(f"{failure}\n".encode("utf-8"))
        return 2
    finally:
        stdout.flush()
        stderr.flush()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
