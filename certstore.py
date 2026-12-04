import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.serialization import pkcs12

import keychain
import revocation
import trustlist

ROOT = Path(__file__).resolve().parent
RESOURCES = Path(getattr(sys, "_MEIPASS", ROOT))
IS_MAC, IS_WINDOWS = sys.platform == "darwin", sys.platform == "win32"
# Windows refuses to replace a file another process has open: another window reading a settings file, or an antivirus
# scanning a file that has just been written.
REPLACE_ATTEMPTS = 20
SECONDS_BEFORE_NEXT_REPLACE = 0.05


def config_dir():
    if IS_MAC:
        base = Path.home() / "Library/Application Support/Blanketa"
    elif IS_WINDOWS:
        base = Path(os.environ.get("APPDATA", Path.home())) / "Blanketa"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "blanketa"
    base.mkdir(parents=True, exist_ok=True)
    return base


def replace_path(source, target, attempts=REPLACE_ATTEMPTS):
    for attempt in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(SECONDS_BEFORE_NEXT_REPLACE)


def replace_file(path, text, attempts=REPLACE_ATTEMPTS):
    partial = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".part",
                                         delete=False) as partial:
            partial.write(text)
        replace_path(partial.name, path, attempts)
    except BaseException:
        if partial is not None:
            Path(partial.name).unlink(missing_ok=True)
        raise


FROZEN = hasattr(sys, "_MEIPASS")
TEST_PASSWORD = os.environ.get("ZFO_TEST_KEYCHAIN_PASSWORD", "test")
TEST_KEYCHAIN = Path(os.environ.get("ZFO_TEST_KEYCHAIN", config_dir() / "test.keychain-db" if FROZEN
                                    else ROOT / "pki/test.keychain-db"))
TEST_PFX = Path(os.environ.get("ZFO_TEST_PFX", config_dir() / "test.pfx" if FROZEN else ROOT / "pki/user.pfx"))


def _run_winsign(args, data=None):
    script = RESOURCES / "winsign.ps1"
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                             "-File", str(script), *args], input=data, capture_output=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace").strip() or "winsign selhal")
    return result.stdout


# Every key duck-types cryptography's RSAPrivateKey.sign(data, padding, algorithm), which zfo_sign and pdf_sign use.
class WindowsKey:
    def __init__(self, sha1):
        self.sha1 = sha1

    def sign(self, data, _padding, algorithm):
        # Data goes through a file: PowerShell has no binary stdin.
        with tempfile.NamedTemporaryFile(delete=False) as data_file:
            data_file.write(data)
        try:
            algorithm_name = "sha1" if algorithm.name == "sha1" else "sha256"
            return base64.b64decode(_run_winsign(["sign", self.sha1, algorithm_name, data_file.name]).strip())
        finally:
            os.unlink(data_file.name)


def _windows_identities():
    found = json.loads(_run_winsign(["list"]) or b"[]")
    for item in found if isinstance(found, list) else [found]:
        item["cert"] = x509.load_der_x509_certificate(base64.b64decode(item.pop("certificate")))
        yield item


PKCS11_LIST_TIMEOUT = 15
PKCS11_SIGN_TIMEOUT = 30
PKCS11_PROTECTED_SIGN_TIMEOUT = 120
MESSAGE_CARD_UNRESPONSIVE = "Karta neodpověděla. Zkuste ji vytáhnout a znovu vložit."
MESSAGE_NO_CARD = "Karta nebo token nejsou připojené."
MESSAGE_PIN_REQUIRED = "Zadejte PIN."
MESSAGE_EC_UNUSABLE = "Tento certifikát zatím nejde použít k\u00a0podpisu."
PKCS11_MECHANISMS = {("rsa", "sha1"): "rsa-sha1", ("rsa", "sha256"): "rsa-sha256", ("ec", "sha256"): "ecdsa-sha256"}
HELPER_KNOWN_FAILURE = 2
MESSAGE_CARD_FAILED = "Práce s kartou selhala."
LISTED_TOKEN_ENTRIES = {}


