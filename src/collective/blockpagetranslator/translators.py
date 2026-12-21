"""Translators: a block's HTML and the source and target languages, to the
translated HTML, in the same order (translate.Translator). A translator that
can't translate raises: nothing is written, and the page stays stale for the
sweep."""

from datetime import datetime
from datetime import timezone
from email.utils import parsedate_to_datetime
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
    """The translator could not translate the texts it was given. `sent`:
    the characters of them Google had already taken (and bills) when it
    failed, a call of several requests failing part way."""

    def __init__(self, message: str, *, sent: int = 0):
        super().__init__(message)
        self.sent = sent


class TranslatorBusy(TranslatorError):
    """The translator said, or plainly was, unavailable for now: a rate limit,
    an unavailable service, no connection. The same texts may well translate
    later."""


class TranslatorAccountError(TranslatorError):
    """The translator refused the account, not the texts (a key not valid,
    blocked or not allowed the API): every page would fail the same way."""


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
# Only what says "later" is tried again: a rate limit, and 503, "temporarily
# unable to handle the request" (RFC 9110). A 500 says only that Google
# failed: it can fail on the same texts every time (an LLM translation that
# always fails), so it is never assumed to pass.
GOOGLE_TEMPORARY_STATUSES = frozenset({503})
# The account's problems, not the texts': a key that isn't valid (400 with
# this reason), no credentials (401), a key blocked or not allowed the API
# (a 403 that isn't a rate limit).
GOOGLE_ACCOUNT_REASONS = frozenset({"API_KEY_INVALID", "keyInvalid"})
# Google's v2 answers a rate limit with 403 too, its reason saying so; any
# other 403 (a blocked or restricted key) is refused at once.
GOOGLE_RATE_LIMIT_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded"})
GOOGLE_TIMEOUT_SECONDS = 30
# The longest a call waits for a rate limit, Retry-After's and its own waits
# together: less than a sweep page's PAGE_SECONDS (60). A call asleep past its
# page's deadline would still send when it woke, billed for a result unused.
GOOGLE_MAX_RETRY_AFTER_SECONDS = 50
# A site's language that Google knows by another code: Plone's zh-hk is
# Traditional Chinese, which Google's v2 names zh-TW
# (https://cloud.google.com/translate/docs/languages).
GOOGLE_LANGUAGE_CODES = {"zh-hk": "zh-TW"}
# The languages Google's standard model translates, every code Google's table
# "Neural Machine Translation model" gives each (lowercased): Google publishes
# them at https://cloud.google.com/translate/docs/languages, 2026-12-18. A
# language in neither this nor the LLM's (Tongan, for one) can't be
# translated by Google at all: the site leaves it out (page_translation).
GOOGLE_LANGUAGES = frozenset({
    "ab",
    "ace",
    "ach",
    "af",
    "ak",
    "alz",
    "am",
    "ar",
    "as",
    "awa",
    "ay",
    "az",
    "ba",
    "ban",
    "bbc",
    "be",
    "bem",
    "bew",
    "bg",
    "bho",
    "bik",
    "bm",
    "bn",
    "br",
    "bs",
    "bts",
    "btx",
    "bua",
    "ca",
    "ceb",
    "cgg",
    "chm",
    "ckb",
    "cnh",
    "co",
    "crh",
    "crs",
    "cs",
    "cv",
    "cy",
    "da",
    "de",
    "din",
    "doi",
    "dov",
    "dv",
    "dz",
    "ee",
    "el",
    "en",
    "eo",
    "es",
    "et",
    "eu",
    "fa",
    "ff",
    "fi",
    "fil",
    "fj",
    "fr",
    "fr-ca",
    "fr-fr",
    "fy",
    "ga",
    "gaa",
    "gd",
    "gl",
    "gn",
    "gom",
    "gu",
    "ha",
    "haw",
    "he",
    "hi",
    "hil",
    "hmn",
    "hr",
    "hrx",
    "ht",
    "hu",
    "hy",
    "id",
    "ig",
    "ilo",
    "is",
    "it",
    "iw",
    "ja",
    "jv",
    "jw",
    "ka",
    "kk",
    "km",
    "kn",
    "ko",
    "kri",
    "ktu",
    "ku",
    "ky",
    "la",
    "lb",
    "lg",
    "li",
    "lij",
    "lmo",
    "ln",
    "lo",
    "lt",
    "ltg",
    "luo",
    "lus",
    "lv",
    "mai",
    "mak",
    "mg",
    "mi",
    "min",
    "mk",
    "ml",
    "mn",
    "mni-mtei",
    "mr",
    "ms",
    "ms-arab",
    "mt",
    "my",
    "ne",
    "new",
    "nl",
    "no",
    "nr",
    "nso",
    "nus",
    "ny",
    "oc",
    "om",
    "or",
    "pa",
    "pa-arab",
    "pag",
    "pam",
    "pap",
    "pl",
    "ps",
    "pt",
    "pt-br",
    "pt-pt",
    "qu",
    "rn",
    "ro",
    "rom",
    "ru",
    "rw",
    "sa",
    "scn",
    "sd",
    "sg",
    "shn",
    "si",
    "sk",
    "sl",
    "sm",
    "sn",
    "so",
    "sq",
    "sr",
    "ss",
    "st",
    "su",
    "sv",
    "sw",
    "szl",
    "ta",
    "te",
    "tet",
    "tg",
    "th",
    "ti",
    "tk",
    "tl",
    "tn",
    "tr",
    "ts",
    "tt",
    "ug",
    "uk",
    "ur",
    "uz",
    "vi",
    "xh",
    "yi",
    "yo",
    "yua",
    "yue",
    "zh",
    "zh-cn",
    "zh-tw",
    "zu",
})
# Google's Translation LLM, through the same v2 call: the model named in the
# body. Google bills the key's project whatever project the path names, but
# the path must name one: "-" is refused (400 Invalid Value).
GOOGLE_LLM_MODEL = "projects/any/locations/us-central1/models/general/translation-llm"
# The languages the Translation LLM answers, as Google's table "Translation
# LLM supported languages" names them (lowercased), those it calls
# experimental included: https://cloud.google.com/translate/docs/languages,
# 2026-12-18. Any other the LLM translator sends to the standard model, which
# knows more languages (Samoan, for one).
GOOGLE_LLM_LANGUAGES = frozenset({
    "af",
    "am",
    "ar",
    "ar-sa",
    "az",
    "be",
    "bg",
    "bn",
    "bn-in",
    "bs",
    "bs-cyrl",
    "ca",
    "cs",
    "cy",
    "da",
    "de",
    "el",
    "en",
    "en-au",
    "en-ca",
    "en-gb",
    "en-nz",
    "en-ph",
    "en-us",
    "en-za",
    "es",
    "es-419",
    "es-ar",
    "es-cl",
    "es-co",
    "es-cr",
    "es-ec",
    "es-es",
    "es-gt",
    "es-hn",
    "es-ht",
    "es-mx",
    "es-ni",
    "es-pa",
    "es-pe",
    "es-pr",
    "es-py",
    "es-sv",
    "es-us",
    "es-uy",
    "es-ve",
    "et",
    "eu",
    "fa",
    "fi",
    "fil",
    "fr",
    "fr-ca",
    "fr-ch",
    "fy",
    "ga",
    "gd",
    "gl",
    "gn",
    "gu",
    "ha",
    "he",
    "hi",
    "hr",
    "hu",
    "hy",
    "id",
    "ig",
    "is",
    "it",
    "iw",
    "ja",
    "ka",
    "km",
    "kn",
    "ko",
    "ky",
    "lb",
    "ln",
    "lo",
    "lt",
    "lv",
    "mk",
    "ml",
    "mn",
    "mr",
    "ms",
    "mt",
    "my",
    "nb",
    "ne",
    "nl",
    "nl-be",
    "no",
    "or",
    "pa",
    "pa-pk",
    "pl",
    "pt",
    "pt-br",
    "pt-pt",
    "ro",
    "ru",
    "sk",
    "sl",
    "so",
    "sq",
    "sr",
    "sv",
    "sw",
    "ta",
    "te",
    "tg",
    "th",
    "tl",
    "tr",
    "uk",
    "ur",
    "uz",
    "vi",
    "zh",
    "zh-cn",
    "zh-hans",
    "zh-hant",
    "zh-hk",
    "zh-tw",
    "zu",
})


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


