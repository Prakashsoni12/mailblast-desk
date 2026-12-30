"""SMTP and IMAP connection testing utilities."""

from __future__ import annotations

import imaplib
import smtplib
import ssl
from dataclasses import dataclass


@dataclass
class ConnectionTestResult:
    smtp_ok: bool
    smtp_message: str
    imap_ok: bool
    imap_message: str

    @property
    def all_ok(self) -> bool:
        return self.smtp_ok and self.imap_ok


def test_smtp_connection(
    host: str,
    port: int,
    security: str,
    username: str,
    password: str,
    timeout: int = 12,
) -> tuple[bool, str]:
    """Verify SMTP reachability, TLS handshake, and authentication."""
    if not host.strip():
        return False, "SMTP host is empty."
    try:
        context = ssl.create_default_context()
        if security == "SSL":
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=context) as server:
                server.ehlo()
                server.login(username, password)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                server.ehlo()
                if security == "STARTTLS":
                    server.starttls(context=context)
                    server.ehlo()
                server.login(username, password)
        return True, f"SMTP connected and authenticated ({host}:{port})."
    except smtplib.SMTPAuthenticationError:
        return False, (
            "SMTP authentication failed. Check username/password or use an App Password if 2FA is enabled."
        )
    except Exception as exc:
        return False, f"SMTP error: {exc}"


def test_imap_connection(
    host: str,
    port: int,
    security: str,
    username: str,
    password: str,
    timeout: int = 12,
) -> tuple[bool, str]:
    """Verify IMAP reachability and authentication (optional for send-only relays)."""
    if not host.strip():
        return True, "IMAP skipped (send-only relay)."
    try:
        context = ssl.create_default_context()
        if security == "SSL":
            client = imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=timeout)
        else:
            client = imaplib.IMAP4(host, port, timeout=timeout)
            if security == "STARTTLS":
                client.starttls(ssl_context=context)
        try:
            client.login(username, password)
            status, _ = client.list()
            if status != "OK":
                return False, "IMAP login succeeded, but folder listing failed."
        finally:
            try:
                client.logout()
            except Exception:
                pass
        return True, f"IMAP connected and authenticated ({host}:{port})."
    except imaplib.IMAP4.error as exc:
        return False, f"IMAP authentication/protocol error: {exc}"
    except Exception as exc:
        return False, f"IMAP error: {exc}"


def test_account_connections(
    smtp_host: str,
    smtp_port: int,
    smtp_security: str,
    imap_host: str,
    imap_port: int,
    imap_security: str,
    username: str,
    password: str,
) -> ConnectionTestResult:
    """Test both SMTP and IMAP connections and return combined diagnostics."""
    smtp_ok, smtp_msg = test_smtp_connection(
        smtp_host, smtp_port, smtp_security, username, password
    )
    imap_ok, imap_msg = test_imap_connection(
        imap_host, imap_port, imap_security, username, password
    )
    return ConnectionTestResult(
        smtp_ok=smtp_ok,
        smtp_message=smtp_msg,
        imap_ok=imap_ok,
        imap_message=imap_msg,
    )
