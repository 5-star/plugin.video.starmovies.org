# -*- coding: utf-8 -*-
"""Sends the Kodi video library to StarMovies: which movies and episodes there are, where, their video and audio
details and their subtitles.

By hand everything is sent: batches with the same id, closed by "finish", and only then does the site drop what is no
longer in Kodi. Automatically only the differences go: what was sent is remembered (STATE_FILE), so what is new, changed
or gone is known here; when the totals of the site do not match, everything is sent again. A run that stops half way
removes nothing. Streams (.strm, plugins, http) are not files one has: not sent.

Titles the site cannot identify (no imdb id) are counted in "unmatched"; the right one is chosen in myKodi. A TV show
without id whose episodes are movies in IMDb goes as those movies (episodes.py).
"""
import hashlib
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import xbmc
import xbmcgui
import xbmcvfs

from . import absent, episodes as as_movies, matching, subtitles, videofiles
from .actions import ensure_key, notify, report_error
from .starapi import ApiError, get_addon, has_key, imdb_of, jsonrpc, log, request, setting_bool, to_int
from .subtitles import clean_path, iso

BATCH = 200  # the most the site takes; each request counts for the daily limit of the account
READERS = 4  # files opened at the same time: over the network most of the time is waiting
SAVE_EVERY = 60  # seconds between copies of what was read from the files, for a run that is interrupted
FORMAT = 2  # of what is sent: a new one sends everything again
PAGE = 500
AUTO_EVERY = 24 * 3600  # seconds between automatic runs that read the folders of all videos again
BAR_AFTER = 5  # seconds an automatic run works before it shows its progress
STATE_FILE = 'library_state.json'
REFUSED_FILE = 'library_refused.json'  # the last request the site did not understand
NOT_FILES = ('plugin://', 'http://', 'https://', 'rtmp://', 'rtsp://', 'pvr://', 'upnp://')
LISTINGS = (('VideoLibrary.GetMovies', 342), ('VideoLibrary.GetTVShows', 20343), ('VideoLibrary.GetEpisodes', 20360))
_running = threading.Lock()
RUNNING_PROPERTY = 'starmovies.library_sending'  # the service and the settings button are different processes


class Cancelled(Exception):
    pass


def device_id():
    """Identifies this Kodi at the site, so that two Kodis of the same account do not erase each other's files."""
    addon = get_addon()
    value = addon.getSetting('device_id').strip()
    if not value:
        value = str(uuid.uuid4())
        addon.setSetting('device_id', value)
    return value


def is_file(path):
    return bool(path) and not path.lower().startswith(NOT_FILES) and not path.lower().endswith('.strm')


# --------------------------------------------------------------------------
# Reading Kodi
# --------------------------------------------------------------------------
def pages(method, listing, properties):
    """Every item of the library, a page at a time. Raises when Kodi does not answer: a partial reading must not
    look like a smaller library."""
    start = 0
    while True:
        result = jsonrpc(method, {'properties': properties, 'limits': {'start': start, 'end': start + PAGE},
                                  'sort': {'method': 'dateadded', 'order': 'ascending'}})
        if result is None:
            raise ApiError('Kodi: %s' % method)
        items = result.get(listing) or []
        for item in items:
            yield item
        start += PAGE
        if not items or start >= to_int((result.get('limits') or {}).get('total')):
            return


def media(item):
    """path, video and audio of a movie / episode, as the site expects them."""
    details = item.get('streamdetails') or {}
    video = (details.get('video') or [{}])[0]
    return {
        'path': clean_path(item['file']),
        'video': {'codec': video.get('codec') or None, 'width': to_int(video.get('width')), 'height': to_int(video.get('height')),
                  'aspect': video.get('aspect') or None, 'hdr': video.get('hdrtype') or None,
                  'duration': to_int(video.get('duration'))},
        'audio': [{'codec': a.get('codec') or None, 'channels': to_int(a.get('channels')), 'language': iso(a.get('language')) or None}
                  for a in details.get('audio') or []],
    }


def title_of(item, kind, path, choices):
    ids = item.get('uniqueid') or {}
    return {'kind': kind, 'imdbId': matching.chosen(choices, kind, path, imdb_of(item)) or None,
            'tmdbId': to_int(ids.get('tmdb')) or None}


def _hash(value):
    return hashlib.md5(json.dumps(value, sort_keys=True).encode('utf-8', 'replace')).hexdigest()[:16]