# How much of an answer that isn't Google's JSON (a proxy's error page) a
# message carries: enough to recognise it.
GOOGLE_RAW_ERROR_CHARACTERS = 300


def _error_details(error: urllib.error.HTTPError) -> tuple[str, set[str]]:
    """Everything Google's error answer says, for the log: its message, status,
    reasons and details; or, for an answer that isn't Google's JSON, its text.
    And the reasons it gives."""
    raw = error.read()
    try:
        answer = json.loads(raw)["error"]
        message = answer["message"]
    except (ValueError, KeyError, TypeError):
        text = " ".join(raw.decode("utf-8", "replace").split())
        said = text[:GOOGLE_RAW_ERROR_CHARACTERS] or str(error.reason)
        return f"{said} (not Google's JSON)", set()
    reasons = {
        item["reason"]
        for item in [*answer.get("errors", []), *answer.get("details", [])]
        if isinstance(item, dict) and "reason" in item
    }
    said = [message]
    if answer.get("status"):
        said.append(f"status {answer['status']}")
    if reasons:
        said.append(f"reasons {', '.join(sorted(reasons))}")
    if answer.get("details"):
        details = json.dumps(answer["details"], ensure_ascii=False, sort_keys=True)
        said.append(f"details {details}")
    return "; ".join(said), reasons


