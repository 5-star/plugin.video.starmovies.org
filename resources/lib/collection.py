# -*- coding: utf-8 -*-
"""Sends the Kodi video library to StarMovies: which movies and episodes there are, where, their video and audio
details and their subtitles.

An account has one library. Kodis that share a central database (MySQL, in advancedsettings.xml) have the same one, and any
of them may send it; a Kodi with its own database is another library, and the site refuses it while the account has one.

Nothing about what was sent is kept here: the site tells what it has, each file with two signatures made here (what Kodi
knows, what the files tell), and only what is new, different or gone goes. So a Kodi that never sent anything has nothing
to send when the site already has the library. The folders are looked at once a day, for subtitles added next to the
videos, by whichever Kodi gets there first. Streams (.strm, plugins, http) are not files one has: not sent.

Titles the site cannot identify (no imdb id) are counted in "unmatched"; the right one is chosen in myKodi. A TV show
without id whose episodes are movies in IMDb goes as those movies (episodes.py).
"""
import hashlib
import json
import os
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import xbmc
import xbmcgui
import xbmcvfs

from . import absent, episodes as as_movies, subtitles, videofiles
from .actions import ensure_key, notify, report_error
from .starapi import ApiError, get_addon, has_key, imdb_of, jsonrpc, log, request, setting_bool, to_int
from .subtitles import clean_path, iso

BATCH = 200  # the most the site takes; each request counts for the daily limit of the account
READERS = 4  # files opened at the same time: over the network most of the time is waiting
SAVE_EVERY = 60  # seconds between copies of what was read from the files, for a run that is interrupted
FORMAT = 3  # of the signatures: a new one sends everything again
PAGE = 500
AUTO_EVERY = 24 * 3600  # seconds between automatic runs without changes in the library
BAR_AFTER = 5  # seconds an automatic run works before it shows its progress
TOLD_FILE = 'library_told.json'  # what the user was already told, not to say it again
REFUSED_FILE = 'library_refused.json'  # the last request the site did not understand
NOT_FILES = ('plugin://', 'http://', 'https://', 'rtmp://', 'rtsp://', 'pvr://', 'upnp://')
LISTINGS = (('VideoLibrary.GetMovies', 342), ('VideoLibrary.GetTVShows', 20343), ('VideoLibrary.GetEpisodes', 20360))
_running = threading.Lock()
_last_run = [0.0]
RUNNING_PROPERTY = 'starmovies.library_sending'  # the service and the settings button are different processes


class Cancelled(Exception):
    pass


def device_id():
    """Identifies this Kodi."""
    addon = get_addon()
    value = addon.getSetting('device_id').strip()
    if not value:
        value = str(uuid.uuid4())
        addon.setSetting('device_id', value)
    return value


def library_id():
    """Identifies the library: the central database, the same in every Kodi that uses it, or this Kodi when it has its own."""
    try:
        with xbmcvfs.File('special://masterprofile/advancedsettings.xml') as handle:
            database = ET.fromstring(handle.read()).find('videodatabase')
    except (ET.ParseError, OSError, ValueError):
        database = None
    if database is not None:
        kind, host, port, name = [(database.findtext(tag) or '').strip() for tag in ('type', 'host', 'port', 'name')]
        if host and kind.lower() not in ('', 'sqlite3'):
            text = '|'.join((host.lower(), port or '3306', (name or 'MyVideos').lower()))
            return 'db-' + hashlib.sha1(text.encode('utf-8')).hexdigest()[:32]
    return device_id()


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


def title_of(item, kind):
    return {'kind': kind, 'imdbId': imdb_of(item) or None, 'tmdbId': to_int((item.get('uniqueid') or {}).get('tmdb')) or None}


def _hash(value):
    return hashlib.md5(json.dumps([FORMAT, value], sort_keys=True).encode('utf-8', 'replace')).hexdigest()[:16]


def _path_hash(path):
    """As the site keeps it: the start of the SHA-256 of the path."""
    return hashlib.sha256(path.strip().encode('utf-16-le', 'surrogatepass')).hexdigest()[:16]


def _key(kind, path, show=None, season=0, episode=0):
    return (kind, _path_hash(path)) if show is None else (kind, _path_hash(show), season, episode, _path_hash(path))