# --------------------------------------------------------------------------
# What was sent
# --------------------------------------------------------------------------
def _state_path():
    return os.path.join(subtitles.profile_folder(), STATE_FILE)


def _owner():
    """The state is only worth for the account and device it was sent with."""
    return hashlib.sha256(('%d' % FORMAT + get_addon().getSetting('api_key') + device_id()).encode('utf-8')).hexdigest()[:16]


def load_state():
    """{'items': {key: [Kodi details, what the files tell, saved, imdb id]}, 'unmatched', 'deep'}; items is None when nothing was sent."""
    try:
        with open(_state_path(), encoding='utf-8') as handle:
            state = json.load(handle)
        if state.get('owner') == _owner():
            return state
    except (OSError, ValueError, AttributeError):
        pass
    return {'items': None, 'unmatched': [], 'deep': 0}


def save_state(state):
    subtitles.write_json(_state_path(), dict(state, owner=_owner()))


def _key(kind, *parts):
    return json.dumps([kind] + list(parts))


# --------------------------------------------------------------------------
# Sending
# --------------------------------------------------------------------------
class Sender(object):
    """One run. full: sends everything; otherwise only what differs from the state.
    deep: looks at the files of every video, not only of the ones that changed in Kodi.
    compare: the answer says in 'absent' how many (movies, TV shows) of the library of the site are not in Kodi."""

    def __init__(self, full, deep=True, progress=None, confirm=None, compare=False):
        self.state = load_state()
        self.full = full or self.state['items'] is None
        self.deep = deep or self.full
        self.progress, self.confirm, self.compare = progress, confirm, compare
        self.in_kodi = absent.InKodi()
        self.old = self.state['items'] or {}
        self.new = {}
        self.unmatched = []
        self.sent = 0
        self.folders, self.files = subtitles.Folders(), videofiles.Files()
        self.marks, self.choices = subtitles.load_states(), matching.load()
        self.waiting = []  # videos whose files are still to be read: (key, entry, payload, line, item, previous)
        self.pool, self._saved = None, time.time()
        self.run = {'deviceId': device_id(), 'syncId': str(uuid.uuid4())}
        self.name = xbmc.getInfoLabel('System.FriendlyName')
        self.batch = []  # (key, entry, payload, unmatched line)
        self.done, self.totals, self._told = {}, {}, 0  # items by kind (label of LISTINGS)

    # ---- progress
    def _tell(self, label, force=False):
        """The count is of one kind (movies, TV shows or episodes); only the bar covers everything."""
        now = time.time()
        if self.progress and (force or now - self._told >= 0.3):
            self._told = now
            text = '%s: %s' % (xbmc.getLocalizedString(label), get_addon().getLocalizedString(30477) % (
                self.done.get(label, 0), self.totals.get(label, 0)))
            percent = sum(self.done.values()) * 100 // max(1, sum(self.totals.values()))
            if self.progress(min(99, percent), text) is False:
                raise Cancelled()

    def _next(self, label):
        self.done[label] = min(self.done.get(label, 0) + 1, self.totals.get(label, 0))
        self._tell(label)

    # ---- items
    def _add(self, name, key, payload, item=None, line=None):
        """item: the Kodi item of a video, whose files are read a batch at a time.
        Returns True when it waits for that: the progress counts it then."""
        if key in self.new:
            return False  # two library entries for the same file
        previous = self.old.get(key)
        entry = [_hash([payload, ((item or {}).get('streamdetails') or {}).get('subtitle')]), '', True, payload.get('imdbId') or '']
        same = bool(previous) and previous[0] == entry[0]
        self.new[key] = entry
        if item is None or (same and not self.deep):
            if same:
                entry[1] = previous[1]
            self._queue(name, key, entry, payload, line, previous)
            return False
        self.waiting.append((key, entry, payload, line, item, previous))
        if len(self.waiting) >= BATCH:
            self._resolve(name)
        return True

    def _read_files(self, waiting):
        item = waiting[4]
        subs = subtitles.read(item['file'], item.get('streamdetails'), self.folders, self.marks, self.files)
        return self.files.video(item['file']), subs

    def _resolve(self, name):
        """Reads the files of the videos that wait and queues them."""
        waiting, self.waiting = self.waiting, []
        label = 342 if name == 'titles' else 20360
        for (key, entry, payload, line, _item, previous), (info, subs) in zip(waiting, self.pool.map(self._read_files, waiting)):
            videofiles.complete(payload, info)
            payload['subtitles'] = subs  # None (folder not readable now): the site keeps what it has
            entry[1] = _hash([info, subs]) if subs is not None else previous[1] if previous else ''
            self._queue(name, key, entry, payload, line, previous)
            self._next(label)
        if time.time() - self._saved > SAVE_EVERY:
            self.files.save()
            self._saved = time.time()

    def _queue(self, name, key, entry, payload, line, previous):
        """To the next batch, if it has to go."""
        if previous and previous[:2] == entry[:2] and not self.full:
            self.new[key] = previous[:3] + entry[3:]
            if not previous[2]:
                self._without_id(line)
            return
        self.batch.append((key, entry, payload, line))
        if len(self.batch) >= BATCH:
            self._send_batch(name)

    def _flush(self, name):
        self._resolve(name)
        self._send_batch(name)

    def _send_batch(self, name):
        if not self.batch:
            return
        body = dict(self.run, deviceName=self.name, **{name: [payload for _k, _e, payload, _l in self.batch]})
        try:
            answer = request('POST', '/api/kodi/library/items', body)
        except ApiError as exc:
            if exc.status == 400:  # something in it is not what the site expects: kept, to find out what
                subtitles.write_json(os.path.join(subtitles.profile_folder(), REFUSED_FILE), body)
                log('The site refused these %s (kept in %s): %s ... %s' % (
                    name, REFUSED_FILE, body[name][0]['path'], body[name][-1]['path']), xbmc.LOGWARNING)
            raise
        for index in answer.get('skippedTitles' if name == 'titles' else 'skippedEpisodes') or []:
            _key_, entry, _payload, line = self.batch[index]
            entry[2] = False
            self._without_id(line)
        self.sent += len(self.batch)
        self.batch = []

    def _without_id(self, line):
        if line and line not in self.unmatched:  # the episodes of a show share its line
            self.unmatched.append(line)

    def _title(self, item, kind, path, payload, video=None):
        payload = dict(title_of(item, kind, path, self.choices), **payload)
        return self._add('titles', _key(kind, path), payload, video, self._line(item, kind, path))

    @staticmethod
    def _line(item, kind, path):
        """What is kept of a title without id."""
        return {
            'kind': kind, 'path': path, 'dbid': item['movieid' if kind == 'movie' else 'tvshowid'], 'title': item.get('title') or '',
            'original': item.get('originaltitle') or '', 'year': to_int(item.get('year')), 'imdb': imdb_of(item) or ''}

    def _episodes_as_movies(self, show, path, episodes):
        """Sends the episodes of a show without id that are movies in IMDb; False when there is none. The show itself does
        not go, and stays in the list of the ones without id while an episode is missing."""
        line = self._line(show, 'tvshow', path)
        if matching.chosen(self.choices, 'tvshow', path, line['imdb']) or not matching.pending([line], self.choices):
            return False
        found = as_movies.find(show, again=self.full)
        for episode in episodes:
            payload = media(episode)
            imdb = found.get(payload['path'])
            if imdb:
                self.in_kodi.ids.add(imdb)
                # without the tmdb id: the one of an episode would be another movie
                self._add('titles', _key('movie', payload['path']), dict(payload, kind='movie', imdbId=imdb, tmdbId=None), episode, line)
            elif found:
                self._without_id(line)
        return bool(found)

    def _seen(self, item, kind):
        self.in_kodi.add(item, matching.chosen(self.choices, kind, clean_path(item.get('file')), imdb_of(item)))

    def _read(self):
        self.totals = dict((label, to_int(((jsonrpc(m, {'limits': {'start': 0, 'end': 1}}) or {}).get('limits') or {}).get('total')))
                           for m, label in LISTINGS)
        about = ['title', 'originaltitle', 'year', 'uniqueid', 'imdbnumber', 'file']
        self._tell(342, True)
        for movie in pages('VideoLibrary.GetMovies', 'movies', about + ['streamdetails']):
            self._seen(movie, 'movie')
            if not (is_file(movie.get('file')) and self._title(movie, 'movie', clean_path(movie['file']), media(movie), movie)):
                self._next(342)
        self._flush('titles')

        # a show counts only if it has at least one episode in a file
        self._tell(20343, True)
        episodes = [e for e in pages('VideoLibrary.GetEpisodes', 'episodes', ['tvshowid', 'season', 'episode', 'file', 'streamdetails'])
                    if is_file(e.get('file'))]
        owned, shows = set(e.get('tvshowid') for e in episodes), {}
        for show in pages('VideoLibrary.GetTVShows', 'tvshows', about):
            self._seen(show, 'tvshow')
            if show['tvshowid'] in owned:
                path = clean_path(show.get('file')) or 'tvshow:%d' % show['tvshowid']
                if not self._episodes_as_movies(show, path, [e for e in episodes if e.get('tvshowid') == show['tvshowid']]):
                    shows[show['tvshowid']] = path
                    self._title(show, 'tvshow', path, {'path': path})
            self._next(20343)
        self._flush('titles')
        self._tell(20360, True)
        for episode in episodes:
            show, waits = shows.get(episode.get('tvshowid')), False
            if show and self.new[_key('tvshow', show)][2]:  # the episodes of a show without id wait for it
                payload = dict(media(episode), showPath=show, season=to_int(episode.get('season')), episode=to_int(episode.get('episode')))
                waits = self._add('episodes', _key('episode', show, payload['season'], payload['episode'], payload['path']), payload, episode)
            if not waits:
                self._next(20360)
        self._flush('episodes')

    # ---- closing
    def _close(self, removed):
        if self.full:
            body, path = self.run, '/api/kodi/library/finish'
        else:
            saved = [json.loads(k)[0] for k, entry in self.new.items() if entry[2]]
            gone = [json.loads(k) for k in removed]
            body, path = {
                'deviceId': self.run['deviceId'],
                'removedTitles': [{'kind': g[0], 'path': g[1]} for g in gone if g[0] != 'episode'],
                'removedEpisodes': [{'showPath': g[1], 'season': g[2], 'episode': g[3], 'path': g[4]} for g in gone if g[0] == 'episode'],
                'expectTitles': len(saved) - saved.count('episode'), 'expectEpisodes': saved.count('episode')}, '/api/kodi/library/changes'
        answer = request('POST', path, body)
        if answer.get('status') == 'confirm' and self.confirm and self.confirm(to_int(answer.get('removed'))):
            answer = request('POST', path, dict(body, confirm=True))
        return answer

    def _absent(self, status):
        """After closing, which takes out of the site what this Kodi no longer has."""
        if not self.compare or status != 'ok':
            return 0, 0
        try:
            return absent.count(self.in_kodi)
        except ApiError as exc:  # everything was sent: this is only to say so
            log('Library of the site not read: %s' % exc, xbmc.LOGWARNING)
            return 0, 0

    def send(self):
        """The site's answer, with 'sent' (items that went) and 'unmatched' (titles without id)."""
        self.pool = ThreadPoolExecutor(READERS)
        complete = False
        try:
            self._read()
            complete = self.deep and bool(self.new)
        finally:  # what was read is worth keeping even when the run is interrupted
            self.pool.shutdown()
            self.files.save(prune=complete)
        # gone from Kodi, or no longer accepted by the site (an id that was removed)
        removed = [k for k, entry in self.old.items() if entry[2] and not (self.new.get(k) or [0, 0, False])[2]]
        if not self.new:  # an empty library is a source that is off or a new Kodi, not a clean-up
            answer = {'status': 'empty'}
        elif self.full or self.sent or removed or self.deep:
            answer = self._close(removed)
        else:
            answer = {'status': 'ok', 'removed': 0}
        status = answer.get('status')
        if status != 'empty':
            if status == 'confirm':  # not removed there: still to be removed next time
                self.new.update((k, self.old[k]) for k in removed)
            state = dict(self.state, items=None if status == 'resync' else self.new, unmatched=self.unmatched)
            if self.deep:
                state['deep'] = time.time()
            save_state(state)
        answer.update(sent=self.sent, absent=self._absent(status), unmatched=matching.pending(self.unmatched, self.choices))
        log('Library sent (%s): status %s, %d sent, %d removed, %d without id' % (
            'all' if self.full else 'changes', status, self.sent, to_int(answer.get('removed')), len(answer['unmatched'])), xbmc.LOGINFO)
        return answer


