import logging
import socket

from common import transfer
from common.protocol import recv_message, send_message
from mailserver import attachments
from mailserver.resolver import PermDNSError, TempDNSError

log = logging.getLogger("mailserver.relay")

RELAY_TIMEOUT = 10


def deliver_remote(session, mail, domain):
    server = session.server
    msg_id = mail["msg_id"]
    if server.resolver is None:
        session.reply("SEND", 451, "No name server configured", msg_id=msg_id)
        return True
    try:
        ip = server.resolver.resolve_mail_host(domain)
    except PermDNSError as exc:
        session.reply("SEND", 550, str(exc), msg_id=msg_id)
        return True
    except TempDNSError as exc:
        session.reply("SEND", 451, str(exc), msg_id=msg_id)
        return True

    paths = attachments.receive(session, "SEND", mail)
    if paths is None:
        return True
    try:
        code, message = relay_mail(mail, paths, ip, server.config.relay_port, server.domain)
    finally:
        transfer.remove_files(paths)
    if code == 250:
        session.reply("SEND", 200, msg_id=msg_id)
    else:
        session.reply("SEND", code, message, msg_id=msg_id)
    return True


def relay_mail(mail, paths, ip, port, my_domain):
    log.info("relaying %s to %s via %s:%s", mail["msg_id"], mail["to"], ip, port)
    try:
        sock = socket.create_connection((ip, port), timeout=RELAY_TIMEOUT)
    except OSError as exc:
        return 451, f"Destination server {ip} unreachable: {exc!r}"
    with sock:
        try:
            send_message(sock, {"type": "HELLO", "domain": my_domain})
            response = recv_message(sock)
            if response.get("code") != 200:
                return 451, f"Destination rejected HELLO: {response.get('message')}"
            send_message(sock, {"type": "RELAY", **{k: mail[k] for k in (
                "msg_id", "from", "to", "subject", "body", "attachments")}})
            response = recv_message(sock)
            if response.get("code") == 202:
                transfer.send_files(sock, paths)
                response = recv_message(sock)
        except socket.timeout:
            return 451, f"Destination server did not answer within {RELAY_TIMEOUT}s"
        except (OSError, ValueError) as exc:
            return 451, f"Connection to destination lost before reply: {exc!r}"
        try:
            send_message(sock, {"type": "QUIT"})
        except OSError:
            pass
    code = response.get("code")
    log.info("relay result for %s: %s", mail["msg_id"], code)
    if code == 250:
        return 250, None
    if code in (400, 403, 409, 451, 550):
        return code, f"Destination server: {response.get('message', '')}"
    return 451, f"Unexpected reply from destination: {code}"
