from io import BytesIO
from urllib.parse import urlencode, urlsplit

from mainichi_news.subscriptions import SubscriptionPortal


def test_subscribe_and_unsubscribe_require_email_confirmation(tmp_path, monkeypatch):
    import json

    from mainichi_news import subscriptions

    now = 2000
    monkeypatch.setattr(subscriptions.time, "time", lambda: now)
    sent = []
    origin = "https://news.example.com"
    secret = "read-token-" * 4
    app = SubscriptionPortal(
        tmp_path / "subscribers.sqlite3", origin, secret, lambda *mail: sent.append(mail)
    )

    def request(method, path, data=None, auth=""):
        url = urlsplit(path)
        encoded = urlencode(data or {}).encode()
        result = []
        body = b"".join(app({
            "REQUEST_METHOD": method,
            "PATH_INFO": url.path,
            "QUERY_STRING": url.query,
            "HTTP_AUTHORIZATION": auth,
            "HTTP_ORIGIN": origin,
            "CONTENT_TYPE": "application/x-www-form-urlencoded",
            "CONTENT_LENGTH": str(len(encoded)),
            "wsgi.input": BytesIO(encoded),
        }, lambda status, headers: result.append(status)))
        return result[0], body

    endpoint = "/internal/recipients"
    address = "learner@example.net"
    auth = f"Bearer {secret}"
    assert request("GET", endpoint)[0] == "404 Not Found"
    request("POST", "/request", {"email": address, "action": "subscribe"})
    request("POST", "/request", {"email": address, "action": "subscribe"})
    assert len(sent) == 1
    link = sent[-1][2]
    assert request("GET", link)[0] == "200 OK"
    assert json.loads(request("GET", endpoint, auth=auth)[1]) == []
    assert request("POST", "/confirm", {"token": urlsplit(link).query[6:]})[0] == "200 OK"
    assert request("POST", "/confirm", {"token": urlsplit(link).query[6:]})[0] == "400 Bad Request"
    assert json.loads(request("GET", endpoint, auth=auth)[1]) == [address]

    now += 301
    request("POST", "/request", {"email": address, "action": "unsubscribe"})
    assert sent[-1][1] == "unsubscribe"
    assert json.loads(request("GET", endpoint, auth=auth)[1]) == [address]
    assert request("POST", "/confirm", {"token": urlsplit(sent[-1][2]).query[6:]})[0] == "200 OK"
    assert json.loads(request("GET", endpoint, auth=auth)[1]) == []
