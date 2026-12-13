from mailserver import attachments
from mailserver.validation import FieldError, require_address, require_msg_id, require_str


def handle_hello(session, msg):
    domain = require_str(msg, "domain", allow_empty=False).rstrip(".").lower()
    if not domain or any(c.isspace() for c in domain):
        raise FieldError("Field 'domain' is not a valid domain")
    session.peer_domain = domain
    session.state = "server"
    session.reply("HELLO", 200)
    return True


def handle_relay(session, msg):
    msg_id = require_msg_id(msg)
    from_user, from_domain = require_address(msg, "from")
    to_user, to_domain = require_address(msg, "to")
    mail = {
        "msg_id": msg_id,
        "from": f"{from_user}@{from_domain}",
        "to": f"{to_user}@{to_domain}",
        "subject": require_str(msg, "subject"),
        "body": require_str(msg, "body"),
        "attachments": attachments.validate_list(msg.get("attachments")),
    }
    if from_domain != session.peer_domain:
        session.reply("RELAY", 403, "Sender domain does not match HELLO", msg_id=msg_id)
        return True
    if to_domain != session.server.domain:
        session.reply("RELAY", 550, f"Domain {to_domain} is not served here", msg_id=msg_id)
        return True
    if not session.storage.user_exists(to_user):
        session.reply("RELAY", 550, "Recipient not found", msg_id=msg_id)
        return True
    paths = attachments.receive(session, "RELAY", mail)
    if paths is None:
        return True
    code, message = session.store(to_user, mail, paths)
    session.reply("RELAY", code or 250, message, msg_id=msg_id)
    return True
