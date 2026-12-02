# -*- coding: utf-8 -*-
"""Background service: keeps www.starmovies.org in step with what is watched in Kodi.

- movies and episodes played to at least WATCHED_RATIO (library or any addon that provides an imdb id)
- library items marked watched / unwatched by hand in Kodi (VideoLibrary.OnUpdate)
"""
import json
import queue
import threading
import time

import xbmc
import xbmcgui

from . import libindex
from .starapi import (ApiError, get_addon, has_key, imdb_of, is_muted, jsonrpc, log, set_watched, setting_bool,
                      to_int, valid_imdb)

WATCHED_RATIO = 0.8
LIBRARY_CHANGES = ('VideoLibrary.OnScanFinished', 'VideoLibrary.OnCleanFinished', 'VideoLibrary.OnRemove')
REBUILD_DELAY = 20  # seconds without further changes before the library copy is rebuilt
STARTUP_DELAY = 30  # seconds after Kodi starts, when its JSON-RPC is ready
DETAILS = {'movie': ('VideoLibrary.GetMovieDetails', 'movieid', 'moviedetails'),
           'episode': ('VideoLibrary.GetEpisodeDetails', 'episodeid', 'episodedetails')}
# library item types followed when changed by hand; episodes and seasons are reported as their TV show
LIBRARY_TYPES = {'movie': DETAILS['movie'], 'episode': DETAILS['episode'],
                 'season': ('VideoLibrary.GetSeasonDetails', 'seasonid', 'seasondetails'),
                 'tvshow': ('VideoLibrary.GetTVShowDetails', 'tvshowid', 'tvshowdetails')}


DEDUPE_SECONDS = 120
_sent = {}  # imdb -> (watched, time): playing to the end also fires VideoLibrary.OnUpdate, send once
_sent_lock = threading.Lock()


def send_watched(info, watched=True):
    addon = get_addon()
    now = time.time()
    with _sent_lock:
        last = _sent.get(info['imdb'])
        if last and last[0] == watched and now - last[1] < DEDUPE_SECONDS:
            return
        _sent[info['imdb']] = (watched, now)
    try:
        set_watched(info['imdb'], watched, time.strftime('%Y-%m-%d') if watched else None)
    except ApiError as exc:
        with _sent_lock:
            _sent.pop(info['imdb'], None)
        log('Could not mark "%s" (%s) as %s: %s' % (info['title'], info['imdb'],
                                                     'watched' if watched else 'unwatched', exc), xbmc.LOGWARNING)
        return
    log('Marked as %s: %s (%s)' % ('watched' if watched else 'unwatched', info['title'], info['imdb']), xbmc.LOGINFO)
    if setting_bool(addon, 'watch_notify', True):
        xbmcgui.Dialog().notification(addon.getAddonInfo('name'),
                                      addon.getLocalizedString(30100 if watched else 30141) % info['title'],
                                      addon.getAddonInfo('icon'), 3000, False)


class LibraryMonitor(xbmc.Monitor):
    """Sends the watched / unwatched state when it is changed by hand in the Kodi library."""

    def __init__(self):
        super(LibraryMonitor, self).__init__()
        self._rebuild_timer = None
        self._queue = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def onNotification(self, sender, method, data):
        if method in LIBRARY_CHANGES:  # the local copy of the library is rebuilt once things settle
            libindex.mark_dirty()
            if self._rebuild_timer:
                self._rebuild_timer.cancel()
            self._rebuild_timer = threading.Timer(REBUILD_DELAY, libindex.refresh)
            self._rebuild_timer.daemon = True
            self._rebuild_timer.start()
            return
        if method != 'VideoLibrary.OnUpdate' or is_muted():
            return
        try:
            payload = json.loads(data)
            item = payload.get('item') or {}
            media_type, dbid = item.get('type'), to_int(item.get('id'), -1)
            if media_type not in LIBRARY_TYPES or dbid < 0 or 'playcount' not in payload:
                return  # resume points and the like carry no playcount
            self._queue.put((media_type, dbid, to_int(payload['playcount']) > 0))
        except (ValueError, TypeError, AttributeError) as exc:
            log('Ignored library notification: %s' % exc)

    def _worker(self):
        while not self.abortRequested():
            try:
                media_type, dbid, watched = self._queue.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self._handle(media_type, dbid, watched)
            except Exception as exc:  # never let the worker die
                log('Library change not sent: %s' % exc, xbmc.LOGWARNING)

    @staticmethod
    def _handle(media_type, dbid, watched):
        addon = get_addon()
        if not has_key() or is_muted():
            return
        if not setting_bool(addon, 'watch_movies' if media_type == 'movie' else 'watch_tv', True):
            return
        method, key, result = LIBRARY_TYPES[media_type]
        props = ['title', 'uniqueid', 'imdbnumber'] if media_type in ('movie', 'tvshow') else ['title', 'tvshowid']
        details = (jsonrpc(method, {key: dbid, 'properties': props}) or {}).get(result) or {}
        if media_type in ('episode', 'season'):
            # the site tracks the series, not its episodes: report the series, watched once all of it is watched
            show_id = to_int(details.get('tvshowid'), -1)
            if show_id < 0:
                return
            details = (jsonrpc('VideoLibrary.GetTVShowDetails',
                               {'tvshowid': show_id, 'properties': ['title', 'uniqueid', 'imdbnumber', 'playcount']})
                       or {}).get('tvshowdetails') or {}
            show_watched = to_int(details.get('playcount')) > 0
            if watched and not show_watched:
                return  # one more episode watched, the series is not finished yet
            watched = show_watched if watched else False
        imdb = imdb_of(details)
        if imdb:
            send_watched({'imdb': imdb, 'title': details.get('title') or imdb}, watched)