# --------------------------------------------------------------------------
# What the site has
# --------------------------------------------------------------------------
class SiteState(object):
    """The library of the account. Raises ApiError with status 409 when it is another one, unless take_over."""

    def __init__(self, take_over=False):
        answer = request('POST', '/api/kodi/library/state', {
            'deviceId': library_id(), 'previousId': device_id(), 'deviceName': xbmc.getInfoLabel('System.FriendlyName'),
            'takeOver': take_over})
        self.read_files = bool(answer.get('readFiles', True))
        self.items, shows = {}, {}  # key -> (id, signature of what Kodi knows, signature of what the files tell)
        for ident, kind, path, kodi, files in answer['titles']:
            self.items[(kind, path)] = (ident, kodi or '', files or '')
            shows[ident] = path
        for ident, title, season, episode, path, kodi, files in answer['episodes']:
            self.items[('episode', shows.get(title), season, episode, path)] = (ident, kodi or '', files or '')


def _told_path():
    return os.path.join(subtitles.profile_folder(), TOLD_FILE)


def _tell_once(what, value, message):
    """message is only shown when value is not the one of the last time; no value: there is nothing to say now."""
    told = subtitles.read_json(_told_path())
    if told.get(what) == value:
        return
    subtitles.write_json(_told_path(), dict(told, **{what: value}))
    if value:
        notify(message, error=True)


