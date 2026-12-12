import logging
import os
import socket
import threading

from common.protocol import FrameLengthError, InvalidJSONError, recv_message, send_message
from mailserver import attachments
from mailserver import inbound, relay
from mailserver.resolver import Resolver
from mailserver.storage import CONFLICT, Storage
from mailserver.validation import (CloseConnection, FieldError, require_address,
                                   require_msg_id, require_str, require_username)

log = logging.getLogger("mailserver")

IDLE_TIMEOUT = 300

ALLOWED = {
    "new": {"REGISTER", "LOGIN", "HELLO", "QUIT"},
    "user": {"SEND", "LIST", "FETCH", "DELETE", "QUIT"},
    "server": {"RELAY", "QUIT"},
}
COMMANDS = ALLOWED["new"] | ALLOWED["user"] | ALLOWED["server"]


class Config:
    def __init__(self, domain, data_dir=None, host="0.0.0.0", port=2525,
                 name_server=None, name_server_port=53, relay_port=2525):
        self.domain = domain.lower()
        self.data_dir = data_dir or os.path.join("data", self.domain)
        self.host = host
        self.port = int(port)
        self.name_server = name_server
        self.name_server_port = int(name_server_port)
        self.relay_port = int(relay_port)

    @classmethod
    def from_env(cls):
        return cls(domain=os.environ["DOMAIN"],
                   data_dir=os.environ.get("DATA_DIR"),
                   host=os.environ.get("LISTEN_HOST", "0.0.0.0"),
                   port=os.environ.get("LISTEN_PORT", 2525),
                   name_server=os.environ.get("NAME_SERVER"),
                   name_server_port=os.environ.get("NAME_SERVER_PORT", 53),
                   relay_port=os.environ.get("RELAY_PORT", 2525))


class MailServer:
    def __init__(self, config):
        self.config = config
        self.domain = config.domain
        os.makedirs(config.data_dir, exist_ok=True)
        self.storage = Storage(config.data_dir)
        self.resolver = None
        if config.name_server:
            self.resolver = Resolver(config.name_server, config.name_server_port)
        self.listener = socket.create_server((config.host, config.port))
        self.address = self.listener.getsockname()
        self.running = True

    def serve_forever(self):
        log.info("[%s] listening on %s:%s", self.domain, *self.address[:2])
        while self.running:
            try:
                conn, addr = self.listener.accept()
            except OSError:
                break
            threading.Thread(target=Session(self, conn, addr).run, daemon=True).start()

    def shutdown(self):
        self.running = False
        try:
            self.listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.listener.close()
        self.storage.close()


class Session:
    def __init__(self, server, sock, addr):
        self.server = server
        self.storage = server.storage
        self.sock = sock
        self.peer = f"{addr[0]}:{addr[1]}"
        self.state = "new"
        self.user = None
        self.peer_domain = None

    def run(self):
        log.info("[%s] connection from %s", self.server.domain, self.peer)
        self.sock.settimeout(IDLE_TIMEOUT)
        try:
            keep_open = True
            while keep_open:
                try:
                    msg = recv_message(self.sock)
                except FrameLengthError as exc:
                    self.reply("ERROR", 400, str(exc))
                    break
                except InvalidJSONError as exc:
                    self.reply("ERROR", 400, str(exc))
                    continue
                keep_open = self.dispatch(msg)
        except CloseConnection as exc:
            log.warning("[%s] %s closed: %s", self.server.domain, self.peer, exc)
        except OSError as exc:
            log.info("[%s] %s disconnected: %s", self.server.domain, self.peer, exc)
        except Exception:
            log.exception("[%s] %s unexpected error", self.server.domain, self.peer)
        finally:
            self.sock.close()

    def reply(self, type_, code, message=None, **extra):
        response = {"type": type_, "code": code, **extra}
        if message is not None:
            response["message"] = message
        log.info("[%s] %s %s %s -> %s %s", self.server.domain, self.peer,
                 self.user or self.peer_domain or "-", type_, code, message or "")
        send_message(self.sock, response)

    def dispatch(self, msg):
        type_ = msg.get("type")
        if not isinstance(type_, str) or type_ not in COMMANDS:
            self.reply("ERROR", 400, "Unknown command")
            return True
        if type_ not in ALLOWED[self.state]:
            self.reply(type_, 403, "Command not allowed in current state")
            return True
        try:
            return getattr(self, "handle_" + type_.lower())(msg)
        except FieldError as exc:
            extra = {}
            if type_ in ("SEND", "RELAY") and isinstance(msg.get("msg_id"), str):
                extra["msg_id"] = msg["msg_id"]
            self.reply(type_, 400, str(exc), **extra)
            return True

    def store(self, owner, mail, paths):
        try:
            result = self.storage.store_mail(owner, mail, paths)
        except Exception as exc:
            log.exception("[%s] storage error for %s", self.server.domain, mail["msg_id"])
            return 451, f"Storage error: {exc}"
        if result == CONFLICT:
            return 409, "msg_id already used with different content"
        return None, None

    def handle_register(self, msg):
        user = require_username(msg)
        password = require_str(msg, "password", allow_empty=False)
        if self.storage.register(user, password):
            self.reply("REGISTER", 200)
        else:
            self.reply("REGISTER", 409, "User already exists")
        return True

    def handle_login(self, msg):
        user = require_str(msg, "user", allow_empty=False)
        password = require_str(msg, "password", allow_empty=False)
        if not self.storage.check_password(user, password):
            self.reply("LOGIN", 401, "Invalid credentials")
            return True
        self.user = user
        self.state = "user"
        self.reply("LOGIN", 200)
        return True

    def handle_quit(self, msg):
        self.reply("QUIT", 200)
        return False

    def handle_send(self, msg):
        msg_id = require_msg_id(msg)
        to_user, to_domain = require_address(msg, "to")
        mail = {
            "msg_id": msg_id,
            "from": f"{self.user}@{self.server.domain}",
            "to": f"{to_user}@{to_domain}",
            "subject": require_str(msg, "subject"),
            "body": require_str(msg, "body"),
            "attachments": attachments.validate_list(msg.get("attachments")),
        }
        if to_domain != self.server.domain:
            return relay.deliver_remote(self, mail, to_domain)
        if not self.storage.user_exists(to_user):
            self.reply("SEND", 550, "Recipient not found", msg_id=msg_id)
            return True
        paths = attachments.receive(self, "SEND", mail)
        if paths is None:
            return True
        code, message = self.store(to_user, mail, paths)
        self.reply("SEND", code or 200, message, msg_id=msg_id)
        return True

    def handle_list(self, msg):
        self.reply("LIST", 200, messages=self.storage.list_mails(self.user))
        return True

    def handle_fetch(self, msg):
        found = self.storage.fetch_mail(self.user, require_msg_id(msg))
        if found is None:
            self.reply("FETCH", 404, "Mail not found")
            return True
        mail, paths = found
        self.reply("FETCH", 200, mail=mail)
        attachments.send_for_fetch(self, mail, paths)
        return True

    def handle_delete(self, msg):
        if self.storage.delete_mail(self.user, require_msg_id(msg)):
            self.reply("DELETE", 200)
        else:
            self.reply("DELETE", 404, "Mail not found")
        return True

    def handle_hello(self, msg):
        return inbound.handle_hello(self, msg)

    def handle_relay(self, msg):
        return inbound.handle_relay(self, msg)


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    server = MailServer(Config.from_env())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
