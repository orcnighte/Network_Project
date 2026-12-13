import logging
import os
import socket

from common import dnswire

log = logging.getLogger("nameserver")

TYPES = {"A": dnswire.TYPE_A, "MX": dnswire.TYPE_MX}


def load_zone(path):
    records = {}
    with open(path, encoding="utf-8") as file:
        for line in file:
            parts = line.split("#", 1)[0].split()
            if not parts:
                continue
            try:
                name, kind, ttl = parts[0].rstrip(".").lower(), parts[1].upper(), int(parts[2])
                if kind == "A" and len(parts) == 4:
                    socket.inet_aton(parts[3])
                    value = parts[3]
                elif kind == "MX" and len(parts) == 5:
                    value = (int(parts[3]), parts[4].rstrip(".").lower())
                else:
                    raise ValueError
            except (IndexError, ValueError, OSError):
                log.warning("ignored zone line: %s", line.strip())
                continue
            records.setdefault((name, TYPES[kind]), []).append((ttl, value))
    return records


class NameServer:
    def __init__(self, zone_file, host="0.0.0.0", port=53):
        self.records = load_zone(zone_file)
        self.names = {name for name, _ in self.records}
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, int(port)))
        self.address = self.sock.getsockname()
        self.running = True

    def answer(self, data):
        try:
            query_id, flags, name, qtype, qclass = dnswire.parse_question(data)
        except dnswire.DNSFormatError as exc:
            if len(data) < dnswire.HEADER.size:
                return None, "dropped short message"
            query_id, flags = dnswire.HEADER.unpack_from(data)[:2]
            return dnswire.build_error(query_id, flags, dnswire.RCODE_FORMERR), f"FORMERR {exc}"
        if flags & 0x8000:
            return None, "dropped response message"
        if flags & 0x7800:
            return dnswire.build_error(query_id, flags, dnswire.RCODE_NOTIMP), "NOTIMP"
        if name not in self.names:
            rcode, answers = dnswire.RCODE_NXDOMAIN, []
        else:
            rcode, answers = dnswire.RCODE_OK, self.records.get((name, qtype), [])
        response = dnswire.build_response(query_id, flags, name, qtype, qclass, rcode, answers)
        return response, f"{name} type={qtype} rcode={rcode} answers={[v for _, v in answers]}"

    def serve_forever(self):
        log.info("listening on udp %s:%s", *self.address[:2])
        while self.running:
            try:
                data, addr = self.sock.recvfrom(4096)
            except OSError:
                continue
            response, note = self.answer(data)
            log.info("query from %s:%s %s", addr[0], addr[1], note)
            if response is not None:
                try:
                    self.sock.sendto(response, addr)
                except OSError:
                    pass

    def shutdown(self):
        self.running = False
        self.sock.close()


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    server = NameServer(os.environ.get("ZONE_FILE", "zones.txt"),
                        os.environ.get("LISTEN_HOST", "0.0.0.0"),
                        os.environ.get("LISTEN_PORT", 53))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