# --------------------------------------------------------------------------
# Sending
# --------------------------------------------------------------------------
class Sender(object):
    """One run. deep: looks at the files of every video, not only of the ones that changed in Kodi; None: when no Kodi did
    it in the last day. again: looks up again the episodes that were not found among the movies of the site.
    compare: the answer says in 'absent' how many (movies, TV shows) of the library of the site are not in Kodi."""

    def __init__(self, deep=None, progress=None, confirm=None, compare=False, again=False, take_over=False):
        subtitles.send_pending()
        self.site = SiteState(take_over)
        self.deep = self.site.read_files if deep is None else deep
        self.progress, self.confirm, self.compare, self.again = progress, confirm, compare, again
        self.in_kodi = absent.InKodi()
        self.here = {}  # key -> whether the site takes it
        self.unmatched = []
        self.sent = 0
        self.folders, self.files = subtitles.Folders(), videofiles.Files()
        self.marks = subtitles.load_states()
        self.waiting = []  # videos whose files are still to be read: (key, payload, line, item)
        self.pool, self._saved = None, time.time()
        self.run = {'deviceId': library_id(), 'syncId': str(uuid.uuid4())}
        self.name = xbmc.getInfoLabel('System.FriendlyName')
        self.batch = []  # (key, payload, unmatched line)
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
            if self.progress(min(99, percent), text, label, self.sent + len(self.batch)) is False:
                raise Cancelled()

    def _next(self, label):
        self.done[label] = min(self.done.get(label, 0) + 1, self.totals.get(label, 0))
        self._tell(label)

    # ---- items
    def _add(self, name, key, payload, item=None, line=None):
        """item: the Kodi item of a video, whose files are read a batch at a time.
        Returns True when it waits for that: the progress counts it then."""
        if key in self.here:
            return False  # two library entries for the same file
        self.here[key] = True
        payload['kodiSig'] = _hash([payload, ((item or {}).get('streamdetails') or {}).get('subtitle')])
        same = self.site.items.get(key, (0, '', ''))[1] == payload['kodiSig']
        if item is None or (same and not self.deep):
            if not same:
                self._queue(name, key, payload, line)
            return False
        self.waiting.append((key, payload, line, item))
        if len(self.waiting) >= BATCH:
            self._resolve(name)
        return True

    def _read_files(self, waiting):
        item = waiting[3]
        subs = subtitles.read(item['file'], item.get('streamdetails'), self.folders, self.marks, self.files)
        return self.files.video(item['file']), subs

    def _resolve(self, name):
        """Reads the files of the videos that wait and queues them."""
        waiting, self.waiting = self.waiting, []
        label = 342 if name == 'titles' else 20360
        for (key, payload, line, _item), (info, subs) in zip(waiting, self.pool.map(self._read_files, waiting)):
            _id, kodi, files = self.site.items.get(key, (0, '', ''))
            videofiles.complete(payload, info)
            payload['subtitles'] = subs  # None (folder not readable now): the site keeps what it has
            if subs is not None:  # the marks of the user are not in it: they are of the site, and sent when made
                files = _hash([info, [dict(sub, syncState=None) for sub in subs]])
            payload['filesSig'] = files or None
            if (kodi, files) != (payload['kodiSig'], self.site.items.get(key, (0, '', ''))[2]):
                self._queue(name, key, payload, line)
            self._next(label)
        if time.time() - self._saved > SAVE_EVERY:
            self.files.save()
            self._saved = time.time()

    def _queue(self, name, key, payload, line):
        self.batch.append((key, payload, line))
        if len(self.batch) >= BATCH:
            self._send_batch(name)

    def _flush(self, name):
        self._resolve(name)
        self._send_batch(name)

    def _send_batch(self, name):
        if not self.batch:
            return
        body = dict(self.run, deviceName=self.name, **{name: [payload for _key_, payload, _line in self.batch]})
        try:
            answer = request('POST', '/api/kodi/library/items', body)
        except ApiError as exc:
            if exc.status == 400:  # something in it is not what the site expects: kept, to find out what
                subtitles.write_json(os.path.join(subtitles.profile_folder(), REFUSED_FILE), body)
                log('The site refused these %s (kept in %s): %s ... %s' % (
                    name, REFUSED_FILE, body[name][0]['path'], body[name][-1]['path']), xbmc.LOGWARNING)
            raise
        for index in answer.get('skippedTitles' if name == 'titles' else 'skippedEpisodes') or []:
            key, _payload, line = self.batch[index]
            self.here[key] = False
            self._without_id(line)
        self.sent += len(self.batch)
        self.batch = []

    def _without_id(self, line):
        if line and line not in self.unmatched:  # the episodes of a show share its line
            self.unmatched.append(line)

    def _title(self, item, kind, path, payload, video=None):
        payload, line = dict(title_of(item, kind), **payload), self._line(item, kind, path)
        if not payload['imdbId'] and not payload['tmdbId']:  # nothing the site could identify it by
            self.here[_key(kind, path)] = False
            self._without_id(line)
            return False
        return self._add('titles', _key(kind, path), payload, video, line)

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
        if line['imdb']:
            return False
        found = as_movies.find(show, again=self.again)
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

    def _seen(self, item):
        self.in_kodi.add(item, imdb_of(item))

    def _read(self):
        self.totals = dict((label, to_int(((jsonrpc(m, {'limits': {'start': 0, 'end': 1}}) or {}).get('limits') or {}).get('total')))
                           for m, label in LISTINGS)
        about = ['title', 'originaltitle', 'year', 'uniqueid', 'imdbnumber', 'file']
        self._tell(342, True)
        for movie in pages('VideoLibrary.GetMovies', 'movies', about + ['streamdetails']):
            self._seen(movie)
            if not (is_file(movie.get('file')) and self._title(movie, 'movie', clean_path(movie['file']), media(movie), movie)):
                self._next(342)
        self._flush('titles')

        # a show counts only if it has at least one episode in a file
        self._tell(20343, True)
        episodes = [e for e in pages('VideoLibrary.GetEpisodes', 'episodes', ['tvshowid', 'season', 'episode', 'file', 'streamdetails'])
                    if is_file(e.get('file'))]
        owned, shows = set(e.get('tvshowid') for e in episodes), {}
        for show in pages('VideoLibrary.GetTVShows', 'tvshows', about):
            self._seen(show)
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
            if show and self.here[_key('tvshow', show)]:  # the episodes of a show without id wait for it
                payload = dict(media(episode), showPath=show, season=to_int(episode.get('season')), episode=to_int(episode.get('episode')))
                waits = self._add('episodes', _key('episode', payload['path'], show, payload['season'], payload['episode']), payload, episode)
            if not waits:
                self._next(20360)
        self._flush('episodes')

    # ---- closing
    def _close(self):
        """Takes out of the site what is no longer in Kodi, or that it no longer accepts (an id that was removed)."""
        gone = [(key[0], entry[0]) for key, entry in self.site.items.items() if not self.here.get(key)]
        if not (gone or self.sent or self.deep):
            return {'status': 'ok', 'removed': 0}
        body = {'deviceId': self.run['deviceId'], 'filesRead': self.deep,
                'removedTitleIds': [ident for kind, ident in gone if kind != 'episode'],
                'removedEpisodeIds': [ident for kind, ident in gone if kind == 'episode']}
        answer = request('POST', '/api/kodi/library/changes', body)
        if answer.get('status') == 'confirm' and self.confirm and self.confirm(to_int(answer.get('removed'))):
            answer = request('POST', '/api/kodi/library/changes', dict(body, confirm=True))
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
            complete = self.deep and bool(self.here)
        finally:  # what was read is worth keeping even when the run is interrupted
            self.pool.shutdown()
            self.files.save(prune=complete)
        # an empty library is a source that is off or a new Kodi, not a clean-up
        answer = self._close() if self.here else {'status': 'empty'}
        status = answer.get('status')
        kinds = [key[0] for key, taken in self.here.items() if taken]
        answer.update(sent=self.sent, absent=self._absent(status), unmatched=self.unmatched, movies=kinds.count('movie'),
                      shows=kinds.count('tvshow'), episodes=kinds.count('episode'))
        log('Library compared with the site%s: status %s, %d sent, %d removed, %d without id' % (
            ' and with the files' if self.deep else '', status, self.sent, to_int(answer.get('removed')), len(self.unmatched)), xbmc.LOGINFO)
        return answer


