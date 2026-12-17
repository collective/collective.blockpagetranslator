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
- **A translator is sent only what translating needs** (`wire.py`). Google
  bills every character sent, markup included, and a third of the HTML says
  where each piece goes back, which this package already knows. So a block
  with one field is sent as that field's contents; with more, each is in
  `<div i=N>`; rich text's markers are `s=N` and `l=N`; a field marked
  `translate="no"` isn't sent. The answer is made into the block's HTML
  again before it is written. The characters counted (the dry run, the
  monthly budget) are those sent.
- **Search reads the same value as text.** Until plone.restapi passes a
  block's `searchableText` through an HTML-to-text transform itself, this
  package does, before the value reaches any index (the catalog or an external
  one such as Elasticsearch).
- **Each translated block records where it came from,** as an editor's
  Translate can record it too: `@canonical`, the id of the source block (a translated block
  has an id of its own), and `@translation`: `{fingerprint, by}`. The
  fingerprint is that of the source block's search text when its translation
  was written, the same value an editor computes; `by` is `"machine"` for
  this package and `"manual"` for a person (an editor makes a block manual
  when a person changes its words). A changed source block is sent again; a manual
  one never is. A result is written only if the source still has the
  fingerprint it was sent with, so a job never overwrites an edit made while
  it ran.
- **Every block has an id of its own, at every depth, and an object list's
  items keep theirs,** as an editor's Translate does: a block in any region (every
  list in a `blocks_layout`, whatever its name) gets a new id, while an
  object list's items keep the source's, because other fields name them by id
  (a form's rules, the keys its answers are filed under). Each records
  `@canonical`, naming its source. With no schema, the containers that
  plone.restapi's indexer doesn't visit (a region in another object, an
  object list) are found from the guide to a block's ids in its search text:
  an empty element naming each one (`data-regions`, and `data-list` with
  `data-id-field`), which the editor writes whether the block has words or not. It
  is never sent to a translator.
- **Words that are values stay as they are.** A list of words can be what
  is stored as well as what people read, such as a form's plain options, each
  the answer it submits. Each such word's element says so with an additional
  attribute: `data-labels`, the path of an object list beside it, and
  optionally `data-switch`, the path of a field that turns those labels on.
  The translation keeps the source's words, writes `{label, value}` pairs to
  `data-labels` (the translated words the labels, the source's the values) and
  turns `data-switch` on, so a form submits the same answers in every
  language. Neither attribute is sent to a translator.
- **The page's own fields of words** are translated with its blocks: its title,
  its description, and every other plain text field (`TextLine`, `Text`) of its
  schema and behaviors that isn't marked language independent, such as an
  event's location. A text field that isn't words (an address, a code, a
  rule) is marked `INotWords` (`fields.py`, which marks Plone's own; a site
  marks its own the same way), and never sent.
- **The record of the page's own fields:**
  Their record is a hidden field of the translation (`machine_translation`,
  the `collective.blockpagetranslator.machine_translation` behavior, which the
  profile adds to every type with blocks, and to File and Image): what each
  was translated from, and what was written. One whose text is no longer what
  was written is a person's, and left alone.
- **Every translatable item is translated, so each language has the same
  structure.** Not a list of types: anything in the default language's folder
  that plone.app.multilingual can translate is a source (a page, a folder, a
  file, an image, a link), except its language independent folder, which every
  language shares. A folder's translation is made before anything in it, so
  /en/publications/videos/talk's French is in /fr/publications/videos'
  translation, not a level up; a translation found a level up is moved into
  it. An item of a type nobody may add (a Folder on a site made for Volto,
  which an import put there) is translated too. A link's address is copied, a link to an item in the default language
  switched to that item's translation.
- **Files and images are translated too.** A File or Image has no blocks:
  its title and description are translated, and its file is its source's,
  the same stored file rather than a copy, set each time its translation is
  written or dated current. A file a person put on a translation is theirs,
  and left alone. Not plone.app.multilingual's language independent fields,
  which are kept the same from any translation to every other: a file put on
  a translation would replace its source's.
- **A folder can keep its contents' ids.** Set `keep_ids` to true in a
  folder's `machine_translation` record, and every translation of an item in
  it is at the same path in its language's folder: /en/templates/footer's
  French is /fr/templates/footer. For a site that finds items by path.
  Machine translation makes the folders' translations first; a translation a
  person makes is renamed to the item's id; one that can't be there is
  refused.
- **A language's translations can be named from their titles.** List it in
  `collective.blockpagetranslator.translated_ids`, and each machine
  translation into it is renamed once, when its title is first translated:
  /en/about-us's French is /fr/a-propos, as a person renames a translation
  plone.app.multilingual made with its source's id. A later title doesn't
  rename it, nor does one a person renamed, nor a folder's translation that
  already has items in it (one made empty on the way by an earlier version);
  the items of a folder that keeps ids keep them.
- **A folder is translated before anything in it.** An item goes only into
  its folder's translation once that is written, never into one made empty
  on the way: naming that later would move everything in it, in every
  language, in one transaction. The sweep goes breadth first, so a folder
  comes first; an item whose folder isn't translated yet (it failed, or ran
  out of time) is left stale, and the log says which folder it waits for. A language not listed keeps the
  source's id (plone.app.multilingual drops a last part of two letters, as
  if it were a language: about-us → about).
