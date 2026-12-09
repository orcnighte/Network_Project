# MiniMail

A lightweight email system built from sockets for a computer networks course. MiniMail pairs a command-line client with a multi-domain mail service, a small DNS name server, and file transfers over TCP.

**Project status** · In development. The architecture and milestones below describe the planned system. The Docker walkthrough applies once the services and configuration are in place.

## How delivery works

When `alice@a.test` sends a message to `bob@b.test`, Alice's client submits it to the `a.test` mail server. That server looks up the destination's `MX` record, resolves its mail host's `A` record, and connects directly to `b.test`. The sender receives confirmation after the destination accepts and stores the message.

```mermaid
flowchart LR
    Alice["Alice's CLI"] -->|Submit over TCP| A["a.test mail server"]
    A -->|MX and A over UDP| DNS["Name server"]
    A -->|Relay over TCP| B["b.test mail server"]
    A -->|Relay over TCP| C["c.test reference server"]
    Bob["Bob's CLI"] -->|Read over TCP| B
```

| Component | Design |
| --- | --- |
| CLI | Register, sign in, send mail, and list, fetch, or delete inbox messages. |
| Mail server | Serve clients concurrently on TCP port `2525`, persist accounts and inboxes in SQLite, and relay messages between domains. |
| Name server | Answer `A` and `MX` queries on UDP port `53` using `zones.txt`. Mail servers cache DNS answers until their TTL expires. |
| TCP protocol | Prefix each UTF-8 JSON message with its length as a four-byte unsigned big-endian integer. The length counts the JSON bytes alone. |
| Attachments | Stream file bytes over the same TCP connection and verify the declared size and SHA-256 digest before making an incoming message visible. |

## Repository layout

| Path | Contents |
| --- | --- |
| `common/` | Shared TCP framing, DNS encoding and decoding, and attachment transfer. |
| `client/` | Command-line client and its Dockerfile. |
| `mailserver/` | TCP service, command handlers, authentication, storage, DNS resolution, relay, and its Dockerfile. |
| `nameserver/` | UDP service, zone-file parser, and its Dockerfile. |
| `docker-compose.yml` | Local topology with `a.test`, `b.test`, the DNS service, and the course-provided `c.test` reference server. |
| `zones.txt` | `A` and `MX` records for the lab domains. |
| `tests/` | Protocol, local mail, inter-domain delivery, and attachment tests. |
| `results/` | Test output, logs, `results.csv`, packet captures, and the network report. |

## Development roadmap

- [ ] **TCP framing** · Read a message split across several TCP reads and two messages sent back to back. Verify a real `QUIT` round trip.
- [ ] **Local mail** · Add registration, login, and inbox management. Verify persistence after restart and test at least five concurrent clients.
- [ ] **Inter-domain delivery** · Add DNS lookup and caching, then `HELLO` and `RELAY`. Test both directions with `c.test`, unreachable destinations, and repeated delivery with the same message ID.
- [ ] **Attachments** · Support upload, relay, and download. Test successful transfer, an incorrect digest, and an interrupted stream.
- [ ] **Network evaluation** · Record transfer results, capture traffic, and document the lab findings.

| Owner | First task | Main responsibility |
| --- | --- | --- |
| Member 1 | Start `mailserver/storage.py` with account storage. | Mail server, authentication, inbox storage, and relay. |
| Member 2 | Start `common/protocol.py` with `recv_exact`. | Shared TCP protocol, CLI, attachment transfer, and integration tests. |
| Member 3 | Start `zones.txt` and `nameserver/zones.py`. | DNS, Docker Compose, and network captures. |

## Planned Docker walkthrough

Use Docker with Compose and the reference image archive supplied by the course. After the Compose configuration is ready, run the following commands from the repository root.

```bash
docker load -i minimail-reference-1.0.tar.gz
docker compose up --build
```

For the first end-to-end check, create a sender on `a.test` and a recipient on `b.test`. Send a short message from the sender's CLI, then sign in through `b.test` and fetch it from the recipient's inbox. Repeat in both directions with `c.test`. Check the Compose logs for delivery outcomes.

## Network evaluation

Transfer the same **1 MiB** file under normal conditions and with **10 ms delay and 1% packet loss** on the egress of the team's mail containers. Record the size, elapsed time, and outcome in `results/results.csv`, and record the source and received SHA-256 digests with the test evidence. Interrupt a separate transfer and verify that no partial message appears in the recipient's inbox.

Include packet captures and a report of at most three pages. Cite frame numbers for a TCP connection, a DNS query, and a TCP retransmission. Keep runtime databases, downloaded files, and temporary transfer files out of Git.
