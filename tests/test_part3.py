import hashlib
import os
import shutil
import tempfile
import threading
import time
import unittest
import uuid

from client.mailclient import MailClient
from common.protocol import recv_message, send_message
from mailserver.server import Config, MailServer
from tests.helpers import connect, register, rpc


class AttachmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix="minimail-phase2-")
        cls.data_dir = os.path.join(cls.root, "server-data")
        cls.server = MailServer(Config("a.test", cls.data_dir, host="127.0.0.1", port=0))
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.host, cls.port = cls.server.address[:2]
        cls.temp_dir = cls.server.storage.tmp_dir
        alice_response = register(cls.server, "alice", "alice-password")
        bob_response = register(cls.server, "bob", "bob-password")
        if alice_response["code"] != 200 or bob_response["code"] != 200:
            raise AssertionError((alice_response, bob_response))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server_thread.join(timeout=2)
        shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="minimail-client-")

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def login_socket(self, user="alice", password="alice-password"):
        sock = connect(self.server)
        response = rpc(sock, {"type": "LOGIN", "user": user, "password": password})
        self.assertEqual(response["code"], 200, response)
        return sock

    def test_one_mib_and_empty_attachment(self):
        large_path = os.path.join(self.work_dir, "large.bin")
        empty_path = os.path.join(self.work_dir, "empty.bin")
        large_data = os.urandom(1024 * 1024)
        with open(large_path, "wb") as file:
            file.write(large_data)
        with open(empty_path, "wb") as file:
            file.write(b"")

        alice = MailClient(self.host, self.port, download_dir=os.path.join(self.work_dir, "alice-downloads"))
        bob = MailClient(self.host, self.port, download_dir=os.path.join(self.work_dir, "bob-downloads"))
        try:
            self.assertEqual(alice.login("alice", "alice-password")["code"], 200)
            self.assertEqual(bob.login("bob", "bob-password")["code"], 200)

            sent = alice.send("bob@a.test", "attachment test", "two files", [large_path, empty_path])
            self.assertEqual(sent["code"], 200, sent)
            msg_id = sent["msg_id"]

            fetched, saved, errors = bob.fetch(msg_id)
            self.assertEqual(fetched["code"], 200, fetched)
            self.assertEqual(errors, [])
            self.assertEqual(len(saved), 2)

            with open(saved[0], "rb") as file:
                self.assertEqual(file.read(), large_data)
            with open(saved[1], "rb") as file:
                self.assertEqual(file.read(), b"")
        finally:
            alice.quit()
            bob.quit()

    def test_wrong_hash_returns_451_and_connection_stays_open(self):
        sock = self.login_socket()
        msg_id = str(uuid.uuid4())
        payload = b"attachment with an incorrect digest"
        message = {
            "type": "SEND",
            "msg_id": msg_id,
            "to": "bob@a.test",
            "subject": "bad hash",
            "body": "test",
            "attachments": [{
                "name": "bad.bin",
                "size": len(payload),
                "sha256": "0" * 64,
            }],
        }
        try:
            accepted = rpc(sock, message)
            self.assertEqual(accepted["code"], 202, accepted)
            sock.sendall(payload)
            rejected = recv_message(sock)
            self.assertEqual(rejected["code"], 451, rejected)
            self.assertEqual(rejected.get("msg_id"), msg_id)

            listed = rpc(sock, {"type": "LIST"})
            self.assertEqual(listed["code"], 200, listed)
            self.assertNotIn(msg_id, [item["msg_id"] for item in listed.get("messages", [])])
        finally:
            sock.close()

    def test_incomplete_upload_times_out_and_closes_connection(self):
        sock = self.login_socket()
        payload = b"x" * 100
        message = {
            "type": "SEND",
            "msg_id": str(uuid.uuid4()),
            "to": "bob@a.test",
            "subject": "incomplete upload",
            "body": "test",
            "attachments": [{
                "name": "partial.bin",
                "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }],
        }
        try:
            accepted = rpc(sock, message)
            self.assertEqual(accepted["code"], 202, accepted)
            sock.sendall(payload[:10])
            sock.settimeout(15)
            self.assertEqual(sock.recv(1), b"")
        finally:
            sock.close()

        self.assertEqual(os.listdir(self.temp_dir), [])

    def test_disconnect_mid_upload_removes_temporary_file(self):
        sock = self.login_socket()
        payload = b"y" * 4096
        message = {
            "type": "SEND",
            "msg_id": str(uuid.uuid4()),
            "to": "bob@a.test",
            "subject": "disconnect upload",
            "body": "test",
            "attachments": [{
                "name": "disconnect.bin",
                "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }],
        }
        accepted = rpc(sock, message)
        self.assertEqual(accepted["code"], 202, accepted)
        sock.sendall(payload[:20])

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not os.listdir(self.temp_dir):
            time.sleep(0.02)
        self.assertTrue(os.listdir(self.temp_dir))

        sock.close()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and os.listdir(self.temp_dir):
            time.sleep(0.02)
        self.assertEqual(os.listdir(self.temp_dir), [])

    def test_client_discards_download_with_wrong_hash(self):
        msg_id = str(uuid.uuid4())
        actual_data = b"stored bytes that do not match the advertised digest"
        source_path = os.path.join(self.work_dir, "corrupt-source.bin")
        with open(source_path, "wb") as file:
            file.write(actual_data)

        mail = {
            "msg_id": msg_id,
            "from": "alice@a.test",
            "to": "bob@a.test",
            "subject": "corrupt download",
            "body": "test",
            "attachments": [{
                "name": "corrupt.bin",
                "size": len(actual_data),
                "sha256": hashlib.sha256(b"different content").hexdigest(),
            }],
        }
        result = self.server.storage.store_mail("bob", mail, [source_path])
        self.assertEqual(result, "stored")

        bob = MailClient(self.host, self.port, download_dir=os.path.join(self.work_dir, "downloads"))
        try:
            self.assertEqual(bob.login("bob", "bob-password")["code"], 200)
            fetched, saved, errors = bob.fetch(msg_id)
            self.assertEqual(fetched["code"], 200, fetched)
            self.assertEqual(saved, [])
            self.assertEqual(len(errors), 1)
            self.assertIn("SHA-256 mismatch", errors[0])
            self.assertFalse(os.path.exists(os.path.join(bob.download_dir, msg_id, "corrupt.bin")))
        finally:
            bob.quit()


if __name__ == "__main__":
    unittest.main()
