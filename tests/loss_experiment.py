import argparse
import csv
import logging
import os
import tempfile
import time

from client.mailclient import ClientError, MailClient
from common.transfer import sha256_file


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_RESULTS = os.path.join(ROOT_DIR, "results", "results.csv")


def prepare(client, user, password):
    registration = client.register(user, password)
    if registration.get("code") not in (200, 409):
        raise ClientError(f"REGISTER failed for {user}: {registration}")

    response = client.login(user, password)
    if response.get("code") != 200:
        raise ClientError(f"LOGIN failed for {user}: {response}")


def close_client(client):
    if client is not None:
        try:
            client.quit()
        except Exception:
            client.close()


def save_result(path, row):
    fields = [
        "label",
        "file_bytes",
        "received_bytes",
        "duration_seconds",
        "source_sha256",
        "received_sha256",
        "sha256_match",
        "result",
    ]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    write_header = not os.path.exists(path) or os.path.getsize(path) == 0

    with open(path, "a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        if write_header:
            writer.writeheader()
        writer.writerow(row)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="normal")
    parser.add_argument("--sender-host", default=os.environ.get("MAIL_A_HOST", "mail-a"))
    parser.add_argument("--recipient-host", default=os.environ.get("MAIL_B_HOST", "mail-b"))
    parser.add_argument("--port", type=int, default=2525)
    parser.add_argument("--recipient-domain", default="b.test")
    parser.add_argument("--size", type=int, default=1_048_576)
    parser.add_argument("--results", default=DEFAULT_RESULTS)
    options = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    sender = None
    recipient = None
    source_hash = ""
    received_hash = ""
    received_bytes = 0
    duration = 0.0
    started = None
    matched = False
    result = "failed"

    try:
        with tempfile.TemporaryDirectory(prefix="minimail-transfer-") as work_dir:
            source_path = os.path.join(work_dir, "payload.bin")
            download_dir = os.path.join(work_dir, "downloads")

            with open(source_path, "wb") as file:
                file.write(os.urandom(options.size))

            source_hash = sha256_file(source_path)

            sender = MailClient(options.sender_host, options.port)
            recipient = MailClient(
                options.recipient_host,
                options.port,
                download_dir=download_dir,
            )

            prepare(sender, "alice", "alice-pass")
            prepare(recipient, "bob", "bob-pass")

            started = time.monotonic()
            send_response = sender.send(
                f"bob@{options.recipient_domain}",
                options.label,
                "MiniMail 1 MiB transfer test",
                files=[source_path],
            )

            if send_response.get("code") != 200:
                raise ClientError(f"SEND failed: {send_response}")

            fetch_response, saved_files, errors = recipient.fetch(send_response["msg_id"])

            if fetch_response.get("code") != 200:
                raise ClientError(f"FETCH failed: {fetch_response}")
            if errors:
                raise ClientError("; ".join(errors))
            if len(saved_files) != 1:
                raise ClientError(f"Expected one received file, got {len(saved_files)}")

            received_path = saved_files[0]
            received_bytes = os.path.getsize(received_path)
            received_hash = sha256_file(received_path)
            matched = received_bytes == options.size and received_hash == source_hash

            if matched:
                result = "success"
            else:
                result = "failed: size or SHA-256 mismatch"

    except Exception as exc:
        result = f"failed: {exc}"
        logging.error("Transfer failed: %s", exc)

    finally:
        if started is not None:
            duration = time.monotonic() - started
        close_client(sender)
        close_client(recipient)

    row = {
        "label": options.label,
        "file_bytes": options.size,
        "received_bytes": received_bytes,
        "duration_seconds": f"{duration:.6f}",
        "source_sha256": source_hash,
        "received_sha256": received_hash,
        "sha256_match": str(matched).lower(),
        "result": result,
    }
    save_result(options.results, row)

    print(
        f"{options.label}: {options.size} bytes, "
        f"{duration:.3f}s, SHA-256 match={matched}, {result}"
    )

    return 0 if matched else 1


if __name__ == "__main__":
    raise SystemExit(main())
