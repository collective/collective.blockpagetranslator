"""Building a Plone site in a test."""

from contextlib import contextmanager

import gc


@contextmanager
def a_site():
    """No garbage collection while a site is built.

    Each change to a content type generates its schema again, equal (by its
    name) to the one before, which is garbage by then. Collected between the
    new one's making and its first use, the old one takes its namesake's entry
    out of zope.interface's weak dictionary of dependents, and building the
    site fails with a KeyError: now and then, at any test that builds one."""
    gc.disable()
    try:
        yield
    finally:
        gc.enable()
