"""Named pages, translated from a shell with a translator of their own:

    translate-pages <zope.conf> <site path> <page path>... --translator google
        [--language fr] [--max-characters 100000] [--dry-run]

To try a real translator on a few pages while the site's stays the stub (or
off): only the named pages are translated, into the site's machine languages
(or the one named), their machine-written blocks and fields sent again; a
person's are still theirs. Each page goes through the same path as a save
(page_translation), so nothing marks the result as different: the site's
sweep finds it up to date, until its source changes.

Everything is checked before anything is sent: the translator (Google's key),
the language, the pages, and the characters, against a cap. The site's sweep
claim is held for the whole run (`sweep.held`: renewed, and the web server
kept up if the site asks), so its sweep doesn't write over the result. A dry
run only counts: it needs no key, takes no claim, and sends and writes
nothing.
"""

from collective.blockpagetranslator import budget
from collective.blockpagetranslator import settings
from collective.blockpagetranslator import sweep
from collective.blockpagetranslator import translate
from collective.blockpagetranslator import wire
from collective.blockpagetranslator.page_translation import in_site
from collective.blockpagetranslator.page_translation import translate_page
from plone import api
from plone.uuid.interfaces import IUUID

import argparse
import sys
import time


# Cloud Translation Basic, in US dollars, for the estimate printed: the
# characters counted are those sent (wire.py), markup included, as Google
# bills them.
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


def _translator(name: str, dry_run: bool):
    """The translator `name`; None for a dry run with no key."""
    try:
        return settings.by_name(name)
    except KeyError as error:
        raise Refused(f"no translator {error.args[0]}") from None
    except settings.NoKey as error:
        if not dry_run:
            raise Refused(f"{name}: {error}") from None
        return None


def _languages(language: str | None) -> list[str]:
    default = api.portal.get_registry_record("plone.default_language")
    machine = [code for code in settings.machine_languages() if code != default]
    if language is not None and language not in machine:
        raise Refused(
            f"{language} is not a machine language of this site: one of {machine}"
        )
    return [language] if language is not None else machine


def _within_limits(translate_text, characters, max_characters, left) -> None:
    if characters > max_characters:
        raise Refused(
            f"{characters} characters to send, over the cap of "
            f"{max_characters} (--max-characters)"
        )
    if left is not None and not budget.is_free(translate_text) and characters > left:
        raise Refused(
            f"{characters} characters to send, over the {left} left this "
            f"month ({budget.SETTING})"
        )


def _check(site_path, pages, translator, language, max_characters, dry_run):
    """The translator, the languages, each page's uid and characters to send,
    and the month's budget left. Only reads. A dry run needs no key and isn't
    capped."""

    def check(site):
        translate_text = _translator(translator, dry_run)
        languages = _languages(language)
        uids, sizes = [], {}
        for page_path in pages:
            page = _source(site, site_path, page_path)
            sizes[page_path] = sum(
                wire.size(html)
                for code in languages
                for _, html in translate.plan(page, code, again=True).texts
            )
            uids.append(IUUID(page))
        left = budget.left(site)
        if not dry_run:
            _within_limits(translate_text, sum(sizes.values()), max_characters, left)
        return translate_text, languages, uids, sizes, left

    return in_site(site_path, check, commit=False)


def _outcome(sizes: dict, max_characters: int, **more) -> dict:
    characters = sum(sizes.values())
    return {
        **more,
        "pages": sizes,
        "characters": characters,
        "cost": characters * COST_PER_MILLION_CHARACTERS / 1_000_000,
        "over_cap": characters > max_characters,
    }


def translate_pages(
    site_path: str,
    pages: list[str],
    *,
    translator: str,
    language: str | None = None,
    max_characters: int = MAX_CHARACTERS,
    dry_run: bool = False,
) -> dict:
    """Translate `pages` (paths in the site) with `translator`. Returns
    `{"translated": {page: [languages]}, "failed": {page: [languages]},
    "given_up": {page: [languages]} (translate.apply's `failed`),
    "pages": {page: characters}, "characters": n, "cost": dollars,
    "over_cap": bool, "left": this month's budget before the run, or None}`;
    raises Refused, with nothing sent, when it can't be
    done as asked. `dry_run`: only the counts, nothing sent or written."""
    translate_text, languages, uids, sizes, left = _check(
        site_path, pages, translator, language, max_characters, dry_run
    )
    if dry_run:
        return _outcome(sizes, max_characters, translated={}, failed={}, left=left)
    translated, failed, given_up = {}, {}, {}
    try:
        with sweep.held(site_path):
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
                done = [
                    code
                    for code in languages
                    if code in reports and "given_up" not in reports[code]
                ]
                gave_up = [
                    code
                    for code in languages
                    if code in reports and "given_up" in reports[code]
                ]
                missed = [code for code in languages if code not in reports]
                if done:
                    translated[page_path] = done
                if gave_up:
                    given_up[page_path] = gave_up
                if missed:
                    failed[page_path] = missed
    except sweep.SiteBusy:
        raise Refused("a sweep is translating this site: try again shortly") from None
    return _outcome(
        sizes,
        max_characters,
        translated=translated,
        failed=failed,
        given_up=given_up,
        left=left,
    )


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="translate-pages",
        description="Translate named pages with a translator of their own.",
    )
    parser.add_argument("zope_conf")
    parser.add_argument("site", help="the site's path, e.g. /Plone")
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
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="count the characters and cost; send and write nothing",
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
            dry_run=options.dry_run,
        )
    except Refused as error:
        print(f"refused, nothing sent: {error}", file=sys.stderr)
        return 2
    for page, characters in outcome["pages"].items():
        print(f"{characters:>9} characters  {page}")
    if options.dry_run:
        cap = "over" if outcome["over_cap"] else "within"
        left = (
            "no monthly budget"
            if outcome["left"] is None
            else f"{outcome['left']} left this month"
        )
        print(
            f"dry run, nothing sent: {outcome['characters']} characters, "
            f"about USD {outcome['cost']:.2f}, {cap} the cap of "
            f"{options.max_characters}; {left}"
        )
        return 0
    for page, languages in outcome["translated"].items():
        print(f"translated {page}: {', '.join(languages)}")
    for page, languages in outcome["failed"].items():
        print(f"FAILED {page}: {', '.join(languages)} (see the log)", file=sys.stderr)
    print(f"{outcome['characters']} characters sent, about USD {outcome['cost']:.2f}")
    return 1 if outcome["failed"] else 0
