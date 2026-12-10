import logging
import os
import shutil
import socket
import tempfile
import threading
import time
import uuid

from common.protocol import recv_message, send_message
from mailserver.server import Config, MailServer

logging.basicConfig(level=os.environ.get("TEST_LOG_LEVEL", "WARNING"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def start_mail(domain, host="127.0.0.1", port=0, data_dir=None, **kwargs):
    data_dir = data_dir or tempfile.mkdtemp(prefix=f"minimail-{domain}-")
    server = MailServer(Config(domain, data_dir, host, port, **kwargs))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def remove_dir(path):
    shutil.rmtree(path, ignore_errors=True)


def connect(server, timeout=15):
    host, port = server.address[:2]
    return socket.create_connection((host, port), timeout=timeout)


def rpc(sock, message):
    send_message(sock, message)
    return recv_message(sock)


def new_id():
    return str(uuid.uuid4())


def login(server, user, password):
    sock = connect(server)
    resp = rpc(sock, {"type": "LOGIN", "user": user, "password": password})
    assert resp["code"] == 200, resp
    return sock


def register(server, user, password):
    with connect(server) as sock:
        return rpc(sock, {"type": "REGISTER", "user": user, "password": password})


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def is_closed(sock, timeout=15):
    sock.settimeout(timeout)
    try:
        return sock.recv(1) == b""
    except ConnectionError:
        return True
