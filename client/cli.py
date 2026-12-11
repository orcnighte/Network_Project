import argparse
import getpass
import os
import shlex

from client.mailclient import ClientError, MailClient

HELP = """commands:
  register <user> [password]
  login <user> [password]
  send <to> [-s SUBJECT] [-b BODY] [-a FILE]...
  resend
  list
  read <msg_id | #n>
  delete <msg_id | #n>
  quit"""


def show(response):
    message = response.get("message", "")
    print(f"[{response['code']}] {message}".strip())


class Shell:
    def __init__(self, client):
        self.client = client
        self.messages = []

    def get_msg_id(self, token):
        if not token.startswith("#"):
            return token
        number = int(token[1:])
        if number < 1 or number > len(self.messages):
            raise ValueError("message number is out of range")
        return self.messages[number - 1]["msg_id"]

    def get_password(self, args):
        if len(args) > 1:
            return args[1]
        return getpass.getpass("password: ")

    def do_register(self, args):
        if not args:
            raise ValueError("username is required")
        show(self.client.register(args[0], self.get_password(args)))

    def do_login(self, args):
        if not args:
            raise ValueError("username is required")
        show(self.client.login(args[0], self.get_password(args)))

    def do_send(self, args):
        parser = argparse.ArgumentParser(prog="send", exit_on_error=False)
        parser.add_argument("to")
        parser.add_argument("-s", "--subject")
        parser.add_argument("-b", "--body")
        parser.add_argument("-a", "--attach", action="append", default=[])
        options = parser.parse_args(args)

        missing = [path for path in options.attach if not os.path.isfile(path)]
        if missing:
            print("file not found:", ", ".join(missing))
            return

        subject = options.subject if options.subject is not None else input("subject: ")
        body = options.body if options.body is not None else input("body: ")
        response = self.client.send(options.to, subject, body, options.attach)
        show(response)
        if response["code"] == 451:
            print("temporary error: use 'resend' to retry with the same msg_id")

    def do_resend(self, args):
        response = self.client.resend()
        show(response)
        if response["code"] == 451:
            print("temporary error: use 'resend' to retry again")

    def do_list(self, args):
        response = self.client.list()
        if response["code"] != 200:
            show(response)
            return

        self.messages = response["messages"]
        if not self.messages:
            print("mailbox is empty")
            return

        for number, mail in enumerate(self.messages, 1):
            mark = " " if mail["read"] else "*"
            print(f"#{number} {mark} {mail['from']}  {mail['subject']!r}  {mail['msg_id']}")

    def do_read(self, args):
        if not args:
            raise ValueError("message id is required")
        response, saved, errors = self.client.fetch(self.get_msg_id(args[0]))
        if response["code"] != 200:
            show(response)
            return

        mail = response["mail"]
        print(f"From: {mail['from']}\nTo: {mail['to']}\nSubject: {mail['subject']}\n\n{mail['body']}")
        for path in saved:
            print("saved:", path)
        for error in errors:
            print("error:", error)

    def do_delete(self, args):
        if not args:
            raise ValueError("message id is required")
        show(self.client.delete(self.get_msg_id(args[0])))

    def run(self):
        print(HELP)
        while True:
            try:
                words = shlex.split(input("minimail> "))
            except EOFError:
                words = ["quit"]
            except ValueError as exc:
                print(exc)
                continue

            if not words:
                continue

            command, args = words[0].lower(), words[1:]
            if command in ("quit", "exit"):
                self.client.quit()
                return
            if command == "help":
                print(HELP)
                continue

            handler = getattr(self, "do_" + command, None)
            if handler is None:
                print(HELP)
                continue

            try:
                handler(args)
            except (IndexError, ValueError, argparse.ArgumentError, SystemExit) as exc:
                print("bad arguments:", exc)
            except ClientError as exc:
                print("error:", exc)
            except OSError as exc:
                print("network error:", exc)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("MAIL_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("MAIL_PORT", 2525)))
    options = parser.parse_args()

    try:
        Shell(MailClient(options.host, options.port)).run()
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
