import os
import socket
import struct
import tempfile
import threading
import time
import unittest

from client.mailclient import MailClient
from common import dnswire
from common.protocol import recv_message, send_message
from mailserver.resolver import PermDNSError, Resolver, TempDNSError
from nameserver.server import NameServer
from tests.helpers import connect, login, new_id, register, remove_dir, rpc, start_mail

ZONE = """
a.test        MX 30 10 mail.a.test
mail.a.test   A  30 127.0.0.2
b.test        MX 30 10 mail.b.test
mail.b.test   A  30 127.0.0.3
short.test    MX 1  10 mail.short.test
mail.short.test A 1 127.0.0.9
nomx.test     A  30 127.0.0.8
broken.test   MX 30 10 mail.missing.test
down.test     MX 30 10 mail.down.test
mail.down.test A 30 127.0.0.7
"""


def free_port(host):
    with socket.socket() as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def start_ns(zone_dir):
    path = os.path.join(zone_dir, "zones.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(ZONE)
    ns = NameServer(path, "127.0.0.1", 0)
    threading.Thread(target=ns.serve_forever, daemon=True).start()
    return ns


class DNSTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ns = start_ns(self.dir)
        self.resolver = Resolver("127.0.0.1", self.ns.address[1], timeout=0.3)

    def tearDown(self):
        self.ns.shutdown()
        remove_dir(self.dir)

    def test_wire_format(self):
        q = dnswire.build_query(0x1234, "b.test", dnswire.TYPE_MX)
        self.assertEqual(q[:12], struct.pack("!HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0))
        resp, _ = self.ns.answer(q)
        qid, rcode, answers = dnswire.parse_response(resp)
        self.assertEqual((qid, rcode), (0x1234, 0))
        self.assertEqual(answers, [("b.test", dnswire.TYPE_MX, 30, (10, "mail.b.test"))])
        opt = b"\x00" + struct.pack("!HHIH", 41, 4096, 0, 0)
        q = bytearray(dnswire.build_query(7, "mail.b.test", dnswire.TYPE_A))
        q[10:12] = struct.pack("!H", 1)
        resp, _ = self.ns.answer(bytes(q) + opt)
        self.assertEqual(dnswire.parse_response(resp)[2][0][3], "127.0.0.3")

    def test_lookup_cache_and_errors(self):
        self.assertEqual(self.resolver.resolve_mail_host("b.test"), "127.0.0.3")
        self.assertEqual(self.resolver.resolve_mail_host("B.TEST."), "127.0.0.3")
        with self.assertRaises(PermDNSError):
            self.resolver.resolve_mail_host("nowhere.test")
        with self.assertRaises(PermDNSError):
            self.resolver.resolve_mail_host("nomx.test")
        with self.assertRaises(PermDNSError):
            self.resolver.resolve_mail_host("broken.test")
        self.assertEqual(self.resolver.resolve_mail_host("short.test"), "127.0.0.9")
        self.ns.shutdown()
        self.assertEqual(self.resolver.resolve_mail_host("b.test"), "127.0.0.3")
        time.sleep(1.2)
        start = time.monotonic()
        with self.assertRaises(TempDNSError):
            self.resolver.resolve_mail_host("short.test")
        elapsed = time.monotonic() - start
        self.assertGreaterEqual(elapsed, 4 * 0.3 * 0.9)


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ns = start_ns(self.dir)
        self.port = free_port("127.0.0.2")
        common = dict(port=self.port, name_server="127.0.0.1",
                      name_server_port=self.ns.address[1], relay_port=self.port)
        self.a = start_mail("a.test", host="127.0.0.2", **common)
        self.b = start_mail("b.test", host="127.0.0.3", **common)
        register(self.a, "alice", "alice-pass")
        register(self.b, "bob", "bob-pass")

    def tearDown(self):
        for s in (self.a, self.b):
            s.shutdown()
            remove_dir(s.config.data_dir)
        self.ns.shutdown()
        remove_dir(self.dir)

    def send(self, sock, to, subject="Hello", msg_id=None):
        return rpc(sock, {"type": "SEND", "msg_id": msg_id or new_id(), "to": to,
                          "subject": subject, "body": "Hi Bob", "attachments": []})

    def bob_inbox(self):
        with login(self.b, "bob", "bob-pass") as s:
            return rpc(s, {"type": "LIST"})["messages"]

    def test_text_mail_between_domains(self):
        with login(self.a, "alice", "alice-pass") as alice:
            msg_id = new_id()
            self.assertEqual(self.send(alice, "bob@b.test", msg_id=msg_id)["code"], 200)
            inbox = self.bob_inbox()
            self.assertEqual(len(inbox), 1)
            self.assertEqual(inbox[0]["from"], "alice@a.test")
            self.assertEqual(self.send(alice, "bob@b.test", msg_id=msg_id)["code"], 200)
            self.assertEqual(len(self.bob_inbox()), 1)
            self.assertEqual(self.send(alice, "bob@b.test", subject="x", msg_id=msg_id)["code"], 409)
            r = self.send(alice, "ghost@b.test")
            self.assertEqual(r["code"], 550)
            self.assertIn("Recipient", r["message"])
            self.assertEqual(self.send(alice, "bob@nowhere.test")["code"], 550)
            self.assertEqual(self.send(alice, "bob@broken.test")["code"], 550)

    def test_raw_relay_rules(self):
        msg = {"type": "RELAY", "msg_id": new_id(), "from": "alice@a.test", "to": "bob@b.test",
               "subject": "S", "body": "B", "attachments": []}
        with connect(self.b) as s:
            self.assertEqual(rpc(s, msg)["code"], 403)
            self.assertEqual(rpc(s, {"type": "HELLO", "domain": "a.test"})["code"], 200)
            self.assertEqual(rpc(s, {"type": "HELLO", "domain": "a.test"})["code"], 403)
            self.assertEqual(rpc(s, {"type": "LIST"})["code"], 403)
            self.assertEqual(rpc(s, dict(msg, **{"from": "eve@evil.test"}))["code"], 403)
            self.assertEqual(rpc(s, msg), {"type": "RELAY", "code": 250, "msg_id": msg["msg_id"]})
            self.assertEqual(rpc(s, msg)["code"], 250)
            self.assertEqual(rpc(s, dict(msg, subject="changed"))["code"], 409)
            self.assertEqual(rpc(s, dict(msg, msg_id=new_id(), to="nobody@b.test"))["code"], 550)
        self.assertEqual(len(self.bob_inbox()), 1)

    def test_destination_down_then_up(self):
        data_dir = self.b.config.data_dir
        self.b.shutdown()
        with login(self.a, "alice", "alice-pass") as alice:
            msg_id = new_id()
            r = self.send(alice, "bob@b.test", msg_id=msg_id)
            self.assertEqual(r["code"], 451)
            self.assertIn("unreachable", r["message"])
            self.b = start_mail("b.test", host="127.0.0.3", port=self.port, data_dir=data_dir)
            self.assertEqual(self.send(alice, "bob@b.test", msg_id=msg_id)["code"], 200)
        self.assertEqual(len(self.bob_inbox()), 1)

    def test_name_server_down(self):
        self.ns.shutdown()
        self.a.resolver.cache.clear()
        with login(self.a, "alice", "alice-pass") as alice:
            r = self.send(alice, "bob@b.test")
        self.assertEqual(r["code"], 451)

    def test_attachment_between_domains(self):
        path = os.path.join(self.dir, "big.bin")
        with open(path, "wb") as f:
            f.write(os.urandom(1_048_576))
        alice = MailClient("127.0.0.2", self.port, download_dir=os.path.join(self.dir, "dl"))
        bob = MailClient("127.0.0.3", self.port, download_dir=os.path.join(self.dir, "dl"))
        alice.login("alice", "alice-pass")
        bob.login("bob", "bob-pass")
        resp = alice.send("bob@b.test", "file", "1 MiB", files=[path])
        self.assertEqual(resp["code"], 200, resp)
        fetched, saved, errors = bob.fetch(resp["msg_id"])
        self.assertEqual(errors, [])
        from common.transfer import sha256_file
        self.assertEqual(sha256_file(saved[0]), sha256_file(path))
        self.assertEqual(os.listdir(self.a.storage.tmp_dir), [])
        alice.quit(); bob.quit()

    def test_relay_hash_mismatch_reported_to_sender(self):
        with login(self.a, "alice", "alice-pass") as s:
            send_message(s, {"type": "SEND", "msg_id": new_id(), "to": "bob@b.test", "subject": "",
                             "body": "", "attachments": [{"name": "x", "size": 3, "sha256": "a" * 64}]})
            self.assertEqual(recv_message(s)["code"], 202)
            s.sendall(b"abc")
            self.assertEqual(recv_message(s)["code"], 451)
        self.assertEqual(self.bob_inbox(), [])


if __name__ == "__main__":
    unittest.main()