def send(progress=None, confirm=None, full=True, deep=True, compare=False):
    """progress(percent, text) -> False to cancel; confirm(count) -> True to let the site drop that many."""
    answer = Sender(full, deep, progress, confirm, compare).send()
    if answer.get('status') == 'resync':  # the site has something else: everything goes again
        answer = Sender(True, True, progress, confirm, compare).send()
    return answer


def waiting_text(lines):
    """How many movies and how many TV shows have no id."""
    movies = sum(1 for line in lines if line['kind'] == 'movie')
    return get_addon().getLocalizedString(30491) % (movies, len(lines) - movies)


def _begin():
    """One run at a time in this Kodi. The mark expires: a run killed half way does not block the next ones."""
    if not _running.acquire(False):
        return False
    home = xbmcgui.Window(10000)
    try:
        busy = float(home.getProperty(RUNNING_PROPERTY) or 0) > time.time()
    except ValueError:
        busy = False
    if busy:
        _running.release()
        return False
    _keep_alive()
    return True


def _keep_alive():
    xbmcgui.Window(10000).setProperty(RUNNING_PROPERTY, str(time.time() + 120))


def _end():
    xbmcgui.Window(10000).clearProperty(RUNNING_PROPERTY)
    _running.release()


def busy():
    """Not while Kodi scans (the library is half way) or plays (the disk and the network are for the video)."""
    return xbmc.getCondVisibility('Library.IsScanningVideo') or xbmc.getCondVisibility('Player.HasVideo')


