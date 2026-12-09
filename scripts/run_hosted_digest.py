"""Publish the day's digest and deliver to confirmed subscribers."""

import hashlib
import hmac
import json
import logging
import os
import re
from http.client import HTTPSConnection
from urllib.parse import urlsplit

from mainichi_news.config import load_config
from mainichi_news.pipeline import run_once


def portal_request(origin, token, method, path, *, payload=None, status=200):
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or origin != f"https://{parsed.netloc}"):
        raise ValueError("Invalid subscription portal HTTPS origin")
    connection = HTTPSConnection(parsed.hostname, parsed.port, timeout=20)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    try:
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        if response.status != status:
            raise RuntimeError(f"Subscription portal returned HTTP {response.status}")
        data = response.read(1_000_001)
    finally:
        connection.close()
    if len(data) > 1_000_000:
        raise ValueError("Subscription portal response is too large")
    return data


def get_subscribers(origin, token):
    response = json.loads(portal_request(origin, token, "GET", "/internal/recipients"))
    if isinstance(response, dict):
        records = response.get("subscribers")
        if not isinstance(records, list):
            raise TypeError("Invalid subscription portal response")
    elif isinstance(response, list):
        records = response
        if all(isinstance(record, str) for record in records):
            return None, records
    else:
        raise TypeError("Invalid subscription portal response")
    links = {}
    for record in records:
        if (not isinstance(record, dict) or not isinstance(record.get("email"), str)
                or not isinstance(record.get("token"), str)
                or not re.fullmatch(r"[a-f0-9]{64}", record["token"])):
            raise ValueError("Invalid subscription portal record")
        links[record["email"]] = f"{origin}/unsubscribe?token={record['token']}"
    return links, None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cfg = load_config()
    origin = os.environ.get("SUBSCRIPTIONS_ORIGIN")
    if not origin:
        raise SystemExit(run_once(cfg))
    try:
        token = os.environ.get("SUBSCRIPTIONS_READ_TOKEN") or hmac.new(
            os.environ["SMTP_PASSWORD"].encode(),
            b"mainichi-news:subscriptions:v1",
            hashlib.sha256,
        ).hexdigest()
        links, legacy = get_subscribers(origin, token)
    except (KeyError, OSError, TypeError, ValueError, RuntimeError) as exc:
        raise SystemExit(f"Could not load subscribers ({type(exc).__name__})") from None
    if legacy is not None:
        cfg.deliver.recipients = legacy
        raise SystemExit(run_once(cfg))
    cfg.deliver.to = ""
    subscribers = links
    cfg.deliver.recipients = list(subscribers)
    cfg.deliver.unsubscribe_links = {email: link for email, link in subscribers.items()}

    def publish(day, digest, markdown):
        try:
            portal_request(
                origin, token, "PUT", "/internal/digest", status=204,
                payload={"day": day.isoformat(), "subject": digest.subject, "markdown": markdown},
            )
        except (OSError, ValueError, RuntimeError) as exc:
            raise SystemExit(f"Could not publish digest ({type(exc).__name__})") from None

    raise SystemExit(run_once(cfg, publish=publish))
