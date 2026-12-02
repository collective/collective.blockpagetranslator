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

Settings are environment variables:

- `BLOCKPAGETRANSLATOR_TRANSLATOR`: the translator, which turns translation
  on. `stub` marks each field `[<language>] `, to try a site in a language
  before paying for one. With none set, nothing is translated.
- `HUEY_TASKQUEUE_URL`: collective.taskqueue2's queue. `memory://` to begin
  with (a restart loses what was queued, and the sweep finds it again), or a
  Redis or SQLite URL. Always set it: without it, taskqueue2 opens a SQLite
  file in `/tmp` in every process.
- `HUEY_CONSUMER=1`, `HUEY_WORKERS`: the worker threads. Set them on the web
  instances' start command only, never in the app's environment: a script
  started with them never exits.

Translation starts from a page in the site's default language, never from a
translation or a language folder.

## Status

Under development: nothing here is released yet. Done so far: search reads a
block's HTML `searchableText` as text (an override of plone.restapi's blocks
text extender, in `overrides.zcml`).
