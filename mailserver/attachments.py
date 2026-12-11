import logging
import os

from common import transfer
from mailserver.validation import CloseConnection, FieldError

log = logging.getLogger("mailserver.attachments")


def validate_list(value):
    try:
        return transfer.validate_metas(value)
    except transfer.AttachmentError as exc:
        raise FieldError(str(exc)) from None


def receive(session, type_, mail):
    metas = mail["attachments"]
    if not metas:
        return []
    msg_id = mail["msg_id"]
    session.reply(type_, 202, msg_id=msg_id)
    try:
        paths, bad = transfer.recv_files(session.sock, metas, session.storage.tmp_dir)
    except OSError as exc:
        raise CloseConnection(f"attachment transfer failed for {msg_id}: {exc!r}")
    if bad:
        transfer.remove_files(paths)
        names = ", ".join(metas[i]["name"] for i in bad)
        session.reply(type_, 451, "Attachment hash mismatch: " + names, msg_id=msg_id)
        return None
    log.info("received %d attachment(s) for %s", len(paths), msg_id)
    return paths


def send_for_fetch(session, mail, paths):
    for path, meta in zip(paths, mail["attachments"]):
        if not os.path.exists(path) or os.path.getsize(path) != meta["size"]:
            raise CloseConnection(f"stored attachment missing for {mail['msg_id']}")
    try:
        transfer.send_files(session.sock, paths)
    except OSError as exc:
        raise CloseConnection(f"download failed for {mail['msg_id']}: {exc!r}")
