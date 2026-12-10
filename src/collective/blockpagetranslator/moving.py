"""Renaming and moving a translation where its source's translation belongs,
whatever that folder's types allow.

A translation goes where its source's goes (translate._add_translation makes
it there). A folder of files under a page, or in a language folder, is there
by an import that doesn't check the types a folder allows; Zope's rename and
paste do (`_verifyObjectPaste`), so a translation named from its translated
title, or moved after its source, would be refused ("Disallowed subobject
type"). `move` is OFS's `manage_renameObject` (and plone.folder's, which keeps
the item's position), step for step, into any folder, without that check.
"""

from Acquisition import aq_base
from Acquisition import aq_inner
from Acquisition import aq_parent
from OFS.event import ObjectWillBeMovedEvent
from zope.container.contained import notifyContainerModified
from zope.event import notify
from zope.lifecycleevent import ObjectMovedEvent


def move(obj, target, new_id: str):
    """`obj`, moved into `target` as `new_id` (a rename when `target` is
    its folder, keeping its position there), with the events a rename or a
    cut and paste sends. Returns it, in `target`."""
    source = aq_parent(aq_inner(obj))
    old_id = obj.getId()
    if source.getPhysicalPath() == target.getPhysicalPath() and old_id == new_id:
        return obj
    rename = source.getPhysicalPath() == target.getPhysicalPath()
    position = source.getObjectPosition(old_id) if rename else None
    obj._notifyOfCopyTo(target, op=1)
    notify(ObjectWillBeMovedEvent(obj, source, old_id, target, new_id))
    source._delObject(old_id, suppress_events=True)
    ob = aq_base(obj)
    ob._setId(new_id)
    target._setObject(new_id, ob, set_owner=0, suppress_events=True)
    ob = target._getOb(new_id)
    notify(ObjectMovedEvent(ob, source, old_id, target, new_id))
    notifyContainerModified(source)
    if not rename:
        notifyContainerModified(target)
    ob._postCopy(target, op=1)
    if position is not None:
        target.moveObjectToPosition(new_id, position, suppress_events=True)
        ob.reindexObject(idxs=["getObjPositionInParent"])
    return ob
