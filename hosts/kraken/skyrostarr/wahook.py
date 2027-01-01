#!/usr/bin/env python3
"""SkyRostarr: WhatsApp requests in (user 2027-01-01). GOWA (gowa.nix) posts every incoming
message here (loopback); a message that is exactly a month - "JAN 27" - is queued in the spool
for `grid.py drain` (started by a path unit), which checks who sent it and answers with the
PDF. This listener only checks and queues: no SkyRoster, no settings, no answers - it answers
GOWA at once (GOWA retries slow or failed deliveries; the message id names the spool file, so a
retry is the same file).

Checked before anything is queued:
  - the signature: HMAC-SHA256 of "<timestamp>.<body>" with the shared secret
    (X-Webhook-Signature-256), the timestamp within MAX_SKEW seconds;
  - an incoming text message ("message", not from us), in a direct chat (not a group), from a
    phone number (an unresolved "@lid" id is not a number); why a request was dropped goes to
    the journal (no number, no text);
  - the message itself not older than MAX_AGE seconds (no replays after a reconnect);
  - the text: a month abbreviation (JAN FEV ... DEZ) and two digits, nothing else.
Everything else: 200 and nothing."""
import hashlib, hmac, json, os, re, time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("SKYROSTARR_WA_PORT", "8098"))
SPOOL = Path(os.environ.get("SKYROSTARR_WA_SPOOL", "/var/lib/skyrostarr-wa/spool"))
MAX_SKEW, MAX_AGE, MAX_BODY = 300, 600, 256 * 1024
REQUEST = re.compile(r"^\s*(JAN|FEV|MAR|ABR|MAI|JUN|JUL|AGO|SET|OUT|NOV|DEZ)\s?(\d{2})\s*$", re.I)


def secret():
    f = os.environ.get("SKYROSTARR_WA_SECRET_FILE") or os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent"), "wahook")
    for line in Path(f).read_text().splitlines():
        if line.startswith("WHATSAPP_WEBHOOK_SECRET="):
            return line.split("=", 1)[1].strip().encode()
    raise SystemExit("no WHATSAPP_WEBHOOK_SECRET in the secret file")


SECRET = secret()
SEEN = {}          # message id -> when queued: a GOWA retry after the PDF run already took the file is dropped


def epoch(ts):
    """The payload's timestamp: RFC 3339 text or seconds."""
    if isinstance(ts, (int, float)):
        return float(ts)
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def drop(why):
    """Why a post was not queued - in the journal, never the number or the text."""
    print(f"dropped: {why}", flush=True)


def accept(headers, body):
    """The spool entry for a valid request, else None."""
    ts = headers.get("X-Webhook-Timestamp") or ""
    sig = (headers.get("X-Webhook-Signature-256") or "").removeprefix("sha256=")
    if not ts.isdigit() or abs(time.time() - int(ts)) > MAX_SKEW:
        return drop("no or stale signature timestamp")
    want = hmac.new(SECRET, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, sig):
        return drop("bad signature")
    try:
        ev = json.loads(body)
    except ValueError:
        return drop("not JSON")
    p = ev.get("payload") or {}
    if ev.get("event") != "message" or p.get("is_from_me"):
        return None                                   # receipts, our own sends: routine
    sender, chat = str(p.get("from") or ""), str(p.get("chat_id") or "")
    if not chat.endswith(("@s.whatsapp.net", "@lid")):
        return None                                   # groups, broadcasts, channels: routine
    text = str(p.get("body") or "")
    if not REQUEST.match(text):
        return None                                   # an ordinary message: routine
    if not sender.endswith("@s.whatsapp.net"):
        return drop("sender's number unknown to GOWA (unresolved LID)")
    at = epoch(p.get("timestamp") or ev.get("timestamp"))
    if at is None or time.time() - at > MAX_AGE:
        return drop("message too old")
    number = sender.split("@", 1)[0].split(":", 1)[0]
    if not number.isdigit():
        return drop("sender is not a phone number")
    mid = re.sub(r"[^A-Za-z0-9]", "", str(p.get("id") or "")) or hashlib.sha256(body).hexdigest()[:32]
    return mid[:64], {"number": number, "text": text.strip(), "id": mid, "at": int(at)}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if self.path != "/wa" or not 0 < n <= MAX_BODY:
            self.send_response(404 if self.path != "/wa" else 413)
            self.end_headers()
            return
        body = self.rfile.read(n)
        got = accept(self.headers, body)
        if got and got[0] not in SEEN:
            name, entry = got
            now = time.time()
            for k in [k for k, t in SEEN.items() if now - t > 3600]:
                del SEEN[k]
            SPOOL.mkdir(parents=True, exist_ok=True)
            tmp = SPOOL / f".{name}.tmp"
            tmp.write_text(json.dumps(entry))
            os.replace(tmp, SPOOL / f"{name}.json")
            SEEN[name] = now
            print(f"queued a request ({entry['text'].upper()})", flush=True)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self.send_response(404)
        self.end_headers()

    def log_message(self, *a):        # no access log (numbers)
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
