import struct
import threading
import time
import unittest

from common.protocol import encode_message, recv_message
from tests.helpers import (
    connect, login, new_id, register, remove_dir, rpc, start_mail, is_closed,
)


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.server = start_mail("a.test")
        self.assertEqual(register(self.server, "alice", "alice-pass")["code"], 200)
        self.assertEqual(register(self.server, "bob", "bob-pass")["code"], 200)

    def tearDown(self):
        self.server.shutdown()
        remove_dir(self.server.config.data_dir)

    def send(self, sock, to, subject="Hello", body="Hi", msg_id=None):
        return rpc(sock, {"type": "SEND", "msg_id": msg_id or new_id(), "to": to,
                          "subject": subject, "body": body, "attachments": []})

    def test_register_and_login_errors(self):
        self.assertEqual(register(self.server, "alice", "x")["code"], 409)
        self.assertEqual(register(self.server, "", "x")["code"], 400)
        self.assertEqual(register(self.server, "a@b", "x")["code"], 400)
        self.assertEqual(register(self.server, "carol", "")["code"], 400)
        with connect(self.server) as s:
            self.assertEqual(rpc(s, {"type": "LOGIN", "user": "alice", "password": "bad"})["code"], 401)
            self.assertEqual(rpc(s, {"type": "LOGIN", "user": "nobody", "password": "x"})["code"], 401)
            self.assertEqual(rpc(s, {"type": "LOGIN", "user": "alice", "password": "alice-pass"})["code"], 200)
            self.assertEqual(rpc(s, {"type": "LOGIN", "user": "alice", "password": "alice-pass"})["code"], 403)
            self.assertEqual(rpc(s, {"type": "REGISTER", "user": "x", "password": "y"})["code"], 403)
            self.assertEqual(rpc(s, {"type": "QUIT"}), {"type": "QUIT", "code": 200})
            self.assertTrue(is_closed(s))

    def test_protocol_errors(self):
        with connect(self.server) as s:
            self.assertEqual(rpc(s, {"type": "LIST"})["code"], 403)
            self.assertEqual(rpc(s, {"type": "SEND"})["code"], 403)
            self.assertEqual(rpc(s, {"type": "NOPE"}), {"type": "ERROR", "code": 400, "message": "Unknown command"})
            self.assertEqual(rpc(s, {"type": "login"})["type"], "ERROR")
            self.assertEqual(rpc(s, {"type": "LOGIN", "user": "alice"})["code"], 400)
            s.sendall(struct.pack("!I", 5) + b"{oops")
            self.assertEqual(recv_message(s)["code"], 400)
            self.assertEqual(rpc(s, {"type": "LOGIN", "user": "alice", "password": "alice-pass"})["code"], 200)
            frame = encode_message({"type": "LIST"})
            s.send(frame[:2]); time.sleep(0.1); s.send(frame[2:7]); time.sleep(0.1); s.send(frame[7:])
            self.assertEqual(recv_message(s)["code"], 200)
            s.sendall(frame + frame)
            self.assertEqual(recv_message(s)["code"], 200)
            self.assertEqual(recv_message(s)["code"], 200)
            s.sendall(struct.pack("!I", 2_000_000))
            self.assertEqual(recv_message(s)["code"], 400)
            self.assertTrue(is_closed(s))

    def test_mailbox_flow(self):
        alice = login(self.server, "alice", "alice-pass")
        bob = login(self.server, "bob", "bob-pass")
        with alice, bob:
            msg_id = new_id()
            resp = self.send(alice, "bob@a.test", msg_id=msg_id)
            self.assertEqual(resp, {"type": "SEND", "code": 200, "msg_id": msg_id})
            self.assertEqual(self.send(alice, "nobody@a.test")["code"], 550)
            self.assertEqual(self.send(alice, "bad-address")["code"], 400)
            self.assertEqual(rpc(alice, {"type": "SEND", "msg_id": "not-a-uuid", "to": "bob@a.test",
                                         "subject": "", "body": "", "attachments": []})["code"], 400)

            listing = rpc(bob, {"type": "LIST"})["messages"]
            self.assertEqual(listing, [{"msg_id": msg_id, "from": "alice@a.test", "to": "bob@a.test",
                                        "subject": "Hello", "read": False}])
            self.assertEqual(rpc(alice, {"type": "LIST"})["messages"], [])
            self.assertEqual(rpc(alice, {"type": "FETCH", "msg_id": msg_id})["code"], 404)

            fetched = rpc(bob, {"type": "FETCH", "msg_id": msg_id})
            self.assertEqual(fetched["mail"]["body"], "Hi")
            self.assertIs(fetched["mail"]["read"], True)
            self.assertIs(rpc(bob, {"type": "LIST"})["messages"][0]["read"], True)

            self.assertEqual(self.send(alice, "bob@a.test", msg_id=msg_id)["code"], 200)
            self.assertEqual(len(rpc(bob, {"type": "LIST"})["messages"]), 1)
            self.assertEqual(self.send(alice, "bob@a.test", subject="Other", msg_id=msg_id)["code"], 409)

            self.assertEqual(rpc(alice, {"type": "DELETE", "msg_id": msg_id})["code"], 404)
            self.assertEqual(rpc(bob, {"type": "DELETE", "msg_id": msg_id})["code"], 200)
            self.assertEqual(rpc(bob, {"type": "LIST"})["messages"], [])
            self.assertEqual(rpc(bob, {"type": "FETCH", "msg_id": msg_id})["code"], 404)
            self.assertEqual(rpc(bob, {"type": "DELETE", "msg_id": msg_id})["code"], 404)
            self.assertEqual(self.send(alice, "bob@a.test", msg_id=msg_id)["code"], 200)
            self.assertEqual(rpc(bob, {"type": "LIST"})["messages"], [])

    def test_persistence(self):
        with login(self.server, "alice", "alice-pass") as alice:
            read_id, unread_id = new_id(), new_id()
            self.send(alice, "bob@a.test", subject="read me", msg_id=read_id)
            self.send(alice, "bob@a.test", subject="later", msg_id=unread_id)
        with login(self.server, "bob", "bob-pass") as bob:
            rpc(bob, {"type": "FETCH", "msg_id": read_id})
        data_dir = self.server.config.data_dir
        self.server.shutdown()
        self.server = start_mail("a.test", data_dir=data_dir)
        with login(self.server, "bob", "bob-pass") as bob:
            state = {m["msg_id"]: m["read"] for m in rpc(bob, {"type": "LIST"})["messages"]}
        self.assertEqual(state, {read_id: True, unread_id: False})

    def test_five_concurrent_clients_and_a_stuck_one(self):
        stuck = connect(self.server)
        stuck.sendall(b"\x00\x00")
        for i in range(5):
            register(self.server, f"user{i}", "pw")
        results, errors = [], []

        def worker(i):
            try:
                with login(self.server, f"user{i}", "pw") as s:
                    for _ in range(5):
                        r = self.send(s, f"user{(i + 1) % 5}@a.test", subject=f"from {i}")
                        results.append(r["code"])
                    rpc(s, {"type": "LIST"})
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
        start = time.monotonic()
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        stuck.close()
        self.assertEqual(errors, [])
        self.assertEqual(results, [200] * 25)
        print(f"\n  5 concurrent clients, 25 SENDs in {time.monotonic() - start:.2f}s")


if __name__ == "__main__":
    unittest.main()