class WatchTracker(xbmc.Player):

    def __init__(self):
        super(WatchTracker, self).__init__()
        self._lock = threading.Lock()
        self._current = None

    def onAVStarted(self):
        try:
            info = self._collect()
        except Exception as exc:  # never let the service die
            log('Could not read the playing item: %s' % exc, xbmc.LOGWARNING)
            info = None
        with self._lock:
            previous, self._current = self._current, info
        self._finish(previous, ended=False)  # playlist moved on

    def onPlayBackStopped(self):
        self._end(False)

    def onPlayBackEnded(self):
        self._end(True)

    def onPlayBackError(self):
        with self._lock:
            self._current = None

    def update_position(self):
        with self._lock:
            current = self._current
        if not current or not self.isPlaying():
            return
        try:
            current['position'], total = self.getTime(), self.getTotalTime()
        except RuntimeError:
            return
        if total > 0:
            current['duration'] = total

    def _end(self, ended):
        with self._lock:
            current, self._current = self._current, None
        self._finish(current, ended)

    @staticmethod
    def _finish(info, ended):
        if not info:
            return
        duration = info['duration']
        if not ended and (duration <= 0 or info['position'] / duration < WATCHED_RATIO):
            return
        threading.Thread(target=send_watched, args=(info,)).start()

    def _collect(self):
        addon = get_addon()
        if not has_key() or not self.isPlayingVideo():
            return None
        tag = self.getVideoInfoTag()
        media_type = tag.getMediaType()
        if media_type not in DETAILS:
            return None
        if not setting_bool(addon, 'watch_movies' if media_type == 'movie' else 'watch_tv', True):
            return None
        if media_type == 'episode' and tag.getDbId() > 0:
            return None  # library episodes: the library change is reported as the TV show
        imdb = ''
        dbid = tag.getDbId()
        if dbid and dbid > 0:  # library item: ask the library
            method, key, result = DETAILS[media_type]
            details = (jsonrpc(method, {key: dbid, 'properties': ['uniqueid', 'imdbnumber']}) or {}).get(result) or {}
            imdb = imdb_of(details)
        if not imdb:  # addon item: the imdb id the addon set
            imdb = valid_imdb(tag.getUniqueID('imdb')) or valid_imdb(tag.getIMDBNumber())
        title = tag.getTitle() or xbmc.getInfoLabel('Player.Title')
        if not imdb:
            log('No imdb id, not registered: %s' % title)
            return None
        return {'imdb': imdb, 'title': title, 'position': 0.0, 'duration': float(to_int(tag.getDuration()))}


def run():
    monitor = LibraryMonitor()
    tracker = WatchTracker()
    log('Service started', xbmc.LOGINFO)
    startup = threading.Timer(STARTUP_DELAY, libindex.refresh)  # the first page then finds the library copy ready
    startup.daemon = True
    startup.start()
    while not monitor.abortRequested():
        tracker.update_position()
        if monitor.waitForAbort(1):
            break
    del tracker