def send(progress=None, confirm=None, **how):
    """progress(percent, text, label, going) -> False to cancel, going: how many are different and go to the site;
    confirm(count) -> True to let the site drop that many. how: see Sender."""
    return Sender(progress=progress, confirm=confirm, **how).send()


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
    """From the service: sends additions, changes and removals. changed: something changed in the library, or Kodi has just
    started; otherwise it is the daily look. Never removes a large part on its own.
    Returns False when it has to be tried again later."""
    addon = get_addon()
    if not setting_bool(addon, 'library_auto', False) or not has_key():
        return True
    if not changed and time.time() - _last_run[0] < AUTO_EVERY:
        return True
    if busy() or not _begin():
        return False
    started, bar, paused = time.time(), [], []
    lang = addon.getLocalizedString

    def progress(percent, _text, label, going):
        """Comparing is not shown, only sending, with how many go: the count of what was compared looked like the whole
        library was being sent."""
        _keep_alive()
        text = '%s: %d' % (xbmc.getLocalizedString(label), going)
        if not bar and going and time.time() - started >= BAR_AFTER:
            bar.append(xbmcgui.DialogProgressBG())
            bar[0].create(lang(30473), text)
        if bar:
            bar[0].update(percent, lang(30473), text)
        if xbmc.getCondVisibility('Player.HasVideo'):  # the disk and the network are for the video
            paused.append(True)
        return not aborted() and not paused
    try:
        answer = send(progress)
        _last_run[0] = time.time()
        gone = to_int(answer.get('removed')) if answer.get('status') == 'confirm' else 0
        _tell_once('gone', gone, lang(30482) % gone)
        _tell_once('unmatched', len(answer['unmatched']), waiting_text(answer['unmatched']))
        _tell_once('other', '', '')
    except Cancelled:
        pass
    except Exception as exc:  # never let the service die
        log('Library not sent: %s' % exc, xbmc.LOGWARNING)
        if getattr(exc, 'status', 0) == 409:  # said once; it is chosen in the settings
            name = exc.data.get('library') or 'Kodi'
            _last_run[0] = time.time()
            _tell_once('other', name, lang(30514) % name)
    finally:
        if bar:
            bar[0].close()
        _end()
    return not paused


def run_send(ask=True, take_over=False):
    """Settings button: compares everything, the files included, and sends what is different.
    take_over: this library takes the place of the one the account has."""
    addon = get_addon()
    name, lang = addon.getAddonInfo('name'), addon.getLocalizedString
    if not ensure_key() or (ask and not xbmcgui.Dialog().yesno(name, lang(30476))):
        return
    if not _begin():
        notify(lang(30479))
        return
    bar, other = xbmcgui.DialogProgress(), ''
    bar.create(lang(30473))

    def progress(percent, text, _label, _going):
        _keep_alive()
        bar.update(percent, text)
        return not bar.iscanceled()
    try:
        answer = send(progress, lambda count: take_over or xbmcgui.Dialog().yesno(name, lang(30480) % count), deep=True, compare=True,
                      again=True, take_over=take_over)
    except Cancelled:
        return
    except ApiError as exc:
        bar.close()
        log('Library not sent: %s' % exc, xbmc.LOGWARNING)
        other = exc.data.get('library') or 'Kodi' if exc.status == 409 else ''
        if not other:
            report_error(exc)
            return
    finally:
        bar.close()
        _end()
    if other:
        if xbmcgui.Dialog().yesno(name, lang(30513) % other):
            run_send(ask=False, take_over=True)
        return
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
