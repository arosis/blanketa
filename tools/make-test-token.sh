#!/bin/bash
# Test token for PKCS#11 tests without a real card: a SoftHSM2 token "Blanketa TEST" (user PIN 1234) holding the RSA
# test identity (CKA_ID 01) and the EC P-256 one (CKA_ID 02) from pki/ (user-ec.*, made by make-test-pki.sh). Run tools/make-test-pki.sh first. Output goes to
# pki/softhsm/ (or the directory given); the module path lands in its file "module". Never use it for anything but tests.
#   tools/make-test-token.sh [DIR]
# Needs softhsm2-util (brew install softhsm, apt-get install softhsm2) and Python with python-pkcs11 (PYTHON=... to choose).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
DIR="$(mkdir -p "${1:-pki/softhsm}" && cd "${1:-pki/softhsm}" && pwd)"
PKI="$ROOT/pki"
USER_PIN=1234
SO_PIN=12345678

module=""
for candidate in /opt/homebrew/lib/softhsm/libsofthsm2.so /usr/local/lib/softhsm/libsofthsm2.so \
  /usr/lib/softhsm/libsofthsm2.so /usr/lib/x86_64-linux-gnu/softhsm/libsofthsm2.so \
  /usr/lib/aarch64-linux-gnu/softhsm/libsofthsm2.so /usr/lib64/pkcs11/libsofthsm2.so; do
  if [ -f "$candidate" ]; then module="$candidate"; break; fi
done
[ -n "$module" ] || { echo "SoftHSM2 module not found" >&2; exit 1; }

rm -rf "$DIR/tokens" "$DIR/softhsm2.conf" "$DIR/module"
mkdir -p "$DIR/tokens"
cat > "$DIR/softhsm2.conf" <<CONF
directories.tokendir = $DIR/tokens
objectstore.backend = file
log.level = ERROR
CONF
export SOFTHSM2_CONF="$DIR/softhsm2.conf"
softhsm2-util --init-token --free --label "Blanketa TEST" --pin "$USER_PIN" --so-pin "$SO_PIN" >/dev/null

"${PYTHON:-python3}" -I - "$module" "$USER_PIN" "$PKI" <<'PY'
import sys
from asn1crypto import keys
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
import pkcs11
from pkcs11 import Attribute, KeyType, ObjectClass

module, user_pin, pki = sys.argv[1:]


def big_endian(number):
    return number.to_bytes((number.bit_length() + 7) // 8, "big")


def private_key_attributes(key):
    if isinstance(key, rsa.RSAPrivateKey):
        numbers = key.private_numbers()
        return {
            Attribute.KEY_TYPE: KeyType.RSA,
            Attribute.MODULUS: big_endian(numbers.public_numbers.n),
            Attribute.PUBLIC_EXPONENT: big_endian(numbers.public_numbers.e),
            Attribute.PRIVATE_EXPONENT: big_endian(numbers.d),
            Attribute.PRIME_1: big_endian(numbers.p),
            Attribute.PRIME_2: big_endian(numbers.q),
            Attribute.EXPONENT_1: big_endian(numbers.dmp1),
            Attribute.EXPONENT_2: big_endian(numbers.dmq1),
            Attribute.COEFFICIENT: big_endian(numbers.iqmp),
        }
    return {
        Attribute.KEY_TYPE: KeyType.EC,
        Attribute.EC_PARAMS: keys.ECDomainParameters("named", keys.NamedCurve("secp256r1")).dump(),
        Attribute.VALUE: big_endian(key.private_numbers().private_value),
    }


with pkcs11.lib(module).get_token(token_label="Blanketa TEST").open(rw=True, user_pin=user_pin) as session:
    for ckaid, label, key_file, certificate_file in (
        (b"\x01", "Testovaci Podepisujici", "user.key", "user.crt"),
        (b"\x02", "Testovaci Podepisujici EC", "user-ec.key", "user-ec.crt"),
    ):
        key = serialization.load_pem_private_key(open(f"{pki}/{key_file}", "rb").read(), None)
        certificate = x509.load_pem_x509_certificate(open(f"{pki}/{certificate_file}", "rb").read())
        session.create_object({
            Attribute.CLASS: ObjectClass.PRIVATE_KEY, Attribute.ID: ckaid, Attribute.LABEL: label,
            Attribute.PRIVATE: True, Attribute.SIGN: True, Attribute.TOKEN: True,
            **private_key_attributes(key),
        })
        session.create_object({
            Attribute.CLASS: ObjectClass.CERTIFICATE, Attribute.ID: ckaid, Attribute.LABEL: label,
            Attribute.TOKEN: True, Attribute.CERTIFICATE_TYPE: pkcs11.CertificateType.X_509,
            Attribute.VALUE: certificate.public_bytes(serialization.Encoding.DER),
            Attribute.SUBJECT: certificate.subject.public_bytes(),
        })
PY

echo "$module" > "$DIR/module"
echo "test token in $DIR, module $module"