def helper_command():
    if FROZEN:
        return [sys.executable, "--pkcs11"] if IS_MAC else [sys.executable, "--serve", "--pkcs11"]
    return [sys.executable, "-I", str(ROOT / "pkcs11_helper.py")]


def _run_pkcs11_helper(args, stdin, timeout):
    try:
        result = subprocess.run([*helper_command(), *args], input=stdin, capture_output=True, timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RuntimeError(MESSAGE_CARD_UNRESPONSIVE) from None
    if result.returncode == HELPER_KNOWN_FAILURE:
        lines = result.stderr.decode(errors="replace").strip().splitlines()
        raise RuntimeError(lines[-1].strip() if lines else MESSAGE_CARD_FAILED)
    if result.returncode:
        raise RuntimeError(MESSAGE_CARD_FAILED)
    return result.stdout


def _helper_entries():
    try:
        entries = json.loads(_run_pkcs11_helper(["list"], b"", PKCS11_LIST_TIMEOUT))
    except json.JSONDecodeError:
        raise RuntimeError(MESSAGE_CARD_FAILED) from None
    if not isinstance(entries, list):
        raise RuntimeError(MESSAGE_CARD_FAILED)
    return entries


def _thumbprint(der):
    return hashlib.sha1(der).hexdigest()


class Pkcs11Key:
    def __init__(self, module, serial, cka_id, key_type, protected_auth, pin):
        self.module, self.serial, self.cka_id, self.key_type = module, serial, cka_id, key_type
        self.protected_auth, self.pin = protected_auth, pin

    def sign(self, data, padding_or_ecdsa, algorithm=None):
        hash_name = (algorithm or padding_or_ecdsa.algorithm).name
        mechanism = PKCS11_MECHANISMS.get((self.key_type, hash_name))
        if mechanism is None:
            raise ValueError(f"nepodporovaný algoritmus {self.key_type}/{hash_name}")
        pin = b"" if self.protected_auth else self.pin.encode()
        timeout = PKCS11_PROTECTED_SIGN_TIMEOUT if self.protected_auth else PKCS11_SIGN_TIMEOUT
        output = _run_pkcs11_helper(["sign", self.module, self.serial, self.cka_id, mechanism], pin + b"\n" + data,
                                    timeout)
        try:
            signature = base64.b64decode(output.strip(), validate=True)
        except ValueError:
            raise RuntimeError(MESSAGE_CARD_FAILED) from None
        if not signature:
            raise RuntimeError(MESSAGE_CARD_FAILED)
        if self.key_type == "ec":
            half = len(signature) // 2
            return encode_dss_signature(int.from_bytes(signature[:half], "big"), int.from_bytes(signature[half:], "big"))
        return signature


def _entries_by_thumbprint(entries):
    by_thumbprint = {}
    for entry in entries:
        cert = x509.load_der_x509_certificate(base64.b64decode(entry["certificate"]))
        by_thumbprint.setdefault(_thumbprint(cert.public_bytes(serialization.Encoding.DER)), (entry, cert))
    return by_thumbprint


def token_identities():
    system = {identity["id"]: identity for identity in signing_identities() if identity["source"] == "system"}
    listed = _entries_by_thumbprint(_helper_entries())
    LISTED_TOKEN_ENTRIES.clear()
    LISTED_TOKEN_ENTRIES.update(listed)
    found = {}
    for sha1, (entry, cert) in listed.items():
        system_id = f"system:{sha1}"
        if system_id in system and entry["key_type"] == "rsa":
            continue
        identity = {"id": f"pkcs11:{sha1}", "subject": _common_name(cert), "source": "pkcs11",
                    "token": entry["hardware"], "software": not entry["hardware"],
                    "needs_password": not entry["protected_auth"], "not_after": f"{cert.not_valid_after_utc:%d. %m. %Y}",
                    "key_type": entry["key_type"]}
        if system_id in system:
            identity["replaces"] = system_id
        found[sha1] = identity
    return list(found.values())


def _load_token_identity(sha1, pin):
    listed = LISTED_TOKEN_ENTRIES.get(sha1) or _entries_by_thumbprint(_helper_entries()).get(sha1)
    if listed is None:
        raise LookupError(MESSAGE_NO_CARD)
    entry, cert = listed
    if not pin and not entry["protected_auth"]:
        raise ValueError(MESSAGE_PIN_REQUIRED)
    return Pkcs11Key(entry["module"], entry["serial"], entry["cka_id"], entry["key_type"], entry["protected_auth"], pin or ""), cert


def _files_index():
    path = config_dir() / "certificates.json"
    return path, (json.loads(path.read_text(encoding="utf-8")) if path.exists() else [])


def add_pfx(data, password):
    # Keeps a copy of the still encrypted file; the password only checks it opens.
    key, cert, _ = pkcs12.load_key_and_certificates(data, password.encode() if password else None)
    if key is None or cert is None:
        raise ValueError("Soubor neobsahuje certifikát se soukromým klíčem")
    if not _can_sign(cert):
        raise ValueError("Certifikát není určen k podepisování")
    sha1 = hashlib.sha1(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    folder = config_dir() / "certificates"
    folder.mkdir(exist_ok=True)
    (folder / f"{sha1}.p12").write_bytes(data)
    index_path, index = _files_index()
    index = [entry for entry in index if entry["sha1"] != sha1] + [
        {"sha1": sha1, "subject": _common_name(cert), "not_after": f"{cert.not_valid_after_utc:%d. %m. %Y}",
         "key_type": _key_type(cert.public_key())}]
    index_path.write_text(json.dumps(index), encoding="utf-8")
    return sha1


def remove_pfx(sha1):
    sha1 = _validated_sha1(sha1)
    index_path, index = _files_index()
    index_path.write_text(json.dumps([entry for entry in index if entry["sha1"] != sha1]), encoding="utf-8")
    (config_dir() / "certificates" / f"{sha1}.p12").unlink(missing_ok=True)


def _load_pfx(path, password):
    try:
        key, cert, _ = pkcs12.load_key_and_certificates(path.read_bytes(), password.encode() if password else None)
    except ValueError:
        raise ValueError("Nesprávné heslo k souboru s certifikátem") from None
    return key, cert


def _key_type(public_key):
    return "ec" if isinstance(public_key, ec.EllipticCurvePublicKey) else "rsa"


def _identity_entry(source, sha1, subject, cert, token=False, needs_password=False):
    entry = {"id": f"{source}:{sha1}", "subject": subject, "token": token, "source": source,
             "needs_password": needs_password, "not_after": f"{cert.not_valid_after_utc:%d. %m. %Y}",
             "key_type": _key_type(cert.public_key()), "cert": cert}
    if source == "system" and entry["key_type"] == "ec":
        entry["unusable"] = MESSAGE_EC_UNUSABLE
    return entry


def _common_name(cert):
    names = cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    return names[0].value if names else cert.subject.rfc4514_string()


def _can_sign(cert):
    try:
        usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
        return usage.digital_signature or usage.content_commitment
    except x509.ExtensionNotFound:
        return True


def signing_identities():
    found = []
    if IS_MAC:
        found += [_identity_entry("system", identity["sha1"], identity["subject"], identity["cert"], identity["token"]) for identity in keychain.signing_identities()]
        if TEST_KEYCHAIN.exists():
            found += [_identity_entry("test", identity["sha1"], identity["subject"], identity["cert"])
                      for identity in keychain.signing_identities(TEST_KEYCHAIN, TEST_PASSWORD)]
    else:
        if IS_WINDOWS:
            found += [_identity_entry("system", identity["sha1"], identity["subject"], identity["cert"], identity["token"]) for identity in _windows_identities()]
        if TEST_PFX.exists():
            _, cert = _load_pfx(TEST_PFX, TEST_PASSWORD)
            sha1 = hashlib.sha1(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
            found.append(_identity_entry("test", sha1, _common_name(cert), cert))
    found = [identity for identity in found if _can_sign(identity.pop("cert"))]
    # Added files are listed from the index: their certificate is usually encrypted together with the key.
    for entry in _files_index()[1]:
        if (config_dir() / "certificates" / f"{entry['sha1']}.p12").exists():
            found.append({"id": f"file:{entry['sha1']}", "subject": entry["subject"], "token": False, "source": "file",
                          "needs_password": True, "not_after": entry["not_after"],
                          "key_type": entry.get("key_type", "rsa")})
    return found


def _validated_sha1(value):
    # Ids come from requests and name files, so nothing but a SHA-1 thumbprint is accepted.
    if not re.fullmatch(r"[0-9a-f]{40}", value or ""):
        raise LookupError(f"neplatný certifikát {value!r}")
    return value


def load_identity(identity_id, password=None):
    source, sha1 = identity_id.split(":", 1)
    sha1 = _validated_sha1(sha1.lower())
    if source == "pkcs11":
        return _load_token_identity(sha1, password)
    if source == "file":
        return _load_pfx(config_dir() / "certificates" / f"{sha1}.p12", password)
    if source == "test" and not IS_MAC:
        return _load_pfx(TEST_PFX, TEST_PASSWORD)
    if IS_MAC:
        return keychain.load_identity(sha1, *((TEST_KEYCHAIN, TEST_PASSWORD) if source == "test" else ()))
    if IS_WINDOWS:
        match = next((identity for identity in _windows_identities() if identity["sha1"] == sha1), None)
        if match is None:
            raise LookupError(f"certifikát {sha1} nebyl nalezen")
        return WindowsKey(sha1), match["cert"]
    raise LookupError(f"certifikát {identity_id} nebyl nalezen")


def _linux_system_roots():
    for bundle in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/ca-bundle.pem",
                   "/etc/ssl/cert.pem"):
        if Path(bundle).exists():
            return x509.load_pem_x509_certificates(Path(bundle).read_bytes())
    return []


def trust_verdicts(certificates):
    result = []
    for der, verdict in zip(certificates, _system_trust(certificates), strict=True):
        if verdict["trusted"]:
            result.append({**verdict, "source": "system", "unverifiable": False})
            continue
        listed = trustlist.check_certificate(der, config_dir() / "trustlists")
        # The system's own reason is in English and technical; the list's says what the reader can do about it.
        result.append({**listed, "source": "eu" if listed["trusted"] else "system"})
    return result


def stamp_trust_verdict(der, moment):
    return trustlist.check_stamp_certificate(der, moment, config_dir() / "trustlists")


def revocation_status_kept_in_file(der, kept, proven_at):
    return revocation.check_revocation_kept_in_file(der, kept, proven_at, config_dir() / "trustlists")


def revocation_status(der):
    # May download the issuer's list, so never call it while rendering a page.
    return revocation.check_certificate_revocation(der, config_dir() / "trustlists", config_dir() / "crl")


def _system_trust(certificates):
    if not certificates:
        return []
    if IS_MAC:
        return keychain.trust_verdicts(certificates)
    if IS_WINDOWS:
        lines = "\n".join(base64.b64encode(der).decode() for der in certificates).encode()
        return [json.loads(line) for line in _run_winsign(["trust"], lines).splitlines() if line.strip()]
    import asyncio

    from asn1crypto import x509 as asn1_x509
    from pyhanko_certvalidator import CertificateValidator, ValidationContext
    roots = [asn1_x509.Certificate.load(root.public_bytes(serialization.Encoding.DER)) for root in _linux_system_roots()]
    others = [asn1_x509.Certificate.load(der) for der in certificates]
    result = []
    for cert in others:
        context = ValidationContext(trust_roots=roots, other_certs=others, allow_fetching=False)
        try:
            asyncio.run(CertificateValidator(cert, validation_context=context).async_validate_usage(set()))
            result.append({"trusted": True, "reason": ""})
        except Exception as error:  # noqa: BLE001 - any failure means "not trusted", with the reason shown
            result.append({"trusted": False, "reason": str(error).splitlines()[0][:200]})
    return result