def run_auto(changed, aborted):
    """From the service: sends additions, changes and removals. changed: something changed in the library; otherwise
    it is the daily look at the folders. Never removes a large part on its own.
    Returns False when it has to be tried again later."""
    addon = get_addon()
    if not setting_bool(addon, 'library_auto', False) or not has_key():
        return True
    before = load_state()
    deep = time.time() - before.get('deep', 0) >= AUTO_EVERY
    if not changed and not deep:
        return True
    if busy() or not _begin():
        return False
    started, bar, paused = time.time(), [], []

    def progress(percent, text):
        _keep_alive()
        if not bar and time.time() - started >= BAR_AFTER:
            bar.append(xbmcgui.DialogProgressBG())
            bar[0].create(addon.getAddonInfo('name'), text)
        if bar:
            bar[0].update(percent, addon.getAddonInfo('name'), text)
        if xbmc.getCondVisibility('Player.HasVideo'):  # the disk and the network are for the video
            paused.append(True)
        return not aborted() and not paused
    try:
        answer = send(progress, full=False, deep=deep)
        state = load_state()
        gone = to_int(answer.get('removed')) if answer.get('status') == 'confirm' else 0
        if gone and gone != before.get('told_gone'):  # once, not at each change
            notify(addon.getLocalizedString(30482) % gone, error=True)
        waiting = len(answer['unmatched'])
        if waiting > before.get('told_unmatched', 0):
            notify(waiting_text(answer['unmatched']))
        if state['items'] is not None:
            save_state(dict(state, told_gone=gone, told_unmatched=waiting))
    except Cancelled:
        pass
    except Exception as exc:  # never let the service die
        log('Library not sent: %s' % exc, xbmc.LOGWARNING)
    finally:
        if bar:
            bar[0].close()
        _end()
    return not paused


