import asyncio
import base64
import copy
import hashlib
import random
import sys
import zipfile
from datetime import datetime, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from lxml import etree

DS = "http://www.w3.org/2000/09/xmldsig#"
FM = "http://software602.cz/forms"
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
EXCLUSIVE_C14N = "http://www.w3.org/2001/10/xml-exc-c14n#"
XADES = "http://uri.etsi.org/01903/v1.3.2#"
SIGNED_PROPERTIES_TYPE = "http://uri.etsi.org/01903#SignedProperties"
ALGORITHMS = {
    "sha1": (DS + "rsa-sha1", DS + "sha1", hashes.SHA1(), hashlib.sha1),
    "sha256": ("http://www.w3.org/2001/04/xmldsig-more#rsa-sha256",
               "http://www.w3.org/2001/04/xmlenc#sha256", hashes.SHA256(), hashlib.sha256),
}


def ds_tag(tag):
    return f"{{{DS}}}{tag}"


def xades_tag(tag):
    return f"{{{XADES}}}{tag}"


def new_unique_ids(root, count):
    used = set(root.xpath("//@Id"))
    ids = []
    while len(ids) < count:
        candidate = f"_{random.randint(10**7, 10**8 - 1)}"
        if candidate not in used:
            used.add(candidate)
            ids.append(candidate)
    return ids


def fill_data_instance(inner, values, strict=True):
    # The data live in an unreferenced dsig:Object appended to the publisher signature, so the publisher layers stay valid
    # and only the user's signature covers the data.
    data_objects = inner.xpath("dsig:Object[not(@Id)]", namespaces={"dsig": DS})
    if data_objects:
        data = data_objects[0][0]
    else:
        instance = inner.xpath("//form:model/form:instance/*", namespaces={"form": FM})[0]
        data = copy.deepcopy(instance)
        etree.SubElement(inner, ds_tag("Object")).append(data)
    for name, value in values.items():
        matches = data.xpath(".//*[local-name()=$name]", name=name)
        if matches:
            matches[0].text = value
        elif strict:
            raise SystemExit(f"field not found: {name}")


def sign_form(fo_bytes, key, cert, algorithm="sha256", values=None, strict=True, *, xades=False, time_stamper=None):
    if not isinstance(cert.public_key(), rsa.RSAPublicKey):
        raise ValueError("Podpis ZFO vyžaduje certifikát s\u00a0klíčem RSA.")
    if time_stamper is not None and not xades:
        raise ValueError("Časové razítko lze připojit jen k\u00a0podpisu XAdES.")
    signature_method, digest_method, signature_hash, digest_function = ALGORITHMS[algorithm]
    inner = etree.fromstring(fo_bytes, etree.XMLParser(huge_tree=True))
    if values:
        fill_data_instance(inner, values, strict)
    signature_id, object_id, qualifying_id, properties_id, reference_id = new_unique_ids(inner, 5)
    signed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    signature = etree.Element(ds_tag("Signature"), nsmap={"dsig": DS}, Id=signature_id)
    signed_info_element = etree.SubElement(signature, ds_tag("SignedInfo"))
    etree.SubElement(signed_info_element, ds_tag("CanonicalizationMethod"), Algorithm=EXCLUSIVE_C14N)
    etree.SubElement(signed_info_element, ds_tag("SignatureMethod"), Algorithm=signature_method)
    digest_value = add_reference(signed_info_element, "#" + object_id, C14N, digest_method,
                                 **({"Id": reference_id} if xades else {}))
    if xades:
        properties_digest_value = add_reference(signed_info_element, "#" + properties_id, EXCLUSIVE_C14N, digest_method,
                                                Type=SIGNED_PROPERTIES_TYPE)
    signature_value = etree.SubElement(signature, ds_tag("SignatureValue"), Id="_" + object_id)
    key_info = etree.SubElement(signature, ds_tag("KeyInfo"))
    x509data = etree.SubElement(key_info, ds_tag("X509Data"))
    certificate_der = cert.public_bytes(serialization.Encoding.DER)
    etree.SubElement(x509data, ds_tag("X509Certificate")).text = base64.b64encode(certificate_der).decode()

    signed_object = etree.SubElement(signature, ds_tag("Object"), Id=object_id, MimeType="text/xml")
    signed_object.append(inner)
    properties = etree.SubElement(signed_object, ds_tag("SignatureProperties"))
    signature_property = etree.SubElement(properties, ds_tag("SignatureProperty"), Target="#" + signature_id)
    etree.SubElement(signature_property, f"{{{FM}}}systeminfo", nsmap={"fm": FM}, datetime=signed_at)

    digest_value.text = base64.b64encode(
        digest_function(etree.tostring(signed_object, method="c14n", exclusive=False)).digest()).decode()
    if xades:
        signed_properties = add_qualifying_properties(signature, qualifying_id, properties_id, signed_at, certificate_der,
                                                      "#" + reference_id)
        properties_digest_value.text = base64.b64encode(
            digest_function(etree.tostring(signed_properties, method="c14n", exclusive=True)).digest()).decode()
    signed_info = etree.tostring(signed_info_element, method="c14n", exclusive=True)
    signature_value.text = base64.b64encode(key.sign(signed_info, padding.PKCS1v15(), signature_hash)).decode()
    if time_stamper is not None:
        add_signature_time_stamp(signature, signature_value, time_stamper)
    return etree.tostring(signature, xml_declaration=True, encoding="UTF-8")


