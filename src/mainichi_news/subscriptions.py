"""Private subscription portal. Run application behind an HTTPS reverse proxy."""

import hashlib
import hmac
import html
import json
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
from contextlib import closing
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .config import load_config

TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
ADDRESS = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)
ACTIONS = {"subscribe": "登録", "unsubscribe": "解除"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS subscribers (email TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS pending (
    token_hash TEXT PRIMARY KEY, email TEXT NOT NULL, action TEXT NOT NULL,
    requested INTEGER NOT NULL, expires INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS pending_email ON pending(email, requested);
"""


def page(content):
    return f"""<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>毎日ニュース｜メール配信</title>
<style>
body{{font:1rem/1.65 system-ui,sans-serif;background:#eff5f3;color:#152b28;margin:0;padding:4rem 1rem}}
main{{max-width:30rem;margin:auto;background:#fff;padding:clamp(1.25rem,5vw,2.5rem);
border:1px solid #cadbd6;border-radius:1rem}}
h1{{margin-top:0;line-height:1.2}}
label{{display:block;font-weight:650}}
input,button{{box-sizing:border-box;font:inherit;padding:.6rem .8rem;border-radius:.4rem}}
input{{display:block;width:100%;margin:.4rem 0 1rem;border:1px solid #53716b}}
button{{background:#17564a;color:white;border:1px solid #17564a;margin:.25rem .35rem .25rem 0;cursor:pointer}}
button[value=unsubscribe]{{background:#fff;color:#17564a}}
a{{color:#17564a}}
</style><main><h1>毎日ニュース</h1>{content}</main></html>""".encode()


FORM = """
<p>島根・松江のニュースを毎朝メールでお届けします。</p>
<form method="post" action="/request">
<label for="email">メールアドレス</label>
<input id="email" name="email" type="email" autocomplete="email" required maxlength="254">
<button name="action" value="subscribe">登録する</button>
<button name="action" value="unsubscribe">解除する</button>
</form><p>確認メールのリンクから手続きを確定してください。</p>
"""


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class SubscriptionPortal:
    def __init__(self, db_path, origin, read_token, mailer):
        parsed = urlsplit(origin)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or origin != f"https://{parsed.netloc}"):
            raise ValueError("SUBSCRIPTIONS_ORIGIN must be an HTTPS origin without a path")
        if len(read_token) < 32 or not read_token.isascii():
            raise ValueError("SUBSCRIPTIONS_READ_TOKEN must be at least 32 ASCII characters")
        self.db_path = db_path
        self.origin = origin
        self.read_token = read_token
        self.mailer = mailer
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)

    def connect(self):
        return sqlite3.connect(self.db_path, timeout=10)

    def request_confirmation(self, email, action):
        now = int(time.time())
        token = secrets.token_urlsafe(32)
        digest = token_hash(token)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM pending WHERE expires <= ?", (now,))
            recent = db.execute(
                "SELECT count(*) FROM pending WHERE requested > ?", (now - 3600,)
            ).fetchone()[0]
            duplicate = db.execute(
                "SELECT 1 FROM pending WHERE email = ? AND requested > ?", (email, now - 300)
            ).fetchone()
            if recent >= 60 or duplicate:
                return
            db.execute(
                "INSERT INTO pending(token_hash,email,action,requested,expires) VALUES(?,?,?,?,?)",
                (digest, email, action, now, now + 3600),
            )
        try:
            self.mailer(email, action, f"{self.origin}/confirm?token={token}")
        except OSError:
            with closing(self.connect()) as db, db:
                db.execute("UPDATE pending SET used = 1 WHERE token_hash = ?", (digest,))
            raise

    def pending_action(self, token):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT action FROM pending WHERE token_hash = ? AND used = 0 AND expires > ?",
                (token_hash(token), int(time.time())),
            ).fetchone()
        return row[0] if row else None

    def confirm(self, token):
        with closing(self.connect()) as db, db:
            # Claim once and update the subscriber in the same transaction.
            row = db.execute(
                """UPDATE pending SET used = 1
                WHERE token_hash = ? AND used = 0 AND expires > ?
                RETURNING email, action, requested""",
                (token_hash(token), int(time.time())),
            ).fetchone()
            if row is None:
                return None
            email, action, requested = row
            if action == "subscribe":
                db.execute("INSERT OR IGNORE INTO subscribers VALUES (?)", (email,))
            else:
                db.execute("DELETE FROM subscribers WHERE email = ?", (email,))
            db.execute(
                "UPDATE pending SET used = 1 WHERE email = ? AND requested <= ?",
                (email, requested),
            )
            return action

    @staticmethod
    def form_data(env):
        if env.get("CONTENT_TYPE", "").split(";")[0] != "application/x-www-form-urlencoded":
            return {}
        try:
            size = int(env.get("CONTENT_LENGTH") or 0)
            if 0 < size <= 2048:
                return parse_qs(env["wsgi.input"].read(size).decode("ascii"), max_num_fields=3)
        except (ValueError, UnicodeError):
            pass
        return {}

    def __call__(self, env, start_response):
        method, path = env["REQUEST_METHOD"], env["PATH_INFO"]
        status, kind = "200 OK", "text/html; charset=utf-8"
        body = page('<p>ページが見つかりません。</p><a href="/">配信ページへ</a>')
        if (method, path) == ("GET", "/"):
            body = page(FORM)
        elif (method, path) == ("GET", "/internal/recipients"):
            kind = "application/json"
            supplied = env.get("HTTP_AUTHORIZATION", "").encode("ascii", "replace")
            if hmac.compare_digest(supplied, f"Bearer {self.read_token}".encode()):
                with closing(self.connect()) as db:
                    body = json.dumps([row[0] for row in db.execute(
                        "SELECT email FROM subscribers ORDER BY email"
                    )]).encode()
            else:
                status, body = "404 Not Found", b"{}"
        elif (method, path) == ("POST", "/request"):
            data = self.form_data(env) if env.get("HTTP_ORIGIN") == self.origin else {}
            email = data.get("email", [""])[0].strip()
            action = data.get("action", [""])[0]
            local, separator, domain = email.rpartition("@")
            if (len(email) > 254 or len(local) > 64 or local.startswith(".")
                    or local.endswith(".") or ".." in local
                    or not ADDRESS.fullmatch(email) or action not in ACTIONS):
                status, body = "400 Bad Request", page('<p>入力を確認してください。</p><a href="/">戻る</a>')
            else:
                try:
                    self.request_confirmation(local + separator + domain.lower(), action)
                except OSError:
                    status = "503 Service Unavailable"
                    body = page('<p>確認メールを送信できませんでした。時間をおいて再試行してください。</p>')
                else:
                    body = page('<p>確認メールをリクエストしました。届いたメールから手続きを続けてください。</p>')
        elif path == "/confirm" and method in {"GET", "POST"}:
            if method == "GET":
                try:
                    data = parse_qs(env.get("QUERY_STRING", ""), max_num_fields=3)
                except ValueError:
                    data = {}
            else:
                data = self.form_data(env) if env.get("HTTP_ORIGIN") == self.origin else {}
            token = data.get("token", [""])[0]
            valid_token = TOKEN.fullmatch(token)
            pending = self.pending_action(token) if valid_token and method == "GET" else None
            if pending:
                body = page(f"""<p>毎日ニュースの配信{ACTIONS[pending]}を確定します。</p>
<form method="post" action="/confirm">
<input type="hidden" name="token" value="{html.escape(token)}">
<button>手続きを確定する</button></form>""")
            else:
                action = self.confirm(token) if valid_token and method == "POST" else None
                if action:
                    body = page(f'<p>配信の{ACTIONS[action]}が完了しました。</p><a href="/">配信ページへ</a>')
                else:
                    status, body = "400 Bad Request", page(
                        '<p>リンクは無効か、期限切れです。</p><a href="/">もう一度手続きする</a>'
                    )
        else:
            status = "404 Not Found"
        start_response(status, [
            ("Content-Type", kind),
            ("Cache-Control", "no-store"),
            ("Referrer-Policy", "no-referrer"),
            ("X-Content-Type-Options", "nosniff"),
            ("Content-Security-Policy", ("default-src 'none'; style-src 'unsafe-inline'; "
             "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")),
        ])
        return [body]


def create_app():
    mail = load_config().deliver
    if not (mail.smtp_host and mail.smtp_user and mail.smtp_password):
        raise ValueError("SMTP_HOST, SMTP_USER and SMTP_PASSWORD are required")
    if mail.smtp_port != 465 and not mail.smtp_starttls:
        raise ValueError("Confirmation mail requires TLS")

    def send(email, action, url):
        label = ACTIONS[action]
        message = EmailMessage()
        message["From"] = mail.sender or mail.smtp_user
        message["To"] = email
        message["Subject"] = f"【毎日ニュース】配信{label}の確認"
        message.set_content(
            f"配信の{label}を確定するには、1時間以内に下のリンクを開いてください。\n"
            f"{url}\n\n心当たりがなければ、このメールを無視してください。"
        )
        context = ssl.create_default_context()
        if mail.smtp_port == 465:
            client = smtplib.SMTP_SSL(mail.smtp_host, mail.smtp_port, timeout=15, context=context)
        else:
            client = smtplib.SMTP(mail.smtp_host, mail.smtp_port, timeout=15)
        with client:
            if mail.smtp_port != 465:
                client.starttls(context=context)
            client.login(mail.smtp_user, mail.smtp_password)
            client.send_message(message)

    db_path = Path(os.environ["SUBSCRIPTIONS_DB"])
    db_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    return SubscriptionPortal(
        db_path, os.environ["SUBSCRIPTIONS_ORIGIN"], os.environ["SUBSCRIPTIONS_READ_TOKEN"], send
    )
