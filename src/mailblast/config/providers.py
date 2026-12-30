"""Provider presets for SMTP and IMAP auto-configuration."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderPreset:
    key: str
    display_name: str
    smtp_host: str
    smtp_port: int
    smtp_security: str  # "STARTTLS" | "SSL" | "NONE"
    imap_host: str
    imap_port: int
    imap_security: str  # "SSL" | "STARTTLS" | "NONE"
    default_daily_limit: int
    auth_hint: str = ""


PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "gmail": ProviderPreset(
        key="gmail",
        display_name="Gmail / Google Workspace",
        smtp_host="smtp.gmail.com",
        smtp_port=587,
        smtp_security="STARTTLS",
        imap_host="imap.gmail.com",
        imap_port=993,
        imap_security="SSL",
        default_daily_limit=400,
        auth_hint="Requires a 16-character Google App Password (enable 2-Step Verification first).",
    ),
    "outlook": ProviderPreset(
        key="outlook",
        display_name="Outlook / Microsoft 365",
        smtp_host="smtp.office365.com",
        smtp_port=587,
        smtp_security="STARTTLS",
        imap_host="outlook.office365.com",
        imap_port=993,
        imap_security="SSL",
        default_daily_limit=400,
        auth_hint="Use an App Password if 2FA is enabled on your Microsoft account.",
    ),
    "zoho": ProviderPreset(
        key="zoho",
        display_name="Zoho Mail",
        smtp_host="smtp.zoho.com",
        smtp_port=587,
        smtp_security="STARTTLS",
        imap_host="imap.zoho.com",
        imap_port=993,
        imap_security="SSL",
        default_daily_limit=300,
        auth_hint="Use a Zoho App-Specific Password if Two-Factor Authentication is active.",
    ),
    "ses": ProviderPreset(
        key="ses",
        display_name="Amazon SES (SMTP Relay)",
        smtp_host="email-smtp.us-east-1.amazonaws.com",
        smtp_port=587,
        smtp_security="STARTTLS",
        imap_host="",
        imap_port=993,
        imap_security="SSL",
        default_daily_limit=5000,
        auth_hint="Enter your SES SMTP username and password. Leave IMAP blank for send-only relay.",
    ),
    "brevo": ProviderPreset(
        key="brevo",
        display_name="Brevo (SMTP Relay)",
        smtp_host="smtp-relay.brevo.com",
        smtp_port=587,
        smtp_security="STARTTLS",
        imap_host="",
        imap_port=993,
        imap_security="SSL",
        default_daily_limit=5000,
        auth_hint="Enter your Brevo login and SMTP key. Leave IMAP blank for send-only relay.",
    ),
    "custom": ProviderPreset(
        key="custom",
        display_name="Custom Domain (SMTP + IMAP)",
        smtp_host="",
        smtp_port=587,
        smtp_security="STARTTLS",
        imap_host="",
        imap_port=993,
        imap_security="SSL",
        default_daily_limit=500,
        auth_hint="Enter your mail server's SMTP and IMAP hostnames and ports.",
    ),
}
