import json
import struct

MAX_PAYLOAD = 1_048_576


class FrameLengthError(ValueError):
    pass


class InvalidJSONError(ValueError):
    pass


def recv_exact(sock, count):
    data = bytearray()
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ConnectionError("Connection closed")
        data.extend(chunk)
    return bytes(data)


def recv_message(sock):
    length = struct.unpack("!I", recv_exact(sock, 4))[0]
    if not 0 < length <= MAX_PAYLOAD:
        raise FrameLengthError(f"Invalid frame length {length}")
    payload = recv_exact(sock, length)
    try:
        message = json.loads(payload.decode("utf-8"))
    except ValueError:
        raise InvalidJSONError("Invalid JSON") from None
    if not isinstance(message, dict):
        raise InvalidJSONError("Expected a JSON object")
    return message


def encode_message(message):
    payload = json.dumps(message, ensure_ascii=False, separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
    if not 0 < len(payload) <= MAX_PAYLOAD:
        raise ValueError("Invalid frame length")
    return struct.pack("!I", len(payload)) + payload


def send_message(sock, message):
    sock.sendall(encode_message(message))
