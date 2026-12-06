"""iDrop's own HTTPS certificates, made with plain Python (no extra libraries).

Each computer creates, once:
  * a small certificate authority ("iDrop on <computer>"), RSA-2048, valid 10 years. Its name constraints
    only allow home-network names (192.168.x.x, 10.x, 172.16-31.x, *.local, the computer's own name), so even
    if someone stole it, it could never be used to impersonate a real website.
  * a server certificate signed by it for this computer's addresses, valid 397 days, renewed automatically
    when it's close to expiring or the Wi-Fi address changes.
People can install the authority on their phones once to remove the browser's "not private" warning.
Checked against OpenSSL in tests/test_tlscert.py.
"""
import datetime
import hashlib
import ipaddress
import os
import secrets
import socket
import ssl
import time

# ------------------------------------------------------------------ DER (ASN.1) building blocks
def _len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag, body):
    return bytes([tag]) + _len(len(body)) + body


def _int(v):
    b = v.to_bytes(max(1, (v.bit_length() + 8) // 8), "big")   # keeps a leading 0 so it's never negative
    return _tlv(0x02, b)


def _seq(*parts):
    return _tlv(0x30, b"".join(parts))


def _set(*parts):
    return _tlv(0x31, b"".join(parts))


def _oid(dotted):
    nums = [int(x) for x in dotted.split(".")]
    out = bytearray([40 * nums[0] + nums[1]])
    for n in nums[2:]:
        chunk = [n & 0x7F]
        n >>= 7
        while n:
            chunk.insert(0, 0x80 | (n & 0x7F))
            n >>= 7
        out += bytes(chunk)
    return _tlv(0x06, bytes(out))


def _null():
    return b"\x05\x00"


def _octets(b):
    return _tlv(0x04, b)


def _bits(b, unused=0):
    return _tlv(0x03, bytes([unused]) + b)


def _utf8(s):
    return _tlv(0x0C, s.encode("utf-8"))


def _time(t):
    s = t.strftime("%y%m%d%H%M%SZ") if t.year < 2050 else t.strftime("%Y%m%d%H%M%SZ")
    return _tlv(0x17 if t.year < 2050 else 0x18, s.encode())


def _explicit(n, body):
    return _tlv(0xA0 | n, body)


def _bool_true():
    return b"\x01\x01\xff"


# ------------------------------------------------------------------ RSA
_SMALL_PRIMES = [p for p in range(3, 2000) if all(p % q for q in range(2, int(p ** 0.5) + 1))]


def _is_probable_prime(n, rounds=40):
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        a = 2 + secrets.randbelow(n - 3)
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits, e):
    while True:
        c = secrets.randbits(bits) | (3 << (bits - 2)) | 1   # top two bits set: n is exactly 2*bits long
        if _is_probable_prime(c) and (c - 1) % e != 0:
            return c


def rsa_key(bits=2048):
    e = 65537
    while True:
        p, q = _prime(bits // 2, e), _prime(bits // 2, e)
        if p != q:
            break
    n, phi = p * q, (p - 1) * (q - 1)
    d = pow(e, -1, phi)
    return {"n": n, "e": e, "d": d, "p": p, "q": q}


def _sign(key, data):
    """RSASSA-PKCS1-v1_5 with SHA-256."""
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(data).digest()
    k = (key["n"].bit_length() + 7) // 8
    em = b"\x00\x01" + b"\xff" * (k - len(digest_info) - 3) + b"\x00" + digest_info
    return pow(int.from_bytes(em, "big"), key["d"], key["n"]).to_bytes(k, "big")


def _spki(key):
    return _seq(_seq(_oid("1.2.840.113549.1.1.1"), _null()), _bits(_seq(_int(key["n"]), _int(key["e"]))))


def _key_id(key):
    return hashlib.sha1(_seq(_int(key["n"]), _int(key["e"]))).digest()


def key_pem(key):
    p, q, d = key["p"], key["q"], key["d"]
    der = _seq(_int(0), _int(key["n"]), _int(key["e"]), _int(d), _int(p), _int(q),
               _int(d % (p - 1)), _int(d % (q - 1)), _int(pow(q, -1, p)))
    return _pem("RSA PRIVATE KEY", der)


def _pem(label, der):
    import base64
    b = base64.b64encode(der).decode()
    return f"-----BEGIN {label}-----\n" + "\n".join(b[i:i + 64] for i in range(0, len(b), 64)) + f"\n-----END {label}-----\n"


def _pem_to_der(pem):
    import base64
    return base64.b64decode("".join(l for l in pem.strip().splitlines() if not l.startswith("-----")))


def _key_from_pem(pem):
    """Read back a key written by key_pem (the 9 integers of a PKCS#1 RSAPrivateKey)."""
    der, i, vals = _pem_to_der(pem), 0, []

    def read_len(i):
        n = der[i]
        if n < 0x80:
            return n, i + 1
        k = n & 0x7F
        return int.from_bytes(der[i + 1:i + 1 + k], "big"), i + 1 + k
    _, i = read_len(1)                       # outer SEQUENCE
    while i < len(der):
        assert der[i] == 0x02
        n, i = read_len(i + 1)
        vals.append(int.from_bytes(der[i:i + n], "big"))
        i += n
    _, n, e, d, p, q = vals[:6]
    return {"n": n, "e": e, "d": d, "p": p, "q": q}


# ------------------------------------------------------------------ certificates
def _name(cn):
    return _seq(_set(_seq(_oid("2.5.4.10"), _utf8("iDrop"))), _set(_seq(_oid("2.5.4.3"), _utf8(cn[:64]))))


def _ext(oid, value, critical=False):
    return _seq(_oid(oid), *( [_bool_true()] if critical else []), _octets(value))


def _certificate(subject_key, issuer_key, subject, issuer, days, extensions):
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    alg = _seq(_oid("1.2.840.113549.1.1.11"), _null())
    tbs = _seq(_explicit(0, _int(2)), _int(int.from_bytes(secrets.token_bytes(16), "big") >> 1), alg,
               issuer, _seq(_time(now - datetime.timedelta(hours=1)), _time(now + datetime.timedelta(days=days))),
               subject, _spki(subject_key), _explicit(3, _seq(*extensions)))
    return _seq(tbs, alg, _bits(_sign(issuer_key, tbs)))


PRIVATE_NETS = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8"]


def make_ca(computer_name):
    """The computer's own little certificate authority, limited to home-network names."""
    key = rsa_key()
    name = _name(f"iDrop on {computer_name}")
    permitted = [_tlv(0x82, d.encode()) for d in _dns_names(computer_name, ca=True)]
    permitted += [_tlv(0x87, ipaddress.ip_network(n).network_address.packed + ipaddress.ip_network(n).netmask.packed)
                  for n in PRIVATE_NETS]
    exts = [
        _ext("2.5.29.19", _seq(_bool_true(), _int(0)), critical=True),            # CA, may only sign server certs
        _ext("2.5.29.15", _bits(b"\x06", 1), critical=True),                      # keyCertSign, cRLSign
        _ext("2.5.29.14", _octets(_key_id(key))),
        _ext("2.5.29.30", _seq(_tlv(0xA0, b"".join(_seq(p) for p in permitted))), critical=True),  # name constraints
    ]
    return key, _certificate(key, key, name, name, 3650, exts)


def make_server_cert(ca_key, ca_der, computer_name, ips, extra_dns=()):
    key = rsa_key()
    issuer = _issuer_of(ca_der)
    san = [_tlv(0x82, d.encode()) for d in list(_dns_names(computer_name)) + list(extra_dns)]
    san += [_tlv(0x87, ipaddress.ip_address(ip).packed) for ip in ips]
    exts = [
        _ext("2.5.29.19", _seq(), critical=True),                                 # not a CA
        _ext("2.5.29.15", _bits(b"\xa0", 5), critical=True),                      # digitalSignature, keyEncipherment
        _ext("2.5.29.37", _seq(_oid("1.3.6.1.5.5.7.3.1"))),                       # TLS server
        _ext("2.5.29.17", _seq(*san)),                                            # the names and addresses it's for
        _ext("2.5.29.14", _octets(_key_id(key))),
        _ext("2.5.29.35", _seq(_tlv(0x80, _key_id(ca_key)))),
    ]
    return key, _certificate(key, ca_key, _name(f"iDrop {computer_name}"), issuer, 397, exts)


def _issuer_of(cert_der):
    """The subject name inside a certificate (used as the issuer of certificates it signs)."""
    def read(i):
        tag, n = cert_der[i], cert_der[i + 1]
        j = i + 2
        if n & 0x80:
            k = n & 0x7F
            n, j = int.from_bytes(cert_der[j:j + k], "big"), j + k
        return tag, j, j + n
    _, i, _ = read(0)            # Certificate
    _, i, _ = read(i)            # TBSCertificate
    fields = []
    while len(fields) < 6:
        tag, start, end = read(i)
        fields.append(cert_der[i:end])
        i = end
    return fields[5]             # [0]version, serial, alg, issuer, validity, subject


def _dns_names(computer_name, ca=False):
    host = "".join(c for c in computer_name.lower() if c.isalnum() or c == "-").strip("-") or "idrop"
    return ["localhost", "local", host] if ca else ["localhost", host, host + ".local"]


def local_ips():
    """This computer's private IPv4 addresses (the ones phones on the Wi-Fi can reach)."""
    found = {"127.0.0.1"}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        found.add(s.getsockname()[0])
    except OSError:
        pass
    finally:
        s.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in found if any(ipaddress.ip_address(ip) in ipaddress.ip_network(n) for n in PRIVATE_NETS))


# ------------------------------------------------------------------ files and the SSL context
def _cert_info(path):
    """(not_after_epoch, set_of_SAN_strings) of a PEM certificate, via Python's own decoder."""
    d = ssl._ssl._test_decode_cert(path)   # noqa: SLF001 - stable for decades, used by the stdlib's tests
    return ssl.cert_time_to_seconds(d["notAfter"]), {v for _, v in d.get("subjectAltName", ())}


def ensure(folder, computer_name):
    """Create (first run) or renew iDrop's certificates in `folder`. Returns (cert_chain_pem, key_pem, ca_pem)."""
    os.makedirs(folder, exist_ok=True)
    ca_crt, ca_key = os.path.join(folder, "idrop-ca.crt"), os.path.join(folder, "idrop-ca.key")
    srv_crt, srv_key = os.path.join(folder, "server.crt"), os.path.join(folder, "server.key")
    if not (os.path.exists(ca_crt) and os.path.exists(ca_key)):
        key, der = make_ca(computer_name)
        _write(ca_key, key_pem(key), private=True)
        _write(ca_crt, _pem("CERTIFICATE", der))
        for f in (srv_crt, srv_key):
            if os.path.exists(f):
                os.remove(f)
    ips = local_ips()
    renew = True
    if os.path.exists(srv_crt) and os.path.exists(srv_key):
        try:
            not_after, names = _cert_info(srv_crt)
            renew = not_after - time.time() < 30 * 86400 or not set(ips) <= names
        except (ValueError, OSError, ssl.SSLError):
            renew = True
    if renew:
        with open(ca_key) as f:
            ca = _key_from_pem(f.read())
        with open(ca_crt) as f:
            ca_der = _pem_to_der(f.read())
        key, der = make_server_cert(ca, ca_der, computer_name, ips)
        _write(srv_key, key_pem(key), private=True)
        with open(ca_crt) as f:
            _write(srv_crt, _pem("CERTIFICATE", der) + f.read())   # chain: server, then the iDrop authority
    return srv_crt, srv_key, ca_crt


def _write(path, text, private=False):
    tmp = path + ".tmp"
    with open(tmp, "w", newline="\n") as f:   # same bytes on every system (no \r\n on Windows)
        f.write(text)
    if private:
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def server_context(cert, key):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx
