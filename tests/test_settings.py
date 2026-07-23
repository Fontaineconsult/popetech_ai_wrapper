"""Offline tests for the Settings resource and its agent/CLI plumbing.

The PUT payload shapes here mirror what the official web app sends
(``PUT settings?type=...`` with the form fields as the body), confirmed from
app.pope.tech's compiled JS. No network is required.
"""

from __future__ import annotations

import pytest

from pope_tech import PopeTechClient, SafeModeError, ValidationError
from pope_tech.agent import Agent

from test_smoke import FakeResponse, FakeSession


EMAILS_VALUE = {
    "report_subject": "Old subject [date]",
    "report_body": "Old body",
    "invite_subject": "Welcome!",
    "invite_message": "Hello there",
    "support_team_name": "ATI",
    "support_team_email": "access@example.edu",
}

SETTINGS_ENVELOPE = {
    "data": {
        "emails": {"key": "emails", "value": EMAILS_VALUE},
        "default_timezone": {"key": "default_timezone", "value": "America/Denver"},
    }
}


def make_client(responses, **kwargs):
    client = PopeTechClient(token="test-token", default_org="test-org", **kwargs)
    session = FakeSession(responses if isinstance(responses, list) else [responses])
    client.http.session = session
    return client, session


# -- payload shape ---------------------------------------------------------


def test_update_sends_type_as_query_param():
    client, session = make_client(FakeResponse(body={"data": []}))
    client.settings.update("email-reports", {"report_subject": "S", "report_body": "B"})
    method, url, kwargs = session.calls[0]
    assert method == "PUT"
    assert url.endswith("/organizations/test-org/settings")
    assert kwargs["params"] == {"type": "email-reports"}
    assert kwargs["json"] == {"report_subject": "S", "report_body": "B"}


def test_get_returns_single_setting_value():
    client, _ = make_client(FakeResponse(body=SETTINGS_ENVELOPE))
    assert client.settings.get("emails") == EMAILS_VALUE


def test_update_report_email_prefills_missing_field():
    client, session = make_client(
        [FakeResponse(body=SETTINGS_ENVELOPE), FakeResponse(body={"data": []})]
    )
    client.settings.update_report_email(subject="New subject")
    method, _, kwargs = session.calls[-1]
    assert method == "PUT"
    assert kwargs["json"] == {
        "report_subject": "New subject",
        "report_body": "Old body",  # untouched field carried over
    }


def test_update_report_email_validates_lengths():
    client, session = make_client(FakeResponse(body={}))
    with pytest.raises(ValidationError):
        client.settings.update_report_email(subject="x" * 256, body="ok")
    with pytest.raises(ValidationError):
        client.settings.update_report_email(subject="ok", body="x" * 501)
    assert session.calls == []  # rejected before any network call


def test_update_invite_email_prefills_missing_fields():
    client, session = make_client(
        [FakeResponse(body=SETTINGS_ENVELOPE), FakeResponse(body={"data": []})]
    )
    client.settings.update_invite_email(message="New message")
    _, _, kwargs = session.calls[-1]
    assert kwargs["json"] == {
        "invite_subject": "Welcome!",
        "invite_message": "New message",
        "support_team_name": "ATI",
        "support_team_email": "access@example.edu",
    }


def test_update_features_accepts_mapping():
    client, session = make_client(FakeResponse(body={"data": []}))
    client.settings.update_features({"pdf_scanning": 1})
    _, url, kwargs = session.calls[0]
    assert url.endswith("/organizations/test-org/settings/features")
    assert kwargs["json"] == {"features": [{"key": "pdf_scanning", "value": 1}]}


# -- safety ----------------------------------------------------------------


def test_safe_mode_blocks_settings_update():
    client, session = make_client(FakeResponse(body={}), safe_mode=True)
    with pytest.raises(SafeModeError):
        client.settings.update("email-reports", {"report_subject": "S"})
    assert session.calls == []


def test_read_only_agent_blocks_settings_write():
    client, _ = make_client(FakeResponse(body=SETTINGS_ENVELOPE), safe_mode=True)
    agent = Agent(client=client)
    assert agent.org_settings(key="emails") == EMAILS_VALUE  # reads fine
    with pytest.raises(SafeModeError):
        agent.update_setting("email-reports", {"report_subject": "S"})


# -- agent trimming --------------------------------------------------------


def test_org_settings_elides_large_blobs():
    envelope = {
        "data": {
            "shibboleth": {"key": "shibboleth", "value": {"idp_cert": "x" * 2000}},
            "emails": {"key": "emails", "value": EMAILS_VALUE},
        }
    }
    client, _ = make_client(FakeResponse(body=envelope))
    out = Agent(client=client).org_settings()
    assert out["shibboleth"]["idp_cert"] == "<elided>"
    assert out["emails"]["report_subject"] == "Old subject [date]"
