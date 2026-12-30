"""Run research in the background, so a browser refresh or a dropped connection does not lose it."""
import json
import logging
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Condition, Lock, Thread
from time import monotonic

from listingfinder import storage
from listingfinder.discovery import DiscoveryRun

log = logging.getLogger('listingfinder.research')
SAVE_SECONDS = 15
KEEP_DAYS = 30
# On a public site, stop spending the budget when nobody has watched a job for this long.
UNWATCHED_SECONDS = 120
# A paused run keeps the visitor's keys, and a place on a public site, so it may not wait forever.
PUBLIC_PAUSE_SECONDS, PRIVATE_PAUSE_SECONDS = 300, 1800
search_pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix='search')
page_pool = ThreadPoolExecutor(max_workers=32, thread_name_prefix='check')


def where(error):
    """The place in the code an error came from. Its message is left out, because it could contain a key."""
    steps = traceback.extract_tb(error.__traceback__)
    return ' < '.join(f'{step.filename.replace(chr(92), "/").rsplit("/", 1)[-1]}:{step.lineno}' for step in reversed(steps[-4:]))


class Job:
    """One research run with its live progress and any number of viewers."""

    def __init__(self, run, title='', final=None):
        self.run, self.title, self.final = run, title, final
        self.active, self.latest, self.rows = False, None, []
        self.failed = ''
        self.version, self.changed = 0, Condition()
        self.viewers, self.viewed, self.touched = 0, monotonic(), monotonic()

    def start(self, complete, *, release=None, unwatched=0, prepare=None):
        """Start working in a thread. `complete` builds the final result.
        `prepare` sets the keys and limits under the lock, so two requests can never mix theirs. It may raise to refuse."""
        with self.changed:
            if self.active:
                return False
            if prepare:
                prepare()
            self.active, self.final, self.latest, self.rows, self.failed = True, None, None, self.run.rows(), ''
            self.run.control = 'run'
            self.viewed = monotonic()
        Thread(target=self.work, args=(complete, release, unwatched), daemon=True, name=f'research-{self.run.id[:6]}').start()
        return True

    def work(self, complete, release, unwatched):
        saved = monotonic()
        log.info('run=%s event=start target=%s requests=%s', self.run.id[:6], self.run.target, self.run.limits.requests)
        updates = self.run.execute(search_pool, page_pool)
        try:
            for update in updates:
                self.publish(update)
                self.touched = monotonic()
                if unwatched and not self.viewers and monotonic() - self.viewed > unwatched:
                    self.run.control = 'stop'
                if monotonic() - saved > SAVE_SECONDS:
                    save(self)
                    saved = monotonic()
            self.publish(dict(self.run.progress('complete'), activity='Preparing research report'))
            final = complete(self.run)
        except Exception as error:
            # Keep what was found. The log gets the kind of error, never keys or page content.
            log.error('run=%s event=failed kind=%s at=%s', self.run.id[:6], type(error).__name__, where(error))
            self.failed, final = 'The research stopped because of an internal error. Results found so far are kept.', None
        finally:
            try:
                updates.close()
                self.run.release_keys()
            finally:
                if release:
                    release()
        # Save first: a viewer who sees the result can then always reopen or continue it.
        self.final = final
        save(self)
        with self.changed:
            self.active = False
            self.version += 1
            self.changed.notify_all()
        log.info('run=%s event=end reason=%s verified=%s requests=%s seconds=%s', self.run.id[:6], self.run.stop_reason,
                 self.run.count(), self.run.calls, self.run.elapsed)

    def publish(self, update):
        with self.changed:
            rows = update.pop('rows', None)
            if rows:
                self.rows.extend(rows)
            self.latest = update
            self.version += 1
            self.changed.notify_all()

    def control(self, action):
        """Pause, resume or stop. Returns the state the run is moving to."""
        if self.active:
            self.run.control = {'pause': 'pause', 'resume': 'run', 'stop': 'stop'}[action]
        return self.run.control

    def events(self, watching=True):
        """Yield everything found so far, then live updates, then the final result.
        A viewer who is not `watching` does not keep the job alive."""
        sent, version = 0, -1
        with self.changed:
            self.viewers += watching
        try:
            while True:
                with self.changed:
                    if self.version == version and self.active:
                        self.changed.wait(timeout=10)
                    version = self.version
                    rows, sent = self.rows[sent:], len(self.rows)
                    update, active, final = dict(self.latest or self.run.progress('searching')), self.active, self.final
                if not active:
                    if rows:
                        yield dict(update, stage='checking', rows=rows)
                    yield final if final else {'stage': 'failed', 'error': self.failed or 'This research has no saved result.', 'run_id': self.run.id}
                    return
                if update['stage'] == 'complete':
                    update['stage'] = 'checking'
                yield dict(update, rows=rows) if rows else update
        finally:
            with self.changed:
                self.viewers -= watching
                if watching:
                    self.viewed = monotonic()

    def result(self):
        """Wait for the final result."""
        with self.changed:
            self.viewers += 1
            while self.active:
                self.changed.wait(timeout=10)
            self.viewers -= 1
        return self.final