def run_send(ask=True):
    """Settings button: sends everything."""
    addon = get_addon()
    name, lang = addon.getAddonInfo('name'), addon.getLocalizedString
    if not ensure_key() or (ask and not xbmcgui.Dialog().yesno(name, lang(30476))):
        return
    if not _begin():
        notify(lang(30479))
        return
    bar = xbmcgui.DialogProgress()
    bar.create(lang(30473))

    def progress(percent, text):
        _keep_alive()
        bar.update(percent, text)
        return not bar.iscanceled()
    try:
        answer = send(progress, lambda count: xbmcgui.Dialog().yesno(name, lang(30480) % count), compare=True)
    except Cancelled:
        return
    except ApiError as exc:
        bar.close()
        log('Library not sent: %s' % exc, xbmc.LOGWARNING)
        report_error(exc)
        return
    finally:
        bar.close()
        _end()
    if answer.get('status') == 'empty':
        xbmcgui.Dialog().ok(name, lang(30481))
        return
    text = lang(30478) % (to_int(answer.get('movies')), to_int(answer.get('shows')), to_int(answer.get('episodes')))
    left = [waiting_text(answer['unmatched'])] if answer['unmatched'] else []
    if any(answer['absent']):
        left.append(lang(30493) % answer['absent'])
    if left:
        left.append(lang(30492))
    xbmcgui.Dialog().ok(name, '[CR]'.join([text] + left))