- **A translation follows its source, whatever changed it.** A site's
  content can change without an editor's save (an import), so the sweep
  checks each source page's translations: one that isn't what writing it now
  would make (a block with no words added, removed or moved, an image, a
  link, a template) is written again; one whose source moved, or was renamed
  in a folder that keeps ids, moves with it. A machine translation whose
  source is gone is deleted; one a person has worked on, or a folder still
  holding anything, is kept and logged, for a person to decide. Whether the
  source is gone is its own record's to say, by the source's uid, not only
  the translation group's (the catalog's, which an import can leave wrong): a
  source still there gets its translation back, and the change is logged. A
  translation holding a block a person added is written only for new words:
  rebuilt from its source, it would lose the block.
- **Translation is never inside the editor's save.** After a save commits,
  the page is translated in the same request, every language at once, and the
  results written in one short transaction of their own; what isn't done in
  a few seconds is left for the sweep, an endpoint called on a schedule
  (Setup, below).
- **Translators:** Google Cloud Translation Basic (v2), sent each page's
  HTML in as few requests as its limits allow, retried on rate limits and
  server errors; and a pseudo-localising translator for trying a site in a
  language before paying for one. A translator that fails raises: nothing is
  written, and the page stays stale for the sweep. plone.app.multilingual's
  `IExternalTranslationService` (10.0, with the services
  collective.translators adds) can come later as another translator: its
  own Google service sends one text per request.

## Also

- A translation's related items are the related pages in its language
  (`related.py`): each related item's translation where it has one, else the
  item itself. A page translated later is put in its place when its
  translation is registered. Related items a person chose on a translation
  are theirs.
- A page's settings are the same in every language; only its words are
  translated. Its publishing and expiry dates, "exclude from navigation",
  subjects, table of contents, lead image, next/previous navigation,
  versioning, creators and contributors are language-independent fields
  (`language_independent.py`): plone.app.multilingual copies them to a new
  translation and keeps them the same in every language. A site marks its own
  types' settings the same way, with plone.app.multilingual's
  `languageindependent` schema directive. Upgrading to 1003 gives existing
  translations their source's values.
- Turning an existing site into a multilingual one: plone.app.multilingual's
  setup with the site's languages, the content moved into the default
  language's folder and pages already in another language into theirs, and
  every item's language kept.

## Setup

Install the profile (`collective.blockpagetranslator:default`) on the site.
Its settings are in the site's registry:

- `collective.blockpagetranslator.translator`: the translator, which turns
  machine translation on. `stub` marks each field `[<language>] `, to try a
  site in a language before paying for one. `google` uses Google Cloud
  Translation, with the site's key in plone.app.multilingual's "Google
  Translation API Key" (`plone.google_translation_key`, its control panel);
  with no key, translation is off, and the log says so. `google-llm` is
  Google's Translation LLM through the same call and the same key: billed
  for the characters sent and answered, and about three times slower.
  Empty: off.
- `collective.blockpagetranslator.machine_languages`: the languages pages are
  machine-translated into, from the site's default language. A language not
  listed is translated by people, or not at all.
- `collective.blockpagetranslator.monthly_characters`: at most this many
  characters a calendar month (UTC) sent to a translator that costs (any but
  the stub), counted in the site before each send. At the cap nothing more
  is sent, by a save, the sweep or `translate-pages`, until the next month or
  a higher cap; the log says why. Empty: no cap. A site installed before it
  gets it from the 1004 upgrade.

A language is shown when it is ready. Each language's folder follows the
language workflow: **translating** (editors see it, visitors don't, so a
frontend that lists the language folders a visitor can see leaves it out),
**published** or **private**. A language added to the site starts
translating: plone.app.multilingual publishes a new language's folder only by
a transition called `publish`, and this workflow has none. The sweep shows a
translating machine language once every source page has a translation in it;
an editor shows a language people translate ("Show language"). An editor can
hide a language ("Hide language": the sweep never shows a private one), or
put it back to translating ("Translate again"), as before its translations
are made again: it is shown when they all are. Installing the profile, or the
1005 upgrade, keeps each language's folder in the state it had.

