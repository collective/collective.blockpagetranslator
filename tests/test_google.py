"""The Google translator: Cloud Translation Basic (v2), called with HTML.

Against the package's fake of Google's v2 endpoint on localhost
(fake_google.py): no test calls Google.
The key is plone.app.multilingual's "Google Translation API Key"
(plone.google_translation_key), so a site has one place for it.
"""

from collective.blockpagetranslator import budget
from collective.blockpagetranslator import settings
from collective.blockpagetranslator import translators
from collective.blockpagetranslator.fake_google import FakeGoogle
from plone import api

from datetime import datetime
from datetime import timedelta
from datetime import timezone
from email.utils import format_datetime

import logging
import pytest


KEY = "test-key-1234"


@pytest.fixture
def google(monkeypatch):
    monkeypatch.delenv(translators.GOOGLE_URL_SETTING, raising=False)
    with FakeGoogle() as fake:
        monkeypatch.setattr(translators, "GOOGLE_URL", fake.url)
        waits = []
        monkeypatch.setattr(translators, "wait", waits.append)
        fake.waits = waits
        yield fake


def test_every_text_is_sent_as_html_with_the_languages_and_the_key(google):
    out = translators.google(["<p>One</p>", "<p>Two</p>"], "en", "fr", key=KEY)

    assert out == ["<p>fr:One</p>", "<p>fr:Two</p>"]
    (request,) = google.requests
    assert request["body"] == {
        "q": ["<p>One</p>", "<p>Two</p>"],
        "source": "en",
        "target": "fr",
        "format": "html",
    }
    assert request["headers"]["X-Goog-Api-Key"] == KEY
    assert KEY not in request["path"]


def _answered_by(model: str) -> tuple[int, dict, dict]:
    return (
        200,
        {"data": {"translations": [{"translatedText": "<p>ar</p>", "model": model}]}},
        {},
    )


def test_a_translation_by_another_model_than_asked_for_is_logged(google, caplog):
    """Google may answer with another model than the one asked for (one
    retired, or not offered for the language): what's written is that one's,
    and given up by the one asked for."""
    google.replies.append(
        _answered_by("projects/1234/locations/us-central1/models/general/nmt")
    )
    with caplog.at_level(logging.WARNING):
        assert translators.google_llm(["<p>One</p>"], "en", "ar", key=KEY) == [
            "<p>ar</p>"
        ]
    assert "general/nmt" in caplog.text
    assert "general/translation-llm" in caplog.text


def test_the_model_asked_for_under_the_project_s_number_is_the_same(google, caplog):
    google.replies.append(
        _answered_by(
            "projects/1234/locations/us-central1/models/general/translation-llm"
        )
    )
    with caplog.at_level(logging.WARNING):
        translators.google_llm(["<p>One</p>"], "en", "ar", key=KEY)
    assert "model" not in caplog.text


def test_google_s_translation_llm_is_the_same_call_naming_its_model(google):
    """Google's Translation LLM answers the same v2 call, with the model named:
    any project in its path, the key's project is billed."""
    out = translators.google_llm(["<p>One</p>"], "en", "ar", key=KEY)

    assert out == ["<p>ar:One</p>"]
    (request,) = google.requests
    assert request["body"] == {
        "q": ["<p>One</p>"],
        "source": "en",
        "target": "ar",
        "format": "html",
        "model": translators.GOOGLE_LLM_MODEL,
    }
    assert request["headers"]["X-Goog-Api-Key"] == KEY


def test_a_language_the_llm_does_not_know_goes_to_the_standard_model(google, caplog):
    """Samoan is in Google's standard model only: the LLM translator sends it
    there rather than have every call fail (and be counted) for it."""
    with caplog.at_level(logging.INFO, logger=translators.logger.name):
        out = translators.google_llm(["<p>One</p>"], "en", "sm", key=KEY)

    assert out == ["<p>sm:One</p>"]
    (request,) = google.requests
    assert "model" not in request["body"]
    assert "sm is not one of the Translation LLM's languages" in caplog.text


def test_the_llm_s_languages_are_matched_as_google_names_them(google):
    """Plone's codes are lowercase, Google's table has zh-TW: zh-hk is asked
    for as zh-TW, one of the LLM's, and Spanish (es) is too."""
    translators.google_llm(["<p>One</p>"], "en", "zh-hk", key=KEY)
    translators.google_llm(["<p>One</p>"], "en", "es", key=KEY)

    assert [r["body"].get("model") for r in google.requests] == [
        translators.GOOGLE_LLM_MODEL
    ] * 2


def test_the_llm_s_languages_include_those_google_calls_experimental():
    """Serbian is 'Experimental support' in Google's table: the LLM answers it."""
    assert "sr" in translators.GOOGLE_LLM_LANGUAGES
    assert "sm" not in translators.GOOGLE_LLM_LANGUAGES
    assert "ko" in translators.GOOGLE_LLM_LANGUAGES