def add_signature_time_stamp(signature, signature_value, time_stamper):
    stamped = hashlib.sha256(etree.tostring(signature_value, method="c14n", exclusive=True)).digest()
    token = asyncio.run(time_stamper.async_timestamp(stamped, "sha256"))
    [qualifying] = signature.findall(f"{ds_tag('Object')}/{xades_tag('QualifyingProperties')}")
    unsigned = etree.SubElement(etree.SubElement(qualifying, xades_tag("UnsignedProperties")),
                                xades_tag("UnsignedSignatureProperties"))
    time_stamp = etree.SubElement(unsigned, xades_tag("SignatureTimeStamp"))
    etree.SubElement(time_stamp, ds_tag("CanonicalizationMethod"), Algorithm=EXCLUSIVE_C14N)
    etree.SubElement(time_stamp, xades_tag("EncapsulatedTimeStamp")).text = base64.b64encode(token.dump()).decode()


def add_reference(signed_info, uri, canonicalization, digest_method, **attributes):
    reference = etree.SubElement(signed_info, ds_tag("Reference"), URI=uri, **attributes)
    transforms = etree.SubElement(reference, ds_tag("Transforms"))
    etree.SubElement(transforms, ds_tag("Transform"), Algorithm=canonicalization)
    etree.SubElement(reference, ds_tag("DigestMethod"), Algorithm=digest_method)
    return etree.SubElement(reference, ds_tag("DigestValue"))


def add_qualifying_properties(signature, qualifying_id, properties_id, signed_at, certificate_der, data_reference_uri):
    holder = etree.SubElement(signature, ds_tag("Object"), Id=qualifying_id)
    qualifying = etree.SubElement(holder, xades_tag("QualifyingProperties"), nsmap={"xades": XADES},
                                  Target="#" + signature.get("Id"))
    signed_properties = etree.SubElement(qualifying, xades_tag("SignedProperties"), Id=properties_id)
    signature_properties = etree.SubElement(signed_properties, xades_tag("SignedSignatureProperties"))
    etree.SubElement(signature_properties, xades_tag("SigningTime")).text = signed_at
    certificate = etree.SubElement(etree.SubElement(signature_properties, xades_tag("SigningCertificateV2")), xades_tag("Cert"))
    certificate_digest = etree.SubElement(certificate, xades_tag("CertDigest"))
    etree.SubElement(certificate_digest, ds_tag("DigestMethod"), Algorithm=ALGORITHMS["sha256"][1])
    etree.SubElement(certificate_digest, ds_tag("DigestValue")).text = base64.b64encode(
        hashlib.sha256(certificate_der).digest()).decode()
    data_format = etree.SubElement(etree.SubElement(signed_properties, xades_tag("SignedDataObjectProperties")),
                                   xades_tag("DataObjectFormat"), ObjectReference=data_reference_uri)
    etree.SubElement(data_format, xades_tag("MimeType")).text = "text/xml"
    return signed_properties


def main():
    source, target, key_path, cert_path = sys.argv[1:5]
    algorithm = "sha1" if "--sha1" in sys.argv else "sha256"
    values = dict(arg.split("=", 1) for arg in sys.argv[5:] if "=" in arg)
    key = serialization.load_pem_private_key(open(key_path, "rb").read(), None)
    cert = x509.load_pem_x509_certificate(open(cert_path, "rb").read())
    with zipfile.ZipFile(source) as source_archive, zipfile.ZipFile(target, "w") as signed_archive:
        for info in source_archive.infolist():
            data = source_archive.read(info.filename)
            if info.filename == "form.fo":
                data = sign_form(data, key, cert, algorithm, values)
            signed_archive.writestr(info, data, compress_type=info.compress_type)


if __name__ == "__main__":
    main()
