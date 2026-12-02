# collective.blockpagetranslator

Machine translation for block-based pages (Volto blocks) in a site that uses
[plone.app.multilingual](https://github.com/plone/plone.app.multilingual).

When the page a translation is made from changes, its translations follow in
the background: the blocks whose text changed are translated, for every
language, and written back into each translation, field by field.
plone.app.multilingual translates one field at a time while an editor waits;
this translates whole pages, and keeps them translated.

## How it works

- **The text to translate is each block's `searchableText`, written as HTML.**
  An editor that knows the blocks' schemas writes it on save: each readable
  field is an element marked with `data-field` (its path within the block),
  and rich text keeps its inline markup. So this package needs no block
  schemas: it reads the HTML, and writes each translated piece back by its
  path.
- **Search reads the same value as text.** Until plone.restapi passes a
  block's `searchableText` through an HTML-to-text transform itself, this
  package does, before the value reaches any index (the catalog or an external
  one such as Elasticsearch).
- **A fingerprint per block** (a hash of its source HTML) says what changed
  since a translation was made. A result is written only if the source still
  has that fingerprint, so a job never overwrites an edit made while it ran.
  A block corrected by hand on a translation is marked for review rather than
  overwritten.
- **Translation runs in the background, never in the editor's save.** After a
  save commits, the item is queued (collective.taskqueue2, Huey); worker
  threads translate it and write each translation in its own short
  transaction. A periodic task requeues every block whose translation is
  stale, so an in-memory queue that is lost on restart only delays the work.
  The queue is a setting: in memory to begin with, Redis or SQLite when it
  must be durable on its own.
- **Translators** are named utilities: plone.app.multilingual's
  `IExternalTranslationService` where it is available (Google, and the
  services collective.translators adds), and a pseudo-localising translator
  for trying a site in a language before paying for one.

## Also

- Turning an existing site into a multilingual one: plone.app.multilingual's
  setup with the site's languages, the content moved into the default
  language's folder and pages already in another language into theirs, and
  every item's language kept.

## Setup

Install the profile (`collective.blockpagetranslator:default`) on the site.
Its settings are in the site's registry:

- `collective.blockpagetranslator.translator`: the translator, which turns
  machine translation on. `stub` marks each field `[<language>] `, to try a
  site in a language before paying for one. Empty: off.
- `collective.blockpagetranslator.machine_languages`: the languages pages are
  machine-translated into, from the site's default language. A language not
  listed is translated by people, or not at all.

The queue is the process's, set in the environment:

- `HUEY_TASKQUEUE_URL`: collective.taskqueue2's queue. `memory://` to begin
  with (a restart loses what was queued, and the sweep finds it again), or a
  Redis or SQLite URL. Always set it: without it, taskqueue2 opens a SQLite
  file in `/tmp` in every process.
- `HUEY_CONSUMER=1`, `HUEY_WORKERS`: the worker threads. Set them on the web
  instances' start command only, never in the app's environment: a script
  started with them never exits.

## Machine and manual translations

Translation starts from a page in the site's default language. A translation
it makes is marked machine, and only machine translations are written to:

- a translation a person made is manual, and never written to;
- an editor can take a machine translation over (it becomes manual), and hand
  it back (every block is translated afresh), or hand back one block they
  corrected;
- a block an editor corrected in a machine translation is kept, and flagged
  for review.

`@machine-translation` on any page of a translation group answers each
language's status (machine, manual or missing; the blocks to review; whether
machine translation has changes to make), and takes a POST
`{"action": "take-over" | "hand-back" | "hand-back-block", "language": …, "block": …}`.

## Status

Under development: nothing here is released yet. Done so far: search reads a
block's HTML `searchableText` as text (an override of plone.restapi's blocks
text extender, in `overrides.zcml`).
