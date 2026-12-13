# MiniMail — سامانه ایمیل ساده

کلاینت خط فرمان، سرور ایمیل (TCP 2525) و name server (UDP 53)، همه با Python و فقط کتابخانه استاندارد.

```
common/       protocol.py, transfer.py, dnswire.py
mailserver/   server.py, storage.py, validation.py, attachments.py, resolver.py, relay.py, inbound.py, Dockerfile
nameserver/   server.py, Dockerfile
client/       mailclient.py, cli.py, Dockerfile
tests/        test_protocol.py, test_part1.py, test_part2.py, test_part3.py, loss_experiment.py
results/      results.csv, *.pcap, report
```

## اجرا با Docker

```powershell
docker load -i minimail-reference-1.0.tar.gz
```
```powershell
docker compose up --build
```

| سرویس | IP | دامنه | پورت روی میزبان |
|---|---|---|---|
| nameserver | 10.0.0.10 | — | — |
| mail-a | 10.0.0.2 | a.test | 2525 |
| mail-b | 10.0.0.3 | b.test | 2526 |
| reference | 10.0.0.4 | c.test (carol / dave) | 2527 |

دامنه هر سرور و آدرس name server از متغیرهای محیطی `docker-compose.yml` خوانده می‌شوند (`DOMAIN`, `NAME_SERVER`, `DATA_DIR`).

کلاینت‌ها (هر کدام فقط به سرور دامنه خودش وصل می‌شود):

```powershell
docker compose run --rm client-a
```
```powershell
docker compose run --rm client-b
```

```
minimail> register alice
minimail> login alice
minimail> send bob@b.test -s "Hello" -b "Hi Bob" -a /results/some-file.bin
minimail> list
minimail> read #1
minimail> delete #1
minimail> quit
```

اگر `send` خطای 451 داد، دستور `resend` همان ایمیل را با همان `msg_id` دوباره می‌فرستد.

بررسی name server با dig (از یک کانتینر روی همان شبکه):

```powershell
docker compose run --rm client-a sh -c "apt-get update -qq && apt-get install -y -qq dnsutils >/dev/null && dig @10.0.0.10 -p 53 b.test MX"
```

لاگ‌ها:

```powershell
docker compose logs mail-a mail-b nameserver reference
```

## اجرای محلی بدون Docker

```powershell
$env:ZONE_FILE="zones.txt"; $env:LISTEN_HOST="127.0.0.1"; $env:LISTEN_PORT="5353"; python -m nameserver.server
```
```powershell
$env:DOMAIN="a.test"; $env:LISTEN_PORT="2525"; $env:NAME_SERVER="127.0.0.1"; $env:NAME_SERVER_PORT="5353"; python -m mailserver.server
```
```powershell
python -m client.cli --host 127.0.0.1 --port 2525
```

برای دو دامنه روی یک کامپیوتر، سرورها را روی `127.0.0.2` و `127.0.0.3` با `LISTEN_HOST` اجرا کنید و همین آدرس‌ها را در `zones.txt` بگذارید (`tests/test_part2.py` دقیقاً همین کار را می‌کند).

## تست‌ها

```powershell
python -m unittest discover -s tests -t . -v
```

| فایل | چه چیزی را بررسی می‌کند |
|---|---|
| `tests/test_protocol.py` | پیام تکه‌تکه، دو پیام پشت‌سرهم، طول و JSON نامعتبر |
| `tests/test_part1.py` | ثبت‌نام/ورود/خطاها، SEND/LIST/FETCH/DELETE، msg_id تکراری و 409، persistence بعد از ری‌استارت، ۵ کلاینت همزمان + یک کلاینت گیرکرده |
| `tests/test_part2.py` | قالب باینری DNS (حتی با رکورد EDNS که dig می‌فرستد)، MX→A، NXDOMAIN، cache تا TTL، سه تلاش مجدد و 451، HELLO/RELAY و 403، RELAY تکراری و 409، سرور مقصد خاموش (451) و ارسال دوباره، پیوست ۱ MiB بین دو دامنه |
| `tests/test_part3.py` | پیوست ۱ MiB و فایل خالی، hash نادرست (451 و اتصال باز)، ارسال ناقص (timeout و بستن اتصال)، قطع اتصال و پاک شدن فایل موقت، hash نادرست در دانلود |

## بخش چهارم: packet loss و ضبط ترافیک

۱. ضبط ترافیک روی سرور a (در یک ترمینال جدا، و بعد از پایان انتقال با Ctrl+C متوقف شود):

```powershell
docker compose exec mail-a tcpdump -i eth0 -w /results/capture-normal.pcap
```

۲. انتقال در شبکه عادی:

```powershell
docker compose run --rm client-a python -m tests.loss_experiment --label normal --results /results/results.csv
```

۳. اعمال ۱۰ms تأخیر و ۱٪ loss روی خروجی سرورهای خودمان (نه reference):

```powershell
docker compose exec mail-a tc qdisc add dev eth0 root netem delay 10ms loss 1%
```
```powershell
docker compose exec mail-b tc qdisc add dev eth0 root netem delay 10ms loss 1%
```

۴. ضبط جدید و تکرار انتقال با loss:

```powershell
docker compose exec mail-a tcpdump -i eth0 -w /results/capture-loss.pcap
```
```powershell
docker compose run --rm client-a python -m tests.loss_experiment --label loss1pct --results /results/results.csv
```

۵. پاک کردن تنظیمات:

```powershell
docker compose exec mail-a tc qdisc del dev eth0 root
```
```powershell
docker compose exec mail-b tc qdisc del dev eth0 root
```

نتیجه هر اجرا (اندازه، مدت، تطابق SHA-256) در `results/results.csv` اضافه می‌شود. در Wireshark فیلترهای `dns`، `tcp.port == 2525` و `tcp.analysis.retransmission` برای پیدا کردن شماره بسته‌های گزارش کافی‌اند.