def _retry_after(error: urllib.error.HTTPError) -> float | None:
    """The seconds Google's Retry-After asks for (RFC 9110: seconds, or an
    HTTP date), or None without one."""
    value = error.headers.get("Retry-After") if error.headers is not None else None
    if value is None:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        raise TranslatorError(
            f"Google Translate sent an unreadable Retry-After: {value!r}"
        ) from None
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def _refused(error: urllib.error.HTTPError, waited: float) -> tuple[str, float | None]:
    """What an HTTP error from Google means for the next attempt: the problem
    to report, and the seconds its Retry-After asks (None: back off as usual).
    Raises when there is no next attempt: a refusal, or a wait longer than a
    page can take."""
    message, reasons = _error_details(error)
    problem = f"{error.code} {message}"
    rate_limited = error.code == 429 or (
        error.code == 403 and bool(reasons & GOOGLE_RATE_LIMIT_REASONS)
    )
    if (
        error.code in (401, 403) and not rate_limited
    ) or reasons & GOOGLE_ACCOUNT_REASONS:
        raise TranslatorAccountError(
            f"Google Translate refused the account: {problem}"
        ) from None
    if error.code not in GOOGLE_TEMPORARY_STATUSES and not rate_limited:
        raise TranslatorError(f"Google Translate failed: {problem}") from None
    if not rate_limited:
        return problem, None
    asked = _retry_after(error)
    if asked is None:
        logger.info("google: rate limited with no Retry-After (%s)", problem)
    elif waited + asked > GOOGLE_MAX_RETRY_AFTER_SECONDS:
        raise TranslatorBusy(
            f"Google Translate is rate limited and asked to wait {asked:g}s, "
            f"more than a page can: {problem}"
        ) from None
    return problem, asked


def _model_name(model: str) -> str:
    """A model's name, after its path's `/models/`: Google may answer with the
    project's number where it was asked with any id."""
    return model.split("/models/", 1)[-1]


def _check_model(asked: str, translations: list[dict]) -> None:
    """Log a translation Google made with another model than `asked`: written
    as it is (it is a translation), but the site's translator id
    (settings.translator_id) names the model asked for."""
    answered = {item["model"] for item in translations if "model" in item}
    for model in sorted(answered):
        if _model_name(model) != _model_name(asked):
            logger.warning("google: asked for model %s, answered by %s", asked, model)


def _translated(payload, texts: list[str], model: str | None) -> list[str]:
    """Google's translations of `texts`, one each, from its answer."""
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
    if model is not None:
        _check_model(model, payload["data"]["translations"])
    return translated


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
    waited = 0.0
    for attempt in range(1, GOOGLE_ATTEMPTS + 1):
        asked: float | None = None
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
            problem, asked = _refused(error, waited)
        except (urllib.error.URLError, TimeoutError) as error:
            reason = getattr(error, "reason", error)
            if isinstance(reason, TimeoutError):
                # Sent, and no answer in time: Google may time out on these
                # texts every time, as it may fail on them.
                raise TranslatorError(
                    f"Google Translate didn't answer in {GOOGLE_TIMEOUT_SECONDS}s"
                ) from None
            problem = str(reason)
        if attempt == GOOGLE_ATTEMPTS:
            raise TranslatorBusy(
                f"Google Translate failed {attempt} times, last: {problem}"
            )
        if asked is not None:
            logger.info("google: rate limited, waiting %gs (Retry-After)", asked)
            seconds = asked
        else:
            # Twice as long each time, with jitter so retries don't line up.
            seconds = 2 ** (attempt - 1) * random.uniform(1.0, 1.25)  # noqa: S311
        waited += seconds
        wait(seconds)
    translated = _translated(payload, texts, model)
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
    sent = 0
    for texts in _requests(htmls):
        try:
            out += _google_request(texts, source, target, key, model)
        except TranslatorError as error:
            raise type(error)(str(error), sent=sent) from error
        sent += sum(len(text) for text in texts)
    return out


def _google_knows(language: str) -> bool:
    """Whether Google's standard model translates `language`, a site's code."""
    return GOOGLE_LANGUAGE_CODES.get(language, language).lower() in GOOGLE_LANGUAGES


google.knows = _google_knows


def google_llm(htmls: list[str], source: str, target: str, *, key: str) -> list[str]:
    """Google's Translation LLM: billed for the characters sent and those
    answered, about three times slower than the standard model. A language
    it doesn't answer (GOOGLE_LLM_LANGUAGES) goes to the standard model, said
    in the log: sent to the LLM, every call for it would fail."""
    outside = [
        language
        for language in (source, target)
        if GOOGLE_LANGUAGE_CODES.get(language, language).lower()
        not in GOOGLE_LLM_LANGUAGES
    ]
    if outside:
        logger.info(
            "%s is not one of the Translation LLM's languages: "
            "%s to %s goes to Google's standard model",
            " and ".join(outside),
            source,
            target,
        )
        return google(htmls, source, target, key=key)
    return google(htmls, source, target, key=key, model=GOOGLE_LLM_MODEL)


# The LLM's languages and, sent to the standard model, the rest of Google's
# (collective/collective.blockpagetranslator#59).
google_llm.knows = _google_knows

TRANSLATORS = {"stub": stub, "google": google, "google-llm": google_llm}
# The model each asks for (settings.translator_id). Google's v2 is sent none
# for its standard model, whatever that is.
MODELS = {"stub": "stub", "google": "standard", "google-llm": GOOGLE_LLM_MODEL}
# The translators that need the site's Google key.
KEYED = frozenset({"google", "google-llm"})