For tests, `collective.blockpagetranslator.fake_google` stands in for
Google's endpoint (`python -m collective.blockpagetranslator.fake_google
[port]` prints its URL); set `BLOCKPAGETRANSLATOR_GOOGLE_URL` to it in the
environment of a Plone under test. It answers each field's words with the
language before them (`<p>fr:One</p>`), its markup kept.

Translation happens in the web servers, with no background queue:

- **On save.** Once a save of a page in the site's default language commits,
  the page is translated in the same request: every machine language at once,
  each in one call to the translator, the results written in one short
  transaction of their own. The request waits at most a few seconds; a
  translator that fails or is slow never fails the save, and what isn't done
  is left stale for the sweep.
- **The sweep.** What a save didn't finish, what an import changed, and a new
  language: translated in batches, each batch a request to the site's
  `@@blockpagetranslator-batch` view, which responds once its batch is done
  and then, while pages are stale, sends the next batch's request to the
  site's address. A batch translates stale pages one at a time for about ten
  seconds; a page has up to a minute of its own. A claim on the site keeps it
  to one batch at a time; a page changed in the last 30 seconds is left to its
  save. `translate-all <zope.conf> <site path>` runs the same sweep from a
  shell, to fill a new language.
- **Named pages.** `translate-pages <zope.conf> <site path> <page path>...
  --translator google [--language fr] [--max-characters 100000]
  [--dry-run]` translates
  only those pages, with that translator, whatever the site's: to try a paid
  translator on a few pages while the site's stays the stub. Their machine
  blocks are sent again; a person's are still theirs. The characters are
  counted first and a run over the cap sends nothing; it prints what was sent
  and an estimate of its cost, and holds the sweep's claim while it runs.
  `--dry-run` only counts, page by page: no key needed, nothing sent.

### The sweep's chain of requests

On a host that suspends web servers its proxy sees no requests for, work in
a background thread is invisible, and with several servers the host may stop
any one whose load is low. So each batch is a request, and the chain goes on
from whichever server did the last batch, whatever happens to the one that
sent it.

A batch's response sends a space every ten seconds while the batch runs (a
proxy closes a request that sends nothing for a while), then the batch's
outcome as JSON. The next batch gets the next 50 of the stale pages the last
scan found, so it needn't scan; once they are done, the next batch scans and
goes on after them.

- `BLOCKPAGETRANSLATOR_CHAIN_URL`: the site's address through the proxy,
  without the site's path (`http://app.internal`). Unset: no chain, and
  nothing is translated on save either.
- `BLOCKPAGETRANSLATOR_CHAIN_SECRET`: what a batch's request must carry, so
  nothing else can start batches. Required with the URL.

Set them in the web server's environment only, never for a script: the
release, an import and every zconsole script start Zope too. A chain starts
when a web server starts (for every site), when a save's translation isn't
done in its time, when a server's watch finds work (below), and from a shell:
`python -m collective.blockpagetranslator.chain <site path>`, with the same
settings in its environment.

A chain goes through every stale page, and again through those still stale
for as long as a pass translates something. So a page that fails (logged with
its error) doesn't keep the others from being translated, and gets another
try after a passing error.

Every running server looks every 15 minutes for stale pages that no chain is
on, and starts one. That is what a script changed (an import, a deploy's
content), what a chain left when it was interrupted (a host may suspend a
server it has too many of, even with a request open: the batch dies, or the
next request fails), and a page that failed, which is tried again each round
(its error logged each time). A site whose claim is live (a batch running, or
a script writing) is left alone; an abandoned claim, five minutes old, isn't.
Looking is a catalog search, with no request: it neither wakes a suspended
server nor keeps one up, so where every server is suspended, the chain goes
on once one has been up for 15 minutes.

### One writer at a time

Writes happen one at a time on purpose: every page's write touches the
catalog's shared indexes, so writers side by side conflict. A write that meets
a conflict runs again after a short random wait.

## Trying it locally

`make dev-instance`, `make dev-run`, `make dev-check`, `make dev-stop`: two
web servers on one database (ZEO) with an English and French site, checked
end to end (the chain, saves on both servers at once, batches never side by
side). See `dev/check.py`.

## Machine and manual translations

Translation starts from a page in the site's default language. Who wrote a
translation's words is recorded per block (`@translation.by`) and per page
field (the hidden record): machine translation writes only what is its own.

- A block or field a person wrote is never written over, whoever made the
  page. A block with words and no record is a person's too. A block with
  no words, copied as it was because its source had none, is no one's yet:
  once its source has words, they are translated.
- A page a person translated by hand and linked to its source as its
  translation (nothing in it copied from the source: no `@canonical` block,
  no recorded field) is theirs: it is never written to, moved or deleted.
- A frontend can tell visitors a page is machine translated: any block with
  `@translation.by` set to `"machine"`.

## Status

Under development: nothing here is released yet.
