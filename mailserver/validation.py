import uuid


class FieldError(Exception):
    pass


class CloseConnection(Exception):
    pass


def require_str(msg, field, allow_empty=True):
    value = msg.get(field)
    if not isinstance(value, str):
        raise FieldError(f"Field '{field}' must be a string")
    if not allow_empty and not value:
        raise FieldError(f"Field '{field}' must not be empty")
    return value


def require_msg_id(msg):
    value = require_str(msg, "msg_id", allow_empty=False)
    try:
        uuid.UUID(value)
    except ValueError:
        raise FieldError("Field 'msg_id' must be a UUID") from None
    return value


def valid_username(name):
    return 0 < len(name) <= 64 and "@" not in name and not any(c.isspace() for c in name)


def require_username(msg):
    value = require_str(msg, "user", allow_empty=False)
    if not valid_username(value):
        raise FieldError("Field 'user' is not a valid user name")
    return value


def require_address(msg, field):
    value = require_str(msg, field, allow_empty=False)
    if value.count("@") == 1:
        user, domain = value.split("@")
        domain = domain.rstrip(".").lower()
        if valid_username(user) and domain and not any(c.isspace() for c in domain):
            return user, domain
    raise FieldError(f"Field '{field}' is not a valid address")
