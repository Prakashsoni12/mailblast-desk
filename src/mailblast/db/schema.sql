-- MailBlast Desk SQLite Schema (v1)

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    label            TEXT NOT NULL,
    display_name     TEXT NOT NULL,
    email            TEXT NOT NULL UNIQUE,
    username         TEXT NOT NULL,
    provider_preset  TEXT NOT NULL DEFAULT 'custom',
    smtp_host        TEXT NOT NULL,
    smtp_port        INTEGER NOT NULL DEFAULT 587,
    smtp_security    TEXT NOT NULL DEFAULT 'STARTTLS',
    imap_host        TEXT NOT NULL DEFAULT '',
    imap_port        INTEGER NOT NULL DEFAULT 993,
    imap_security    TEXT NOT NULL DEFAULT 'SSL',
    auth_type        TEXT NOT NULL DEFAULT 'password',
    daily_limit      INTEGER NOT NULL DEFAULT 400,
    sent_today       INTEGER NOT NULL DEFAULT 0,
    quota_reset_date TEXT,
    is_default       INTEGER NOT NULL DEFAULT 0,
    signature_html   TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS folders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id   INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    remote_name  TEXT NOT NULL,
    role         TEXT NOT NULL,
    uid_validity INTEGER,
    last_uid     INTEGER DEFAULT 0,
    UNIQUE(account_id, remote_name)
);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    folder_id       INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
    uid             INTEGER,
    message_id      TEXT,
    in_reply_to     TEXT,
    subject         TEXT,
    sender          TEXT,
    recipients_to   TEXT,
    recipients_cc   TEXT,
    body_text       TEXT,
    body_html       TEXT,
    date_utc        TEXT NOT NULL,
    is_read         INTEGER NOT NULL DEFAULT 0,
    is_bounce       INTEGER NOT NULL DEFAULT 0,
    has_attachments INTEGER NOT NULL DEFAULT 0,
    is_pinned       INTEGER NOT NULL DEFAULT 0,
    is_starred      INTEGER NOT NULL DEFAULT 0,
    is_flagged      INTEGER NOT NULL DEFAULT 0,
    category        TEXT NOT NULL DEFAULT 'primary',
    campaign_id     INTEGER,
    UNIQUE(folder_id, uid)
);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    subject, sender, recipients_to, body_text,
    content='messages', content_rowid='id'
);

CREATE TABLE IF NOT EXISTS attachments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    filename   TEXT NOT NULL,
    mime_type  TEXT,
    size_bytes INTEGER,
    local_path TEXT
);

CREATE TABLE IF NOT EXISTS templates (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL UNIQUE,
    subject_tpl  TEXT NOT NULL,
    html_body    TEXT NOT NULL,
    placeholders TEXT NOT NULL DEFAULT '[]',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS campaigns (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id         INTEGER NOT NULL REFERENCES accounts(id),
    template_id        INTEGER REFERENCES templates(id),
    name               TEXT NOT NULL,
    subject_tpl        TEXT NOT NULL,
    html_body          TEXT NOT NULL,
    status             TEXT NOT NULL DEFAULT 'draft',
    scheduled_at       TEXT,
    delay_min_sec      INTEGER NOT NULL DEFAULT 5,
    delay_max_sec      INTEGER NOT NULL DEFAULT 15,
    common_attachments TEXT NOT NULL DEFAULT '[]',
    track_opens        INTEGER NOT NULL DEFAULT 0,
    tracking_base_url  TEXT,
    created_at         TEXT NOT NULL,
    started_at         TEXT,
    completed_at       TEXT
);

CREATE TABLE IF NOT EXISTS campaign_recipients (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id     INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    email           TEXT NOT NULL,
    name            TEXT,
    custom_fields   TEXT NOT NULL DEFAULT '{}',
    attachment_path TEXT,
    status          TEXT NOT NULL DEFAULT 'queued',
    message_id_hdr  TEXT,
    error_message   TEXT,
    bounce_reason   TEXT,
    sent_at         TEXT,
    bounced_at      TEXT,
    replied_at      TEXT,
    retry_count     INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_recipients_queue ON campaign_recipients(campaign_id, status);
CREATE INDEX IF NOT EXISTS idx_recipients_msgid ON campaign_recipients(message_id_hdr);

CREATE TABLE IF NOT EXISTS unsubscribe_list (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    email              TEXT NOT NULL UNIQUE,
    reason             TEXT,
    source_campaign_id INTEGER,
    created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS send_logs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id  INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    recipient_id INTEGER,
    email        TEXT NOT NULL DEFAULT '',
    event        TEXT NOT NULL,
    smtp_code    INTEGER,
    detail       TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_send_logs_campaign ON send_logs(campaign_id, id DESC);

CREATE TABLE IF NOT EXISTS calendar_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_date  TEXT NOT NULL,
    event_time  TEXT NOT NULL DEFAULT '',
    title       TEXT NOT NULL,
    notes       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_calendar_events_date ON calendar_events(event_date);
