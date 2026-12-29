# -*- coding: utf-8 -*-
"""Background service: keeps www.starmovies.org in step with what is watched in Kodi.

- movies and episodes played to at least WATCHED_RATIO (library or any addon that provides an imdb id)
- library items marked watched / unwatched by hand in Kodi (VideoLibrary.OnUpdate)
A TV show is sent with its furthest watched episode (season / episode): the site keeps the furthest one, by season and
episode, not the last one watched.
"""
import json
import queue
import threading
import time

import xbmc
import xbmcgui

from . import collection, libindex
from .starapi import (ApiError, episode_label, furthest_episodes, get_addon, has_key, imdb_of, is_muted, jsonrpc, log,
                      set_watched, setting_bool, to_int, valid_imdb)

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
# context menu items: setting -> Home window property read by their <visible> in addon.xml ("off" hides the item)
CONTEXT_ITEMS = {'ctx_info': 'starmovies.ctx.info', 'ctx_rate': 'starmovies.ctx.rate', 'ctx_lists': 'starmovies.ctx.lists',
                 'ctx_subs': 'starmovies.ctx.subs'}


DEDUPE_SECONDS = 120
_sent = {}  # (imdb, season, episode) -> (watched, time): playing to the end also fires VideoLibrary.OnUpdate, send once
_sent_lock = threading.Lock()


def send_watched(info, watched=True):
    """info: imdb, title and, for an episode of a TV show, the show's imdb with season / episode."""
    addon = get_addon()
    now = time.time()
    season, episode = to_int(info.get('season')), to_int(info.get('episode'))
    key = (info['imdb'], season, episode)
    with _sent_lock:
        last = _sent.get(key)
        if last and last[0] == watched and now - last[1] < DEDUPE_SECONDS:
            return
        _sent[key] = (watched, now)
    title = ('%s %s' % (info['title'], episode_label(season, episode))).strip() if watched else info['title']
    try:
        set_watched(info['imdb'], watched, time.strftime('%Y-%m-%d') if watched else None, season, episode)
    except ApiError as exc:
        with _sent_lock:
            _sent.pop(key, None)
        log('Could not mark "%s" (%s) as %s: %s' % (title, info['imdb'],
                                                     'watched' if watched else 'unwatched', exc), xbmc.LOGWARNING)
        return
    log('Marked as %s: %s (%s)' % ('watched' if watched else 'unwatched', title, info['imdb']), xbmc.LOGINFO)
    if setting_bool(addon, 'watch_notify', True):
        xbmcgui.Dialog().notification(addon.getAddonInfo('name'),
                                      addon.getLocalizedString(30100 if watched else 30141) % title,
                                      addon.getAddonInfo('icon'), 3000, False)


def publish_context_items():
    """addon.xml cannot read addon settings, so each context item's switch is mirrored in a Home window property."""
    addon, home = get_addon(), xbmcgui.Window(10000)  # a new Addon object: the settings as they are now
    for setting_id, prop in CONTEXT_ITEMS.items():
        home.setProperty(prop, 'on' if setting_bool(addon, setting_id, True) else 'off')


