"""Translators: a block's HTML and the source and target languages, to the
translated HTML, in the same order (translate.Translator). A translator that
can't translate raises: nothing is written, and the page stays stale for the
sweep."""

from lxml import html as lxml_html

import json
import logging
import os
import random
import time
import urllib.error
import urllib.request


logger = logging.getLogger("collective.blockpagetranslator")


class TranslatorError(Exception):
    """The translator could not translate the texts it was given."""


def _first_text(element):
    """The element at any depth whose text comes first, or None."""
    if element.text and element.text.strip():
        return element
    for child in element:
        found = _first_text(child)
        if found is not None:
            return found
    return None


def mark(htmls: list[str], prefix: str) -> list[str]:
    """Each field's first text with `prefix` before it, its markup as it is; a
    field marked translate="no" left alone. What a translator would change,
    made visible (the stub, and fake_google's answers)."""
    out = []
    for html in htmls:
        parts = []
        for element in lxml_html.fragments_fromstring(html):
            if isinstance(element, str):
                parts.append(f"{prefix}{element}" if element.strip() else element)
                continue
            if element.get("translate") != "no":
                first = _first_text(element)
                if first is not None:
                    first.text = f"{prefix}{first.text}"
            parts.append(lxml_html.tostring(element, encoding="unicode"))
        out.append("".join(parts))
    return out


def stub(htmls: list[str], source: str, target: str) -> list[str]:
    """A pseudo-translation, to try a site in a language without paying for
    one: each field's text marked `[<target>] ` (mark)."""
    return mark(htmls, f"[{target}] ")


stub.free = True  # budget.py: never counted or capped


# Google Cloud Translation Basic (v2). The URL can be set for a process, so a
# Plone started for end-to-end tests uses fake_google.py instead.
GOOGLE_URL = "https://translation.googleapis.com/language/translate/v2"
GOOGLE_URL_SETTING = "BLOCKPAGETRANSLATOR_GOOGLE_URL"
# Google's limits per request: at most 128 texts, and about 5 000 characters
# recommended (100 KB at most). A longer text is sent on its own.
GOOGLE_MAX_TEXTS = 128
GOOGLE_MAX_CHARACTERS = 5000
# Tries per request; a rate limit or a server error waits and tries again.
GOOGLE_ATTEMPTS = 4
GOOGLE_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
# Google's v2 answers a rate limit with 403 too, its reason saying so; any
# other 403 (a blocked or restricted key) is refused at once.
GOOGLE_RATE_LIMIT_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded"})
GOOGLE_TIMEOUT_SECONDS = 30
# A site's language that Google knows by another code: Plone's zh-hk is
# Traditional Chinese, which Google's v2 names zh-TW
# (https://cloud.google.com/translate/docs/languages).
GOOGLE_LANGUAGE_CODES = {"zh-hk": "zh-TW"}
# Google's Translation LLM, through the same v2 call: the model named in the
# body. Google bills the key's project whatever project the path names, but
# the path must name one: "-" is refused (400 Invalid Value).
GOOGLE_LLM_MODEL = "projects/any/locations/us-central1/models/general/translation-llm"
# The languages the Translation LLM answers, as Google's table "Translation
# LLM supported languages" names them (lowercased), those it calls
# experimental included: https://cloud.google.com/translate/docs/languages,
# 2026-12-18. Any other the LLM translator sends to the standard model, which
# knows more languages (Samoan, for one).
GOOGLE_LLM_LANGUAGES = frozenset(
    {
        "af", "am", "ar", "ar-sa", "az", "be", "bg", "bn", "bn-in", "bs",
        "bs-cyrl", "ca", "cs", "cy", "da", "de", "el", "en", "en-au",
        "en-ca", "en-gb", "en-nz", "en-ph", "en-us", "en-za", "es",
        "es-419", "es-ar", "es-cl", "es-co", "es-cr", "es-ec", "es-es",
        "es-gt", "es-hn", "es-ht", "es-mx", "es-ni", "es-pa", "es-pe",
        "es-pr", "es-py", "es-sv", "es-us", "es-uy", "es-ve", "et", "eu",
        "fa", "fi", "fil", "fr", "fr-ca", "fr-ch", "fy", "ga", "gd", "gl",
        "gn", "gu", "ha", "he", "hi", "hr", "hu", "hy", "id", "ig", "is",
        "it", "iw", "ja", "ka", "km", "kn", "ko", "ky", "lb", "ln", "lo",
        "lt", "lv", "mk", "ml", "mn", "mr", "ms", "mt", "my", "nb", "ne",
        "nl", "nl-be", "no", "or", "pa", "pa-pk", "pl", "pt", "pt-br",
        "pt-pt", "ro", "ru", "sk", "sl", "so", "sq", "sr", "sv", "sw", "ta",
        "te", "tg", "th", "tl", "tr", "uk", "ur", "uz", "vi", "zh", "zh-cn",
        "zh-hans", "zh-hant", "zh-hk", "zh-tw", "zu",
    }
)


