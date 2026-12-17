"""The site's machine languages, in plone.restapi's `@site`.

An editor's admin offers to create a translation only in a language people
translate: the package makes a machine language's itself. So the admin needs
the machine languages, and `@site` is what it reads as it starts. The registry
record itself is Manager-only (`@registry`).

As the package itself reads them: none while machine translation is off (no
translator, or Google with no key), and never the default language, whose
pages are the sources. `@site` is public and read on every page, so a setting
the package can't make sense of must not break it.
"""

from plone import api

import pytest
import requests
import transaction


KEY = "collective.blockpagetranslator.machine_languages"


@pytest.fixture
def site(multilingual_server):
    url = f"http://{multilingual_server['host']}:{multilingual_server['port']}"
    portal = multilingual_server["portal"]
    return {"url": f"{url}/{portal.getId()}", "portal": portal}


def site_info(site) -> requests.Response:
    """`@site` as a visitor's browser asks for it: anonymously."""
    return requests.get(
        f"{site['url']}/@site",
        headers={"Accept": "application/json"},
        timeout=30,
    )


def settings(**records):
    for name, value in records.items():
        api.portal.set_registry_record(f"collective.blockpagetranslator.{name}", value)
    transaction.commit()


def test_site_says_which_languages_are_machine_translated(site):
    response = site_info(site)

    assert response.status_code == 200
    assert response.json()[KEY] == ["fr"]


def test_none_while_machine_translation_is_off(site):
    settings(translator="")

    assert site_info(site).json()[KEY] == []


def test_never_the_default_language(site):
    settings(machine_languages=["en", "fr"])

    assert site_info(site).json()[KEY] == ["fr"]


def test_a_translator_it_does_not_know_does_not_break_the_site(site):
    settings(translator="no-such-translator")

    response = site_info(site)

    assert response.status_code == 200
    assert response.json()[KEY] == []