def test_a_call_refused_part_way_says_what_google_had_taken(google):
    """Two requests, the second refused: the first's characters are billed,
    and the error says so, so the budget gives back only the rest."""
    first = "<p>" + "a" * 4990 + "</p>"
    google.reply(200, {"data": {"translations": [{"translatedText": "<p>fr</p>"}]}})
    google.error(400, "Bad Request")

    with pytest.raises(translators.TranslatorError) as raised:
        translators.google([first, "<p>Two</p>"], "en", "fr", key=KEY)

    assert len(google.requests) == 2
    assert raised.value.sent == len(first)


def test_traditional_chinese_for_hong_kong_is_asked_for_as_google_names_it(google):
    """Plone's zh-hk has no code of its own at Google: its Traditional
    Chinese is zh-TW (cloud.google.com/translate/docs/languages)."""
    out = translators.google(["<p>One</p>"], "en", "zh-hk", key=KEY)

    assert out == ["<p>zh-TW:One</p>"]
    (request,) = google.requests
    assert request["body"]["target"] == "zh-TW"


def test_the_endpoint_can_be_set_for_a_process(monkeypatch):
    """So a Plone a CI starts can use the fake (fake_google.py)."""
    with FakeGoogle() as fake:
        monkeypatch.setenv(translators.GOOGLE_URL_SETTING, fake.url)

        out = translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert out == ["<p>fr:One</p>"]
    assert len(fake.requests) == 1


def test_many_texts_are_sent_in_requests_of_at_most_128(google):
    texts = [f"<p>{n}</p>" for n in range(300)]

    out = translators.google(texts, "en", "fr", key=KEY)

    assert out == [text.replace("<p>", "<p>fr:", 1) for text in texts]
    assert [len(r["body"]["q"]) for r in google.requests] == [128, 128, 44]


def test_long_texts_are_sent_in_requests_of_about_5000_characters(google):
    texts = ["<p>" + "a" * 2000 + "</p>" for _ in range(4)]

    out = translators.google(texts, "en", "fr", key=KEY)

    assert out == [text.replace("<p>", "<p>fr:", 1) for text in texts]
    assert [len(r["body"]["q"]) for r in google.requests] == [2, 2]


def test_a_text_longer_than_a_request_is_sent_on_its_own(google):
    texts = ["<p>short</p>", "<p>" + "a" * 6000 + "</p>", "<p>short</p>"]

    out = translators.google(texts, "en", "fr", key=KEY)

    assert out == [text.replace("<p>", "<p>fr:", 1) for text in texts]
    assert [len(r["body"]["q"]) for r in google.requests] == [1, 1, 1]


def test_a_rate_limit_or_server_error_is_tried_again_after_a_wait(google):
    google.error(429, "Rate Limit Exceeded")
    google.error(503, "Service Unavailable")

    out = translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert out == ["<p>fr:One</p>"]
    assert len(google.requests) == 3
    assert len(google.waits) == 2
    assert google.waits[0] < google.waits[1]


def _forbidden(reason: str, message: str) -> dict:
    """A 403 as Google's v2 writes it: the reason says which kind."""
    return {
        "error": {
            "code": 403,
            "message": message,
            "errors": [{"message": message, "domain": "usageLimits", "reason": reason}],
        }
    }


def test_a_rate_limit_google_answers_as_403_is_tried_again_after_a_wait(google):
    # Google's v2 answers a per-user or per-minute limit with 403, not 429.
    google.reply(403, _forbidden("userRateLimitExceeded", "User Rate Limit Exceeded"))
    google.reply(403, _forbidden("rateLimitExceeded", "Rate Limit Exceeded"))

    out = translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert out == ["<p>fr:One</p>"]
    assert len(google.requests) == 3
    assert len(google.waits) == 2


def test_a_rate_limit_with_retry_after_waits_as_long_as_google_asks(google, caplog):
    """Google's quotas are per minute: a retry a second later meets the same
    limit. Its Retry-After says when to come back, in seconds."""
    google.error(429, "Rate Limit Exceeded", headers={"Retry-After": "2"})
    google.reply(
        403,
        _forbidden("userRateLimitExceeded", "User Rate Limit Exceeded"),
        headers={"Retry-After": "3"},
    )

    with caplog.at_level(logging.INFO, logger=translators.logger.name):
        out = translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert out == ["<p>fr:One</p>"]
    assert google.waits == [2, 3]
    assert "rate limited, waiting 2s (Retry-After)" in caplog.text


def test_retry_after_as_a_date_is_waited_until(google):
    when = datetime.now(timezone.utc) + timedelta(seconds=10)
    google.error(
        429,
        "Rate Limit Exceeded",
        headers={"Retry-After": format_datetime(when, usegmt=True)},
    )

    translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    (waited,) = google.waits
    assert 8 <= waited <= 11