def wait(seconds: float) -> None:
    time.sleep(seconds)


def _requests(htmls: list[str]) -> list[list[str]]:
    """The texts in order, grouped under Google's limits."""
    groups: list[list[str]] = []
    group: list[str] = []
    size = 0
    for html in htmls:
        if group and (
            len(group) == GOOGLE_MAX_TEXTS or size + len(html) > GOOGLE_MAX_CHARACTERS
        ):
            groups.append(group)
            group, size = [], 0
        group.append(html)
        size += len(html)
    if group:
        groups.append(group)
    return groups


def _error_details(error: urllib.error.HTTPError) -> tuple[str, set[str]]:
    """Google's message for an error answer (or its status's reason), and
    the reasons it gives."""
    try:
        answer = json.loads(error.read())["error"]
        message = answer["message"]
    except (ValueError, KeyError, TypeError):
        return str(error.reason), set()
    reasons = {
        item["reason"]
        for item in answer.get("errors", [])
        if isinstance(item, dict) and "reason" in item
    }
    return message, reasons


def _google_request(
    texts: list[str], source: str, target: str, key: str, model: str | None
) -> list[str]:
    url = os.environ.get(GOOGLE_URL_SETTING) or GOOGLE_URL
    request_body = {
        "q": texts,
        "source": source,
        "target": target,
        "format": "html",
    }
    if model is not None:
        request_body["model"] = model
    body = json.dumps(request_body).encode()
    for attempt in range(1, GOOGLE_ATTEMPTS + 1):
        request = urllib.request.Request(  # noqa: S310 (Google's URL, or a test's)
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json; charset=utf-8",
                # In a header, never the URL: URLs end up in logs.
                "X-Goog-Api-Key": key,
            },
        )
        try:
            with urllib.request.urlopen(  # noqa: S310 (a fixed https URL, or a test's)
                request, timeout=GOOGLE_TIMEOUT_SECONDS
            ) as response:
                payload = json.load(response)
            break
        except urllib.error.HTTPError as error:
            message, reasons = _error_details(error)
            problem = f"{error.code} {message}"
            rate_limited = error.code == 403 and reasons & GOOGLE_RATE_LIMIT_REASONS
            if error.code not in GOOGLE_RETRY_STATUSES and not rate_limited:
                raise TranslatorError(f"Google Translate refused: {problem}") from None
        except (urllib.error.URLError, TimeoutError) as error:
            problem = str(getattr(error, "reason", error))
        if attempt == GOOGLE_ATTEMPTS:
            raise TranslatorError(
                f"Google Translate failed {attempt} times, last: {problem}"
            )
        # Twice as long each time, with jitter so retries don't line up.
        wait(2 ** (attempt - 1) * random.uniform(1.0, 1.25))  # noqa: S311
    try:
        translated = [
            item["translatedText"] for item in payload["data"]["translations"]
        ]
    except (KeyError, TypeError):
        raise TranslatorError(
            "Google Translate answered without translations"
        ) from None
    if len(translated) != len(texts):
        raise TranslatorError(
            f"Google Translate answered {len(translated)} translations "
            f"for {len(texts)} texts"
        )
    logger.info(
        "google: %d text(s), %d characters, %s to %s",
        len(texts),
        sum(len(text) for text in texts),
        source,
        target,
    )
    return translated


def google(
    htmls: list[str], source: str, target: str, *, key: str, model: str | None = None
) -> list[str]:
    """Google Cloud Translation Basic (v2), with HTML: markup, `translate="no"`
    and attributes are Google's to keep. `key` is the site's
    (settings.translator); `model`, a model other than Google's standard one."""
    source = GOOGLE_LANGUAGE_CODES.get(source, source)
    target = GOOGLE_LANGUAGE_CODES.get(target, target)
    out: list[str] = []
    for texts in _requests(htmls):
        out += _google_request(texts, source, target, key, model)
    return out


def google_llm(htmls: list[str], source: str, target: str, *, key: str) -> list[str]:
    """Google's Translation LLM: billed for the characters sent and those
    answered, about three times slower than the standard model. A language
    it doesn't answer (GOOGLE_LLM_LANGUAGES) goes to the standard model, said
    in the log: sent to the LLM, every call for it would fail."""
    outside = [
        language
        for language in (source, target)
        if GOOGLE_LANGUAGE_CODES.get(language, language).lower() not in GOOGLE_LLM_LANGUAGES
    ]
    if outside:
        logger.info(
            "%s is not one of the Translation LLM's languages: %s to %s goes to Google's standard model",
            " and ".join(outside),
            source,
            target,
        )
        return google(htmls, source, target, key=key)
    return google(htmls, source, target, key=key, model=GOOGLE_LLM_MODEL)


TRANSLATORS = {"stub": stub, "google": google, "google-llm": google_llm}
# The translators that need the site's Google key.
KEYED = frozenset({"google", "google-llm"})
