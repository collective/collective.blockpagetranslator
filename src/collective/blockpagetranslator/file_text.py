"""A File's search text, its file's text extracted once for every item that
shares the file.

A File's translations share its stored file (translate.py), and each is
catalogued. plone.app.contenttypes' indexer (`SearchableText_file`) runs the
file through portal_transforms (pdftotext, or Tika through ftw.tika) each time
any of them is indexed, without an object to cache the text on, so a PDF in 9
languages was extracted 9 times, and again on every reindex.

This is that indexer, with the file's blob passed to `convertTo` as the object
the text is cached on, as ftw.tika's README describes: every item sharing the
file finds the text the first of them extracted. portal_transforms keeps it in
memory (`_v_transform_cache`) for `max_sec_in_cache` (an hour by default), in
each process: a restart, or a reindex an hour later, extracts again. A new file
is a new blob, so it is extracted afresh.

Registered in overrides.zcml in place of plone.app.contenttypes', under its
name. Otherwise as plone.app.contenttypes indexes a File: with no file, or no
way to text, its title, description and subjects; a file the transform can't
read is logged and indexed without its text.
"""

from plone.app.contenttypes.indexers import _unicode_save_string_concat
from plone.app.contenttypes.indexers import SearchableText
from plone.app.contenttypes.interfaces import IFile
from plone.indexer import indexer
from plone.rfc822.interfaces import IPrimaryFieldInfo
from Products.CMFCore.utils import getToolByName
from Products.PortalTransforms.libtransforms.utils import MissingBinary
from ZODB.POSException import ConflictError

import logging


logger = logging.getLogger(__name__)


@indexer(IFile)
def SearchableText_file(obj) -> str:
    value = IPrimaryFieldInfo(obj).value
    if value is None:
        return SearchableText(obj)
    transforms = getToolByName(obj, "portal_transforms")
    if transforms._findPath(value.contentType, "text/plain") is None:
        return SearchableText(obj)
    try:
        transformed = transforms.convertTo(
            "text/plain",
            value.data,
            mimetype=value.contentType,
            filename=value.filename,
            object=value._blob,
        )
    except MissingBinary:
        return SearchableText(obj)
    except ConflictError:
        raise
    except Exception:
        # As plone.app.contenttypes: a file the transform can't read is
        # indexed without its text, not left out of the catalog.
        logger.exception("Can't convert the file of %s to text", obj.absolute_url())
        return SearchableText(obj)
    if not transformed:
        return SearchableText(obj)
    return _unicode_save_string_concat(SearchableText(obj), transformed.getData())
