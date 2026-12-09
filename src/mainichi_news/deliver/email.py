"""SMTP delivery (multipart/alternative: text + HTML)."""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from html import escape

from ..config import Config, ConfigError
from ..models import Digest


class EmailDeliverer:
    name = "email"

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg

    @property
    def enabled(self) -> bool:
        return self.cfg.deliver.email_enabled

    def build_message(self, digest: Digest, subject: str, markdown: str, html: str) -> EmailMessage:
        cfg = self.cfg.deliver
        message = EmailMessage()
        message["Subject"] = f"{cfg.subject_prefix}{subject}"
        message["From"] = formataddr(("毎日ニュース", cfg.sender or cfg.smtp_user))
        message["To"] = "undisclosed-recipients:;" if cfg.recipients else cfg.to
        message["Date"] = formatdate(localtime=True)
        message["Message-ID"] = make_msgid(domain="mainichi-news.local")
        message.set_content(markdown)
        message.add_alternative(html, subtype="html")
        return message

    def send(self, digest: Digest, subject: str, markdown: str, html: str) -> str:
        cfg = self.cfg.deliver
        if not cfg.email_enabled:
            raise ConfigError("SMTP_HOST と送信先(to)を設定してください")
        if not cfg.smtp_user or not cfg.smtp_password:
            raise ConfigError("SMTP_USER / SMTP_PASSWORD が未設定です")

        message = self.build_message(digest, subject, markdown, html)
        envelope = {"to_addrs": cfg.envelope_recipients} if cfg.recipients else {}
        def deliver(smtp):
            smtp.login(cfg.smtp_user, cfg.smtp_password)
            if not cfg.unsubscribe_links:
                return smtp.send_message(message, **envelope)
            refused = {}
            for address in cfg.envelope_recipients:
                link = cfg.unsubscribe_links[address.casefold()]
                footer = f'<p><a href="{escape(link, quote=True)}">配信解除</a></p>'
                body, closing, tail = html.rpartition("</body>")
                personalized_html = body + footer + closing + tail if closing else html + footer
                personal = self.build_message(
                    digest, subject, f"{markdown}\n\n配信解除: {link}", personalized_html
                )
                personal["List-Unsubscribe"] = f"<{link}>"
                try:
                    refused.update(smtp.send_message(personal, to_addrs=[address]))
                except smtplib.SMTPRecipientsRefused as exc:
                    refused.update(exc.recipients)
            if len(refused) == len(cfg.envelope_recipients):
                raise smtplib.SMTPRecipientsRefused(refused)
            return refused

        context = ssl.create_default_context()
        try:
            if cfg.smtp_port == 465:
                with smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, timeout=30, context=context) as smtp:
                    refused = deliver(smtp)
            else:
                with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=30) as smtp:
                    smtp.ehlo()
                    if cfg.smtp_starttls:
                        smtp.starttls(context=context)
                        smtp.ehlo()
                    refused = deliver(smtp)
        except (smtplib.SMTPException, OSError) as exc:
            if cfg.recipients:
                raise ConfigError(f"メール送信に失敗: {type(exc).__name__}") from exc
            raise ConfigError(f"メール送信に失敗: {exc}") from exc
        if cfg.recipients:
            accepted = len(envelope["to_addrs"]) - len(refused)
            return f"email:accepted={accepted},refused={len(refused)}"
        return f"email:{cfg.to}"
