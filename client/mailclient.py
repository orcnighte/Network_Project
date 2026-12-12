import os
import socket
import uuid

from common import transfer
from common.protocol import recv_message, send_message


class ClientError(Exception):
    pass


class MailClient:
    def __init__(self, host, port=2525, timeout=60, download_dir="downloads"):
        self.host = host
        self.port = int(port)
        self.timeout = timeout
        self.download_dir = download_dir
        self.sock = None
        self.credentials = None
        self.logged_in = False
        self.last_msg_id = None
        self.pending_send = None

    def connect(self):
        self.close()
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        self.logged_in = False

    def request(self, message):
        if self.sock is None:
            raise ClientError("Not connected")
        try:
            send_message(self.sock, message)
            return recv_message(self.sock)
        except (OSError, ValueError) as exc:
            self.close()
            raise ClientError(f"Connection problem ({exc!r}); connection closed") from None

    def ensure_login(self):
        if self.sock is not None and self.logged_in:
            return
        if self.credentials is None:
            raise ClientError("Not logged in")
        response = self.login(*self.credentials)
        if response["code"] != 200:
            raise ClientError("Login on new connection failed")

    def register(self, user, password):
        self.connect()
        self.credentials = None
        return self.request({"type": "REGISTER", "user": user, "password": password})

    def login(self, user, password):
        self.connect()
        response = self.request({"type": "LOGIN", "user": user, "password": password})
        self.logged_in = response["code"] == 200
        self.credentials = (user, password) if self.logged_in else None
        return response

    def send(self, to, subject="", body="", files=(), msg_id=None):
        self.ensure_login()
        files = tuple(files)
        msg_id = msg_id or str(uuid.uuid4())
        self.last_msg_id = msg_id

        message = {
            "type": "SEND",
            "msg_id": msg_id,
            "to": to,
            "subject": subject,
            "body": body,
            "attachments": [transfer.file_meta(path) for path in files],
        }

        try:
            response = self.request(message)
            if response["code"] == 202:
                transfer.send_files(self.sock, files)
                response = recv_message(self.sock)
        except (ClientError, OSError, ValueError) as exc:
            self.close()
            response = {
                "type": "SEND",
                "code": 451,
                "msg_id": msg_id,
                "message": f"Temporary connection or upload problem: {exc!r}",
            }

        response.setdefault("msg_id", msg_id)
        if response["code"] == 451:
            self.pending_send = {
                "to": to,
                "subject": subject,
                "body": body,
                "files": files,
                "msg_id": msg_id,
            }
        else:
            self.pending_send = None
            self.last_msg_id = None
        return response

    def resend(self):
        if self.pending_send is None:
            raise ClientError("There is no failed email to resend")
        request = self.pending_send.copy()
        return self.send(**request)

    def list(self):
        self.ensure_login()
        return self.request({"type": "LIST"})

    def fetch(self, msg_id):
        self.ensure_login()
        if not isinstance(msg_id, str) or not msg_id or os.path.basename(msg_id) != msg_id:
            raise ClientError("Invalid message id")

        response = self.request({"type": "FETCH", "msg_id": msg_id})
        if response["code"] != 200:
            return response, [], []

        mail = response.get("mail", {})
        metas = mail.get("attachments", [])
        if not metas:
            return response, [], []

        folder = os.path.join(self.download_dir, msg_id)
        try:
            paths, bad = transfer.recv_files(self.sock, metas, folder)
        except (OSError, ValueError) as exc:
            self.close()
            return response, [], [f"Download failed ({exc!r}); try FETCH again"]

        saved = []
        errors = []
        for index, (path, meta) in enumerate(zip(paths, metas)):
            if index in bad:
                os.remove(path)
                errors.append(f"{meta['name']}: SHA-256 mismatch, file discarded")
            else:
                target = os.path.join(folder, meta["name"])
                if os.path.exists(target):
                    name, extension = os.path.splitext(meta["name"])
                    target = os.path.join(folder, f"{name}_{index + 1}{extension}")
                os.replace(path, target)
                saved.append(target)
        return response, saved, errors

    def delete(self, msg_id):
        self.ensure_login()
        return self.request({"type": "DELETE", "msg_id": msg_id})

    def quit(self):
        response = {"type": "QUIT", "code": 200}
        if self.sock is not None:
            try:
                response = self.request({"type": "QUIT"})
            except ClientError:
                pass
        self.close()
        self.credentials = None
        return response