class LibraryMonitor(xbmc.Monitor):
    """Sends the watched / unwatched state when it is changed by hand in the Kodi library."""

    def __init__(self):
        super(LibraryMonitor, self).__init__()
        self._rebuild_timer = None
        self._pending = self._send_id = None
        self._timer_lock = threading.Lock()
        self._queue = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def onSettingsChanged(self):
        publish_context_items()

    def onNotification(self, sender, method, data):
        if method in LIBRARY_CHANGES:  # the local copy of the library is rebuilt once things settle
            libindex.mark_dirty()
            self._changes_settle(self._library_changed)
            return
        if method != 'VideoLibrary.OnUpdate' or is_muted():
            return
        try:
            payload = json.loads(data)
            item = payload.get('item') or {}
            media_type, dbid = item.get('type'), to_int(item.get('id'), -1)
            if media_type in LIBRARY_TYPES and 'playcount' not in payload:
                self._changes_settle()  # added, edited, or its video and audio details were read
            if media_type not in LIBRARY_TYPES or dbid < 0 or 'playcount' not in payload:
                return  # resume points and the like carry no playcount
            self._queue.put((media_type, dbid, to_int(payload['playcount']) > 0))
        except (ValueError, TypeError, AttributeError) as exc:
            log('Ignored library notification: %s' % exc)

    def _changes_settle(self, action=None):
        """Runs action (default: only send the library) once there are no more changes. A pending rebuild is kept."""
        with self._timer_lock:
            if self._rebuild_timer:
                self._rebuild_timer.cancel()
            self._pending = action or self._pending or self._send_library
            self._rebuild_timer = threading.Timer(REBUILD_DELAY, self._settled)
            self._rebuild_timer.daemon = True
            self._rebuild_timer.start()

    def _settled(self):
        with self._timer_lock:
            action, self._pending = self._pending, None
        if action:
            action()

    def _library_changed(self):
        libindex.refresh()
        self._send_library()

    def _send_library(self):
        """While Kodi scans, plays or is already sending, tries again later; a newer change takes over the wait."""
        self._send_id = mine = object()
        while not collection.run_auto(True, self.abortRequested):
            if self.waitForAbort(60) or self._send_id is not mine:
                return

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
        if media_type == 'movie':
            details = (jsonrpc(method, {key: dbid, 'properties': ['title', 'uniqueid', 'imdbnumber']}) or {}).get(result) or {}
            imdb = imdb_of(details)
            if imdb:
                send_watched({'imdb': imdb, 'title': details.get('title') or imdb}, watched)
            return
        # the site keeps one line per TV show with its furthest watched episode
        if media_type == 'tvshow':
            show_id = dbid
        else:
            details = (jsonrpc(method, {key: dbid, 'properties': ['tvshowid'] + (['title', 'uniqueid'] if media_type == 'episode' else [])})
                       or {}).get(result) or {}
            show_id = to_int(details.get('tvshowid'), -1)
        if show_id < 0:
            return
        show = (jsonrpc('VideoLibrary.GetTVShowDetails', {'tvshowid': show_id, 'properties': ['title', 'uniqueid', 'imdbnumber']})
                or {}).get('tvshowdetails') or {}
        imdb = imdb_of(show)
        if not imdb:
            if media_type == 'episode' and imdb_of(details):  # a movie in IMDb (episodes.py)
                send_watched({'imdb': imdb_of(details), 'title': details.get('title') or imdb_of(details)}, watched)
            return
        furthest = furthest_episodes(show_id).get(show_id)
        info = {'imdb': imdb, 'title': show.get('title') or imdb}
        if watched and furthest:
            info['season'], info['episode'] = furthest
            send_watched(info, True)
        elif not watched and not furthest:  # nothing of it is watched any more
            send_watched(info, False)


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
        title = tag.getTitle() or xbmc.getInfoLabel('Player.Title')
        info = {'position': 0.0, 'duration': float(to_int(tag.getDuration()))}
        if not imdb and media_type == 'episode':  # an addon's episode: its TV show, with the season / episode
            imdb = valid_imdb(tag.getUniqueID('tvshow.imdb'))
            if imdb and tag.getEpisode() > 0:
                title = tag.getTVShowTitle() or title
                info['season'], info['episode'] = max(0, tag.getSeason()), tag.getEpisode()
        if not imdb:  # addon item: the imdb id the addon set
            imdb = valid_imdb(tag.getUniqueID('imdb')) or valid_imdb(tag.getIMDBNumber())
        if not imdb:
            log('No imdb id, not registered: %s' % title)
            return None
        info.update(imdb=imdb, title=title)
        return info


def _daily_library(monitor):
    """At startup, what changed while this Kodi was off; then once a day the subtitles added next to the files, which
    do not change the Kodi library."""
    wait, startup = STARTUP_DELAY * 4, True
    while not monitor.waitForAbort(wait):
        if collection.run_auto(startup, monitor.abortRequested):
            startup, wait = False, 3600
        else:
            wait = 60


def run():
    publish_context_items()
    monitor = LibraryMonitor()
    tracker = WatchTracker()
    log('Service started', xbmc.LOGINFO)
    startup = threading.Timer(STARTUP_DELAY, libindex.refresh)  # the first page then finds the library copy ready
    startup.daemon = True
    startup.start()
    daily = threading.Thread(target=_daily_library, args=(monitor,))
    daily.daemon = True
    daily.start()
    while not monitor.abortRequested():
        tracker.update_position()
        if monitor.waitForAbort(1):
            break
    del tracker
