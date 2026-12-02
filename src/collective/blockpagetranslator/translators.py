"""Translators: a block's HTML and the source and target languages, to the
translated HTML, in the same order (translate.Translator)."""

from lxml import html as lxml_html


def _first_text(element):
    """The element at any depth whose text comes first, or None."""
    if element.text and element.text.strip():
        return element
    for child in element:
        found = _first_text(child)
        if found is not None:
            return found
    return None


def stub(htmls: list[str], source: str, target: str) -> list[str]:
    """A pseudo-translation, to try a site in a language without paying for
    one: each field's text marked `[<target>] `, its markup as it is. A field
    marked translate="no" is left alone."""
    out = []
    for html in htmls:
        parts = []
        for element in lxml_html.fragments_fromstring(html):
            if element.get("translate") != "no":
                first = _first_text(element)
                if first is not None:
                    first.text = f"[{target}] {first.text}"
            parts.append(lxml_html.tostring(element, encoding="unicode"))
        out.append("".join(parts))
    return out


TRANSLATORS = {"stub": stub}
