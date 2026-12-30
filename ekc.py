"""Reads key containers (.ekc) made by KFDtool and kfdekc: XML, encrypted with a password, compressed.

The file is a 4 byte length and gzip. Inside, an XML document says how to turn the password into a key (PBKDF2 with SHA-512) and
carries the key list as XML Encryption, AES-256 in CBC mode. Written from KFDtool's published source and checked against files
made by DVMProject/pyekc.
"""
import base64, hashlib, struct, zlib
import xml.etree.ElementTree as ET

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MOST = 8_000_000  # bytes, unpacked. Thousands of keys fit in a tenth of that
KINDS = {0x84: "aes256", 0x81: "des", 0x9F: "des", 0xAA: "adp"}
KEKS = 61440  # storage location numbers from here on hold keys that only protect other keys


class Unreadable(Exception):
    pass


def parse(text):
    if b"<!DOCTYPE" in text or b"<!ENTITY" in text:  # never in a real one, and a way to blow up a small file
        raise Unreadable("That is not a key container.")
    root = ET.fromstring(text)
    for e in root.iter():
        e.tag = e.tag.rsplit("}", 1)[-1]
    return root


def unpack(raw):
    try:
        z = zlib.decompressobj(31)
        text = z.decompress(raw[4:], MOST)
        if z.unconsumed_tail or struct.unpack_from("<I", raw)[0] != len(text):
            raise ValueError
        root = parse(text)
        if root.tag != "OuterContainer":
            raise ValueError
        return root
    except (zlib.error, struct.error, ET.ParseError, ValueError):
        raise Unreadable("That is not a key container, or the file is damaged.")


def read(raw, password):
    """The keys as dicts: name, kid, alg, key (hex), kek."""
    outer = unpack(raw)
    how = outer.find("KeyDerivation")
    get = lambda tag: (how.findtext(tag) or "").strip() if how is not None else ""
    if outer.get("version", "").split(".")[0] != "1" or get("DerivationAlgorithm") != "PBKDF2" or get("HashAlgorithm") != "SHA512" or get("KeyLength") != "32":
        raise Unreadable("This key container is of a newer or unknown kind.")
    method = next((e.get("Algorithm", "") for e in outer.iter("EncryptionMethod")), "")
    if not method.endswith("#aes256-cbc"):
        raise Unreadable("This key container is of a newer or unknown kind.")
    try:
        salt, turns = base64.b64decode(get("Salt")), int(get("IterationCount"))
        data = base64.b64decode(next(outer.iter("CipherValue")).text)
        if not 1 <= turns <= 5_000_000 or len(data) < 32 or len(data) % 16:
            raise ValueError
    except (ValueError, TypeError, StopIteration):
        raise Unreadable("That is not a key container, or the file is damaged.")
    secret = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, turns, 32)
    d = Cipher(algorithms.AES(secret), modes.CBC(data[:16])).decryptor()
    text = d.update(data[16:]) + d.finalize()
    try:
        if not 1 <= text[-1] <= 16:
            raise ValueError
        inner = parse(text[:-text[-1]])
        if inner.tag != "InnerContainer":
            raise ValueError
    except (ET.ParseError, ValueError, Unreadable):
        raise Unreadable("Wrong password, or the file is damaged.")
    if inner.get("version", "").split(".")[0] not in ("1", "2"):
        raise Unreadable("This key container is of a newer or unknown kind.")
    out = []
    for group in inner:
        if group.tag in ("Groups",) or not len(group):
            continue
        for e in group:
            v = lambda tag: (e.findtext(tag) or "").strip()
            if e.find("Key") is None or e.find("AlgorithmId") is None:
                continue
            num = lambda tag: int(v(tag)) if v(tag).isdigit() and len(v(tag)) < 9 else -1
            kek = group.tag != "Keys" or v("KeyTypeKek") == "true" or v("KeyTypeTek") != "true" and num("Sln") >= KEKS
            out.append({"name": v("Name"), "kid": num("KeyId"), "alg": num("AlgorithmId"), "key": v("Key"), "kek": kek})
    return out
