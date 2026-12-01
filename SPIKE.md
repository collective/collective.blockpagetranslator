# Spike: collective.taskqueue2 on Plone 6.2 (2026-12-01)

Plone 6.2.3, Python 3.12, a FileStorage instance, `HUEY_TASKQUEUE_URL=memory://`,
`HUEY_CONSUMER=1`, `HUEY_WORKERS=4`; the code is `src/collective/blockpagetranslator/queue.py`.

## Works (with Huey 2.6.0)

- **An edit queues a task once its save commits, and a worker thread runs it.**
  A PATCH saved the page; 2 ms later `translate_item` ran on `Worker-4`, in its
  own connection and transaction, and its write is in the database.
- **The save doesn't wait for the work.** With every task sleeping 5 s,
  standing in for a translation service, two PATCHes returned in 0.77 s (the
  first request after start-up) and 0.04 s. Both tasks ran at once, on two
  workers, and a visitor's request was answered in 5 ms meanwhile.
- **The periodic task fires and writes,** once a minute, in its own
  transaction.
- **Stopping the instance mid-task** stops it at once. The tasks in flight are
  lost, as an in-memory queue's are: the periodic sweep is what catches them.

## Doesn't work as released

1. **With Huey 3.x (3.5.4, current) the consumer dies at start.**
   taskqueue2 replaces Huey's `_set_signal_handlers` with one that calls
   `_handle_stop_signal`, which Huey 3 no longer has (`_handle_signal`). The
   workers start and run the first periodic tasks, then the consumer's loop
   ends, and nothing queued afterwards runs. Pinned `huey<3` here.
2. **Its ZCML uses `cmf.ManagePortal` without including where it's defined,**
   so it fails to load unless `Products.CMFCore`'s `permissions.zcml` comes
   first. Included first here.
3. **A script hangs when `HUEY_CONSUMER=1` is set.** The consumer starts on
   `IProcessStarting`, which a zconsole script fires too, in a non-daemon
   thread, so the script never exits (killed after 90 s). Set
   `HUEY_CONSUMER=1` only in the web instance's start command, never in the
   app's environment, or a release command and every script hang.
4. **Without `HUEY_TASKQUEUE_URL`** it opens `sqlite:///tmp/huey_queue.sqlite`
   on import, in every process.
5. **Its example views are always registered** (`<include package=".example" />`).
6. **It isn't on PyPI;** the last code change was in May 2024.

## So

Use it with `huey<3`, `HUEY_CONSUMER=1` only on the web instances' start
command, and `HUEY_TASKQUEUE_URL` always set. Report 1–5 upstream (1 and 3 are
small fixes). If they stay unfixed: Huey directly, with our own after-commit
hook and consumer thread (daemon, started only by the web instance), which is
what taskqueue2 does in about 100 lines.