def test_a_retry_after_longer_than_a_page_can_wait_fails_at_once(google):
    """A page has PAGE_SECONDS: a call asleep past its deadline would still
    send when it woke, and be billed for a result nobody uses."""
    google.error(429, "Rate Limit Exceeded", headers={"Retry-After": "120"})

    with pytest.raises(translators.TranslatorBusy, match="asked to wait 120s"):
        translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert google.waits == []
    assert len(google.requests) == 1


def test_a_rate_limit_without_retry_after_is_logged_and_backed_off(google, caplog):
    google.error(429, "Rate Limit Exceeded")

    with caplog.at_level(logging.INFO, logger=translators.logger.name):
        translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    (waited,) = google.waits
    assert 1 <= waited <= 1.25
    assert "rate limited with no Retry-After" in caplog.text


def test_another_403_raises_at_once(google):
    google.reply(403, _forbidden("forbidden", "Requests from this API are blocked."))

    with pytest.raises(
        translators.TranslatorAccountError, match="403 Requests from this API"
    ):
        translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert len(google.requests) == 1


def test_one_that_keeps_failing_raises_after_the_last_attempt(google):
    for _ in range(translators.GOOGLE_ATTEMPTS):
        google.error(503, "Service Unavailable")

    # Busy: it may well work later, so the sweep leaves it for its next pass.
    with pytest.raises(translators.TranslatorBusy, match="Service Unavailable"):
        translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert len(google.requests) == translators.GOOGLE_ATTEMPTS


def test_a_failure_says_everything_google_said_about_it(google):
    # The message alone can be as bare as "LLM translation failed": why is in
    # the rest of Google's answer, and a failed request's only record is the log.
    for _ in range(translators.GOOGLE_ATTEMPTS):
        google.error(
            500,
            "LLM translation failed.",
            status="INTERNAL",
            errors=[{"reason": "backendError", "domain": "global"}],
            details=[
                {
                    "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                    "reason": "RESPONSE_BLOCKED",
                    "metadata": {"category": "SAFETY"},
                }
            ],
        )

    with pytest.raises(translators.TranslatorError) as raised:
        translators.google(["<p>One</p>"], "en", "bn", key=KEY)

    said = str(raised.value)
    assert "500 LLM translation failed." in said
    assert "INTERNAL" in said
    assert "backendError" in said
    assert "RESPONSE_BLOCKED" in said
    assert "SAFETY" in said


def test_a_failure_google_did_not_write_as_json_says_what_came_back(google):
    # A proxy in front of Google answers in HTML: its text is the only clue.
    google.reply_raw(502, b"<html><body>upstream connect error</body></html>")

    with pytest.raises(translators.TranslatorError) as raised:
        translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert "upstream connect error" in str(raised.value)


@pytest.mark.parametrize("code", [500, 502, 504])
def test_a_server_error_that_doesn_t_say_it_is_temporary_is_not_tried_again(
    google, code
):
    # Only 503 (and a rate limit) says "later": a 500 can be Google failing on
    # these texts, every time (an LLM translation that always fails).
    google.error(code, "LLM translation failed.")

    with pytest.raises(translators.TranslatorError) as raised:
        translators.google(["<p>One</p>"], "en", "bn", key=KEY)

    assert type(raised.value) is translators.TranslatorError
    assert len(google.requests) == 1
    assert google.waits == []


def test_google_out_of_reach_is_busy(google, monkeypatch):
    # Nothing listens on the discard port: no connection, so nothing was sent.
    monkeypatch.setenv(translators.GOOGLE_URL_SETTING, "http://127.0.0.1:9/")

    with pytest.raises(translators.TranslatorBusy):
        translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert len(google.waits) == translators.GOOGLE_ATTEMPTS - 1


@pytest.mark.parametrize(
    "code, error",
    [
        (401, {"message": "Request had invalid authentication credentials."}),
        (
            400,
            {
                "message": "API key not valid. Please pass a valid API key.",
                "status": "INVALID_ARGUMENT",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "API_KEY_INVALID",
                    }
                ],
            },
        ),
    ],
)
def test_a_key_or_account_problem_is_the_account_s(google, code, error):
    # Not this page's: every page would fail the same, so the sweep stops.
    google.reply(code, {"error": {"code": code, **error}})

    with pytest.raises(translators.TranslatorAccountError):
        translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert len(google.requests) == 1


def test_a_call_failing_part_way_keeps_its_kind(google):
    # Two requests: the first translated, the second unavailable every time.
    texts = ["<p>" + "a" * 4000 + "</p>", "<p>" + "b" * 4000 + "</p>"]
    google.reply(200, {"data": {"translations": [{"translatedText": "x"}]}})
    for _ in range(translators.GOOGLE_ATTEMPTS):
        google.error(503, "Service Unavailable")

    with pytest.raises(translators.TranslatorBusy) as raised:
        translators.google(texts, "en", "fr", key=KEY)

    assert raised.value.sent == len(texts[0])