def save(job):
    """Store the run, so it can be reopened or continued after a restart."""
    summary = {key: job.run.progress()[key] for key in ('verified', 'target', 'previous', 'pending', 'provider_calls', 'cost', 'elapsed', 'stop_reason')}
    state = {'run': job.run.state(), 'final': job.final}
    now = datetime.now(timezone.utc)
    try:
        with storage.connect() as db:
            db.execute('DELETE FROM research_runs WHERE updated < ?', ((now - timedelta(days=KEEP_DAYS)).isoformat(),))
            db.execute('''INSERT INTO research_runs VALUES (?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
                updated=excluded.updated, title=excluded.title, summary=excluded.summary, state=excluded.state''',
                       (job.run.id, now.isoformat(), job.title, json.dumps(summary), json.dumps(state)))
    except Exception as error:
        log.warning('run=%s event=save-failed kind=%s', job.run.id[:6], type(error).__name__)


class JobStore:
    """Recent jobs in memory, older ones from the database."""

    def __init__(self, listing_key, limit=12, lifetime=1800):
        self.listing_key, self.limit, self.lifetime = listing_key, limit, lifetime
        self.jobs, self.lock = {}, Lock()

    def add(self, job):
        with self.lock:
            idle = sorted((item for item in self.jobs.values() if not item.active), key=lambda item: item.touched)
            for item in idle:
                if monotonic() - item.touched > self.lifetime or len(self.jobs) >= self.limit:
                    self.jobs.pop(item.run.id, None)
            self.jobs[job.run.id] = job
        return job

    def get(self, run_id):
        if not isinstance(run_id, str) or not 10 <= len(run_id) <= 40:
            return None
        with self.lock:
            job = self.jobs.get(run_id)
        if job:
            job.touched = monotonic()
            return job
        with storage.connect() as db:
            found = db.execute('SELECT title, state FROM research_runs WHERE id=?', (run_id,)).fetchone()
        if not found:
            return None
        try:
            state = json.loads(found[1])
            run = DiscoveryRun.restore(state['run'], self.listing_key)
        except (ValueError, KeyError, TypeError, AttributeError):
            log.warning('run=%s event=restore-failed', run_id[:6])
            return None
        with self.lock:
            # Another request may have restored the same run meanwhile.
            if run_id in self.jobs:
                return self.jobs[run_id]
        return self.add(Job(run, found[0], state['final']))

    def recent(self, count=15):
        with storage.connect() as db:
            rows = db.execute(f'SELECT id, updated, title, summary FROM research_runs ORDER BY updated DESC LIMIT {int(count)}').fetchall()
        return [dict(json.loads(summary), id=run_id, updated=updated, title=title) for run_id, updated, title, summary in rows]
