import hashlib
import os
import uuid

CHUNK = 64 * 1024
TRANSFER_TIMEOUT = 10
HEX_CHARS = "0123456789abcdef"


class AttachmentError(ValueError):
    pass


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while True:
            chunk = file.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def file_meta(path):
    return {
        "name": os.path.basename(path),
        "size": os.path.getsize(path),
        "sha256": sha256_file(path),
    }


def validate_metas(value):
    if not isinstance(value, list):
        raise AttachmentError("attachments must be a list")

    result = []
    for item in value:
        if not isinstance(item, dict):
            raise AttachmentError("each attachment must be an object")

        name = item.get("name")
        size = item.get("size")
        digest = item.get("sha256")

        if not isinstance(name, str) or name in ("", ".", ".."):
            raise AttachmentError("invalid attachment name")
        if "/" in name or "\\" in name:
            raise AttachmentError("attachment name cannot contain a path")
        if type(size) is not int or size < 0:
            raise AttachmentError("attachment size must be a non-negative integer")
        if not isinstance(digest, str) or len(digest) != 64:
            raise AttachmentError("attachment sha256 must contain 64 lowercase hex characters")
        if any(char not in HEX_CHARS for char in digest):
            raise AttachmentError("attachment sha256 must contain 64 lowercase hex characters")

        result.append({"name": name, "size": size, "sha256": digest})

    return result


def send_file(sock, path):
    old_timeout = sock.gettimeout()
    sock.settimeout(TRANSFER_TIMEOUT)
    try:
        with open(path, "rb") as file:
            while True:
                chunk = file.read(CHUNK)
                if not chunk:
                    break
                sock.sendall(chunk)
    finally:
        sock.settimeout(old_timeout)


def send_files(sock, paths):
    for path in paths:
        send_file(sock, path)


def recv_file(sock, size, temp_path):
    old_timeout = sock.gettimeout()
    sock.settimeout(TRANSFER_TIMEOUT)
    digest = hashlib.sha256()
    remaining = size

    try:
        with open(temp_path, "wb") as file:
            while remaining > 0:
                chunk = sock.recv(min(CHUNK, remaining))
                if not chunk:
                    raise ConnectionError("connection closed during file transfer")
                file.write(chunk)
                digest.update(chunk)
                remaining -= len(chunk)
    finally:
        sock.settimeout(old_timeout)

    return digest.hexdigest()


def recv_files(sock, metas, folder):
    metas = validate_metas(metas)
    os.makedirs(folder, exist_ok=True)

    paths = []
    bad = []

    try:
        for index, meta in enumerate(metas):
            path = os.path.join(folder, uuid.uuid4().hex + ".part")
            paths.append(path)
            digest = recv_file(sock, meta["size"], path)
            if digest != meta["sha256"]:
                bad.append(index)
    except Exception:
        remove_files(paths)
        raise

    return paths, bad


def recv_attachments(sock, metas, temp_dir):
    metas = validate_metas(metas)
    paths, bad = recv_files(sock, metas, temp_dir)
    if bad:
        names = ", ".join(metas[index]["name"] for index in bad)
        return False, paths, "Attachment hash mismatch: " + names
    return True, paths, None


def remove_files(paths):
    for path in paths:
        if os.path.exists(path):
            os.remove(path)
