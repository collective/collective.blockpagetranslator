"""Machine translation for block-based pages in plone.app.multilingual."""

__version__ = "1.0.0a1.dev0"

# The settings that are the same in every language, marked when Plone starts,
# as plone.app.multilingual marks its own.
from collective.blockpagetranslator import language_independent  # noqa: F401

# Which text fields aren't words (and the event settings among them),
# marked when Plone starts too.
from collective.blockpagetranslator import fields  # noqa: F401
