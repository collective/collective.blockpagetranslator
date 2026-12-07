"""Named pages, translated from a shell with a translator of their own:

    translate-pages <zope.conf> <site path> <page path>... --translator google
        [--language fr] [--max-characters 100000]

To try a real translator on a few pages while the site's stays the stub (or
off): only the named pages are translated, into the site's machine languages
(or the one named), their machine-written blocks and fields sent again; a
person's are still theirs. Each page goes through the same path as a save
(page_translation), so nothing marks the result as different: the site's
sweep finds it up to date, until its source changes.

Everything is checked before anything is sent: the translator (Google's key),
the language, the pages, and the characters, against a cap. The site's sweep
claim is held for the run, so its timers don't write over the result.
"""

from collective.blockpagetranslator import settings
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from collective.blockpagetranslator.page_translation import in_site
from collective.blockpagetranslator.page_translation import translate_page
from plone import api
from plone.uuid.interfaces import IUUID

import argparse
import sys
import time


# Cloud Translation Basic, in US dollars, for the estimate printed; the
# characters counted are the HTML sent, so it errs high.
COST_PER_MILLION_CHARACTERS = 20.0
MAX_CHARACTERS = 100_000
# Each page's time, its languages side by side: long enough for Google's
# split requests and retries.
PAGE_SECONDS = 300.0


class Refused(Exception):
    """Nothing was sent: what was asked can't be done as asked."""


def _source(site, site_path: str, page_path: str):
    path = f"{site_path}/{page_path.strip('/')}".rstrip("/")
    page = site.unrestrictedTraverse(page_path.strip("/"), None)
    # Not one found by acquisition somewhere above the path.
    if page is None or "/".join(page.getPhysicalPath()) != path:
        raise Refused(f"{page_path}: no such page")
    if not translate.is_source(page):
        raise Refused(f"{page_path}: not a page in the site's default language")
    return page


def _check(site_path, pages, translator, language, max_characters):
    def check(site):
        try:
            translate_text = settings.by_name(translator)
        except KeyError as error:
            raise Refused(f"no translator {error.args[0]}") from None
        except settings.NoKey as error:
            raise Refused(f"{translator}: {error}") from None
        default = api.portal.get_registry_record("plone.default_language")
        machine = [code for code in settings.machine_languages() if code != default]
        if language is not None and language not in machine:
            raise Refused(
                f"{language} is not a machine language of this site: one of {machine}"
            )
        languages = [language] if language is not None else machine
        uids, characters = [], 0
        for page_path in pages:
            page = _source(site, site_path, page_path)
            for code in languages:
                planned = translate.plan(page, code, again=True)
                characters += sum(len(html) for _, html in planned.texts)
            uids.append(IUUID(page))
        if characters > max_characters:
            raise Refused(
                f"{characters} characters to send, over the cap of "
                f"{max_characters} (--max-characters)"
            )
        if not sweep.claim(site, time.time()):
            raise Refused("a sweep is translating this site: try again shortly")
        return translate_text, languages, uids, characters

    return in_site(site_path, check, commit=True)


def translate_pages(
    site_path: str,
    pages: list[str],
    *,
    translator: str,
    language: str | None = None,
    max_characters: int = MAX_CHARACTERS,
) -> dict:
    """Translate `pages` (paths in the site) with `translator`. Returns
    `{"translated": {page: [languages]}, "failed": {page: [languages]},
    "characters": n, "cost": dollars}`; raises Refused, with nothing sent,
    when it can't be done as asked."""
    translate_text, languages, uids, characters = _check(
        site_path, pages, translator, language, max_characters
    )
    translated, failed = {}, {}
    try:
        for page_path, uid in zip(pages, uids, strict=True):
            reports = translate_page(
                site_path,
                uid,
                deadline=time.monotonic() + PAGE_SECONDS,
                retry=True,
                translate_text=translate_text,
                languages=languages,
                again=True,
            )
            done = [code for code in languages if code in reports]
            missed = [code for code in languages if code not in reports]
            if done:
                translated[page_path] = done
            if missed:
                failed[page_path] = missed
    finally:
        in_site(site_path, sweep.release, commit=True)
    return {
        "translated": translated,
        "failed": failed,
        "characters": characters,
        "cost": characters * COST_PER_MILLION_CHARACTERS / 1_000_000,
    }


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="translate-pages",
        description="Translate named pages with a translator of their own.",
    )
    parser.add_argument("zope_conf")
    parser.add_argument("site", help="the site's path, e.g. /lecc")
    parser.add_argument(
        "pages", nargs="+", help="page paths in the site, e.g. /en/about-us"
    )
    parser.add_argument("--translator", required=True, help="e.g. google")
    parser.add_argument(
        "--language", help="one machine language (default: all the site's)"
    )
    parser.add_argument(
        "--max-characters",
        type=int,
        default=MAX_CHARACTERS,
        help=f"refuse a run sending more (default {MAX_CHARACTERS})",
    )
    return parser.parse_args(argv)


def main(argv: list[str] = sys.argv) -> int:
    """Exits 1 if a page could not be translated into a language, 2 if
    nothing was sent."""
    import Zope2
    from Zope2.Startup.run import make_wsgi_app

    options = parse(argv[1:])
    make_wsgi_app({}, options.zope_conf)
    Zope2.app()._p_jar.close()
    try:
        outcome = translate_pages(
            options.site,
            options.pages,
            translator=options.translator,
            language=options.language,
            max_characters=options.max_characters,
        )
    except Refused as error:
        print(f"refused, nothing sent: {error}", file=sys.stderr)
        return 2
    for page, languages in outcome["translated"].items():
        print(f"translated {page}: {', '.join(languages)}")
    for page, languages in outcome["failed"].items():
        print(f"FAILED {page}: {', '.join(languages)} (see the log)", file=sys.stderr)
    print(f"{outcome['characters']} characters sent, about USD {outcome['cost']:.2f}")
    return 1 if outcome["failed"] else 0
