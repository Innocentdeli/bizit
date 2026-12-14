"""The mailer sends through SMTP (e.g. Zoho) when configured, with TLS, and never crashes the caller."""
import smtplib

import organism.mailer as mailer


class FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.calls, self.sent = host, port, [], []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, pw):
        self.calls.append(("login", user))

    def send_message(self, msg):
        self.sent.append(msg)


def _configure(monkeypatch, port=465, secure=True):
    monkeypatch.setattr(mailer, "EMAIL_PROVIDER", "smtp")
    monkeypatch.setattr(mailer, "SMTP_HOST", "smtp.zoho.com")
    monkeypatch.setattr(mailer, "SMTP_PORT", port)
    monkeypatch.setattr(mailer, "SMTP_SECURE", secure)
    monkeypatch.setattr(mailer, "SMTP_USER", "hello@monigrot.com")
    monkeypatch.setattr(mailer, "SMTP_PASS", "app-password")
    monkeypatch.setattr(mailer, "FROM_EMAIL", "hello@monigrot.com")
    FakeSMTP.instances = []
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)


def test_sends_over_implicit_tls(monkeypatch):
    _configure(monkeypatch)
    assert mailer.send_transactional_email("ada@example.com", "Hi", "<p>Hello</p>", from_name="MoniGrot") is True
    s = FakeSMTP.instances[0]
    assert (s.host, s.port) == ("smtp.zoho.com", 465)
    assert s.calls == [("login", "hello@monigrot.com")]  # no STARTTLS on an SSL socket
    msg = s.sent[0]
    assert msg["From"] == "MoniGrot <hello@monigrot.com>" and msg["To"] == "ada@example.com"
    assert "<p>Hello</p>" in msg.as_string()


def test_uses_starttls_on_587(monkeypatch):
    _configure(monkeypatch, port=587, secure=False)
    assert mailer.send_transactional_email("ada@example.com", "Hi", "<p>x</p>") is True
    assert FakeSMTP.instances[0].calls[0] == "starttls"


def test_failure_returns_false_instead_of_raising(monkeypatch):
    _configure(monkeypatch)

    def boom(*a, **k):
        raise smtplib.SMTPAuthenticationError(535, b"Authentication Failed")

    monkeypatch.setattr(smtplib, "SMTP_SSL", boom)
    assert mailer.send_transactional_email("ada@example.com", "Hi", "<p>x</p>") is False


def test_unconfigured_sends_nothing(monkeypatch):
    monkeypatch.setattr(mailer, "EMAIL_PROVIDER", "")
    assert mailer.send_transactional_email("ada@example.com", "Hi", "<p>x</p>") is False