def test_another_client_error_raises_at_once_with_google_s_message(google):
    google.error(400, "API key not valid. Please pass a valid API key.")

    with pytest.raises(translators.TranslatorError) as raised:
        translators.google(["<p>One</p>"], "en", "fr", key=KEY)

    assert "API key not valid" in str(raised.value)
    assert KEY not in str(raised.value)
    assert len(google.requests) == 1
    assert google.waits == []


def test_a_reply_missing_translations_raises_rather_than_writing_nothing(google):
    google.reply(200, {"data": {"translations": [{"translatedText": "fr:one"}]}})

    with pytest.raises(translators.TranslatorError):
        translators.google(["<p>One</p>", "<p>Two</p>"], "en", "fr", key=KEY)


def test_the_characters_sent_are_logged(google, caplog):
    caplog.set_level(logging.INFO, logger="collective.blockpagetranslator")

    translators.google(["<p>One</p>", "<p>Two</p>"], "en", "fr", key=KEY)

    assert "20 characters" in caplog.text
    assert KEY not in caplog.text


@pytest.fixture
def site(multilingual):
    portal = multilingual["portal"]
    api.portal.set_registry_record(
        "collective.blockpagetranslator.translator", "google"
    )
    return portal


def test_a_site_s_google_translator_uses_plone_app_multilingual_s_key(site, google):
    api.portal.set_registry_record("plone.google_translation_key", KEY)

    translate = settings.translator()

    assert translate(['<div data-field="title">One</div>'], "en", "fr") == [
        '<div data-field="title">fr:One</div>'
    ]
    assert google.requests[0]["headers"]["X-Goog-Api-Key"] == KEY


def test_a_site_s_google_translator_is_sent_only_what_translating_needs(site, google):
    """Google bills every character sent, markup included: where each piece
    goes back stays here (wire.py)."""
    api.portal.set_registry_record("plone.google_translation_key", KEY)
    html = (
        '<div data-field="value" data-format="slate">'
        '<p data-slate="0">Some <strong data-slate="1">bold</strong></p></div>'
    )

    (out,) = settings.translator()([html], "en", "fr")

    assert google.requests[0]["body"]["q"] == ["<p>Some <strong s=1>bold</strong></p>"]
    assert out == html.replace(">Some ", ">fr:Some ")


def test_a_site_s_llm_translator_uses_the_same_key(site, google):
    api.portal.set_registry_record(
        "collective.blockpagetranslator.translator", "google-llm"
    )
    api.portal.set_registry_record("plone.google_translation_key", KEY)

    translate = settings.translator()

    assert translate(['<div data-field="title">One</div>'], "en", "ar") == [
        '<div data-field="title">ar:One</div>'
    ]
    (request,) = google.requests
    assert request["headers"]["X-Goog-Api-Key"] == KEY
    assert request["body"]["model"] == translators.GOOGLE_LLM_MODEL
    assert not budget.is_free(translate)


def test_with_no_key_the_llm_translator_is_off_too(site, caplog):
    api.portal.set_registry_record(
        "collective.blockpagetranslator.translator", "google-llm"
    )
    caplog.set_level(logging.WARNING, logger="collective.blockpagetranslator")

    assert settings.translator() is None
    assert "plone.google_translation_key" in caplog.text


def test_with_no_key_machine_translation_is_off_and_says_why(site, caplog):
    caplog.set_level(logging.WARNING, logger="collective.blockpagetranslator")

    assert settings.translator() is None
    assert "plone.google_translation_key" in caplog.text


def test_the_stub_needs_no_key_and_costs_nothing(site):
    api.portal.set_registry_record("collective.blockpagetranslator.translator", "stub")

    translate = settings.translator()

    assert budget.is_free(translate)
    assert translate(['<div data-field="title">One</div>'], "en", "fr") == [
        '<div data-field="title">[fr] One</div>'
    ]


def test_the_fake_translates_inside_each_field_as_google_does(google):
    # Text outside the markup isn't a field's: the package refuses it, so a
    # fake answering that way couldn't be used end to end.
    html = (
        '<div data-field="title">Title</div>'
        '<div data-field="body"><p>Some <strong>bold</strong> words</p></div>'
        '<div data-field="name" translate="no">ACME</div>'
    )

    (out,) = translators.google([html], "en", "fr", key=KEY)

    assert out == (
        '<div data-field="title">fr:Title</div>'
        '<div data-field="body"><p>fr:Some <strong>bold</strong> words</p></div>'
        '<div data-field="name" translate="no">ACME</div>'
    )
