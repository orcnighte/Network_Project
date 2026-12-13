import socket
import struct

TYPE_A = 1
TYPE_MX = 15
CLASS_IN = 1

RCODE_OK = 0
RCODE_FORMERR = 1
RCODE_NXDOMAIN = 3
RCODE_NOTIMP = 4

HEADER = struct.Struct("!HHHHHH")


class DNSFormatError(ValueError):
    pass


def encode_name(name):
    out = b""
    for label in name.rstrip(".").split("."):
        raw = label.encode("ascii")
        if not 0 < len(raw) < 64:
            raise DNSFormatError(f"bad name {name!r}")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def decode_name(data, offset):
    labels = []
    end = None
    for _ in range(128):
        if offset >= len(data):
            raise DNSFormatError("name runs past end of message")
        length = data[offset]
        if length >= 0xC0:
            if offset + 1 >= len(data):
                raise DNSFormatError("truncated pointer")
            if end is None:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | data[offset + 1]
            continue
        if length == 0:
            return ".".join(labels).lower(), end if end is not None else offset + 1
        if length >= 64 or offset + 1 + length > len(data):
            raise DNSFormatError("bad label")
        labels.append(data[offset + 1:offset + 1 + length].decode("ascii", "replace"))
        offset += 1 + length
    raise DNSFormatError("name too long or compression loop")


def build_query(query_id, name, qtype):
    return (HEADER.pack(query_id, 0x0100, 1, 0, 0, 0) + encode_name(name)
            + struct.pack("!HH", qtype, CLASS_IN))


def parse_question(data):
    if len(data) < HEADER.size:
        raise DNSFormatError("message shorter than header")
    query_id, flags, qdcount = HEADER.unpack_from(data)[:3]
    if qdcount != 1:
        raise DNSFormatError("exactly one question is supported")
    name, offset = decode_name(data, HEADER.size)
    if offset + 4 > len(data):
        raise DNSFormatError("truncated question")
    qtype, qclass = struct.unpack_from("!HH", data, offset)
    return query_id, flags, name, qtype, qclass


def build_response(query_id, flags, name, qtype, qclass, rcode, answers):
    flags = 0x8000 | (flags & 0x7900) | 0x0400 | rcode
    out = HEADER.pack(query_id, flags, 1, len(answers), 0, 0)
    out += encode_name(name) + struct.pack("!HH", qtype, qclass)
    for ttl, value in answers:
        if qtype == TYPE_A:
            rdata = socket.inet_aton(value)
        else:
            rdata = struct.pack("!H", value[0]) + encode_name(value[1])
        out += encode_name(name) + struct.pack("!HHIH", qtype, CLASS_IN, ttl, len(rdata)) + rdata
    return out


def build_error(query_id, flags, rcode):
    return HEADER.pack(query_id, 0x8000 | (flags & 0x7900) | rcode, 0, 0, 0, 0)


def parse_response(data):
    if len(data) < HEADER.size:
        raise DNSFormatError("message shorter than header")
    query_id, flags, qdcount, ancount = HEADER.unpack_from(data)[:4]
    if not flags & 0x8000:
        raise DNSFormatError("not a response")
    offset = HEADER.size
    for _ in range(qdcount):
        offset = decode_name(data, offset)[1] + 4
    answers = []
    for _ in range(ancount):
        name, offset = decode_name(data, offset)
        if offset + 10 > len(data):
            raise DNSFormatError("truncated record")
        rtype, _, ttl, rdlength = struct.unpack_from("!HHIH", data, offset)
        offset += 10
        if offset + rdlength > len(data):
            raise DNSFormatError("truncated record data")
        if rtype == TYPE_A and rdlength == 4:
            answers.append((name, rtype, ttl, socket.inet_ntoa(data[offset:offset + 4])))
        elif rtype == TYPE_MX and rdlength > 2:
            preference = struct.unpack_from("!H", data, offset)[0]
            answers.append((name, rtype, ttl, (preference, decode_name(data, offset + 2)[0])))
        offset += rdlength
    return query_id, flags & 0xF, answers
