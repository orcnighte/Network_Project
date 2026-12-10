import hashlib
import hmac
import json
import os
import secrets
import shutil
import sqlite3
import threading
import uuid

ITERATIONS = 200_000

STORED = "stored"
DUPLICATE = "duplicate"
CONFLICT = "conflict"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user TEXT PRIMARY KEY,
    salt BLOB NOT NULL,
    pw_hash BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS mails (
    msg_id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    attachments TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS delivered (
    msg_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL
);
"""


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)


def fingerprint(mail):
    content = [mail["from"], mail["to"], mail["subject"], mail["body"],
               [[a["name"], a["size"], a["sha256"]] for a in mail["attachments"]]]
    return hashlib.sha256(json.dumps(content).encode("utf-8")).hexdigest()


class Storage:
    def __init__(self, data_dir):
        self.files_dir = os.path.join(data_dir, "files")
        self.tmp_dir = os.path.join(data_dir, "tmp")
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        os.makedirs(self.files_dir, exist_ok=True)
        os.makedirs(self.tmp_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(os.path.join(data_dir, "minimail.db"),
                                   check_same_thread=False)
        self._db.executescript(SCHEMA)

    def close(self):
        with self._lock:
            self._db.close()

    def _folder(self, msg_id):
        return os.path.join(self.files_dir, str(uuid.UUID(msg_id)))

    def register(self, user, password):
        salt = secrets.token_bytes(16)
        pw_hash = hash_password(password, salt)
        with self._lock:
            try:
                self._db.execute("INSERT INTO users VALUES (?, ?, ?)", (user, salt, pw_hash))
                self._db.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def check_password(self, user, password):
        with self._lock:
            row = self._db.execute("SELECT salt, pw_hash FROM users WHERE user = ?",
                                   (user,)).fetchone()
        return row is not None and hmac.compare_digest(hash_password(password, row[0]), row[1])

    def user_exists(self, user):
        with self._lock:
            return self._db.execute("SELECT 1 FROM users WHERE user = ?",
                                    (user,)).fetchone() is not None

    def store_mail(self, owner, mail, paths=()):
        msg_id = mail["msg_id"]
        fp = fingerprint(mail)
        folder = self._folder(msg_id)
        with self._lock:
            try:
                row = self._db.execute("SELECT fingerprint FROM delivered WHERE msg_id = ?",
                                       (msg_id,)).fetchone()
                if row is not None:
                    return DUPLICATE if row[0] == fp else CONFLICT
                if paths:
                    os.makedirs(folder, exist_ok=True)
                for index, path in enumerate(paths):
                    os.replace(path, os.path.join(folder, str(index)))
                self._db.execute(
                    "INSERT INTO mails VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                    (msg_id, owner, mail["from"], mail["to"], mail["subject"], mail["body"],
                     json.dumps(mail["attachments"])))
                self._db.execute("INSERT INTO delivered VALUES (?, ?)", (msg_id, fp))
                self._db.commit()
                return STORED
            except Exception:
                self._db.rollback()
                shutil.rmtree(folder, ignore_errors=True)
                raise
            finally:
                for path in paths:
                    if os.path.exists(path):
                        os.remove(path)

    def list_mails(self, owner):
        with self._lock:
            rows = self._db.execute(
                "SELECT msg_id, sender, recipient, subject, is_read FROM mails"
                " WHERE owner = ? ORDER BY rowid", (owner,)).fetchall()
        return [{"msg_id": r[0], "from": r[1], "to": r[2], "subject": r[3], "read": bool(r[4])}
                for r in rows]

    def fetch_mail(self, owner, msg_id):
        with self._lock:
            row = self._db.execute(
                "SELECT sender, recipient, subject, body, attachments FROM mails"
                " WHERE owner = ? AND msg_id = ?", (owner, msg_id)).fetchone()
            if row is None:
                return None
            self._db.execute("UPDATE mails SET is_read = 1 WHERE msg_id = ?", (msg_id,))
            self._db.commit()
        attachments = json.loads(row[4])
        mail = {"msg_id": msg_id, "from": row[0], "to": row[1], "subject": row[2],
                "body": row[3], "attachments": attachments, "read": True}
        folder = self._folder(msg_id)
        paths = [os.path.join(folder, str(i)) for i in range(len(attachments))]
        return mail, paths

    def delete_mail(self, owner, msg_id):
        with self._lock:
            deleted = self._db.execute("DELETE FROM mails WHERE owner = ? AND msg_id = ?",
                                       (owner, msg_id)).rowcount > 0
            self._db.commit()
        if deleted:
            shutil.rmtree(self._folder(msg_id), ignore_errors=True)
        return deleted
