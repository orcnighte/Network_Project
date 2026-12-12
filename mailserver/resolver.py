import logging
import secrets
import socket
import threading
import time

from common import dnswire

log = logging.getLogger("mailserver.resolver")


class TempDNSError(Exception):
    pass


class PermDNSError(Exception):
    pass


class Resolver:
    def __init__(self, server_ip, port=53, timeout=1.0, retries=3):
        self.server = (server_ip, int(port))
        self.timeout = timeout
        self.retries = retries
        self.cache = {}
        self.lock = threading.Lock()

    def lookup(self, name, qtype):
        name = name.rstrip(".").lower()
        with self.lock:
            cached = self.cache.get((name, qtype))
        if cached and cached[0] > time.monotonic():
            log.info("cache hit %s type=%s", name, qtype)
            return cached[1]

        rcode, answers = self.query(name, qtype)
        if rcode == dnswire.RCODE_NXDOMAIN:
            raise PermDNSError(f"Domain {name} does not exist")
        if rcode != dnswire.RCODE_OK:
            raise TempDNSError(f"Name server error {rcode} for {name}")
        records = [(ttl, value) for rname, rtype, ttl, value in answers
                   if rname == name and rtype == qtype]
        if not records:
            raise PermDNSError(f"No record of type {qtype} for {name}")
        values = [value for _, value in records]
        expires = time.monotonic() + min(ttl for ttl, _ in records)
        with self.lock:
            self.cache[(name, qtype)] = (expires, values)
        log.info("resolved %s type=%s -> %s", name, qtype, values)
        return values

    def query(self, name, qtype):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for attempt in range(1 + self.retries):
                query_id = secrets.randbelow(65536)
                log.info("query %s type=%s attempt %d", name, qtype, attempt + 1)
                try:
                    sock.sendto(dnswire.build_query(query_id, name, qtype), self.server)
                except OSError:
                    time.sleep(self.timeout)
                    continue
                deadline = time.monotonic() + self.timeout
                while (remaining := deadline - time.monotonic()) > 0:
                    sock.settimeout(remaining)
                    try:
                        data = sock.recv(4096)
                        reply_id, rcode, answers = dnswire.parse_response(data)
                    except (OSError, dnswire.DNSFormatError):
                        continue
                    if reply_id == query_id:
                        return rcode, answers
        raise TempDNSError(f"Name server did not answer after {1 + self.retries} attempts")

    def resolve_mail_host(self, domain):
        error = None
        for _, host in sorted(self.lookup(domain, dnswire.TYPE_MX)):
            try:
                return self.lookup(host, dnswire.TYPE_A)[0]
            except PermDNSError as exc:
                error = exc
        raise error
