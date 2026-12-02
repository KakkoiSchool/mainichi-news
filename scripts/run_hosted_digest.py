"""Load confirmed subscribers privately and run the existing daily pipeline."""

import json
import os
from http.client import HTTPSConnection
from urllib.parse import urlsplit

from mainichi_news.config import load_config
from mainichi_news.pipeline import run_once


def get_recipients(origin, token):
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.hostname or origin != f"https://{parsed.netloc}":
        raise ValueError("Invalid subscription portal HTTPS origin")
    if parsed.username or parsed.password:
        raise ValueError("Unexpected credentials in subscription portal origin")
    connection = HTTPSConnection(parsed.hostname, parsed.port, timeout=20)
    try:
        connection.request("GET", "/internal/recipients", headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        })
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Subscription portal returned HTTP {response.status}")
        payload = response.read(1_000_001)
    finally:
        connection.close()
    if len(payload) > 1_000_000:
        raise ValueError("Subscription portal response is too large")
    recipients = json.loads(payload)
    if not isinstance(recipients, list) or not all(isinstance(item, str) for item in recipients):
        raise ValueError("Invalid subscription portal response")
    return recipients


if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cfg = load_config()
    origin = os.environ.get("SUBSCRIPTIONS_ORIGIN")
    if origin:
        try:
            cfg.deliver.recipients = get_recipients(origin, os.environ["SUBSCRIPTIONS_READ_TOKEN"])
        except (KeyError, OSError, ValueError, RuntimeError) as exc:
            raise SystemExit(f"Could not load subscribers ({type(exc).__name__})") from None
    raise SystemExit(run_once(cfg))
