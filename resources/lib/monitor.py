# -*- coding: utf-8 -*-
"""Background service.

- Registers at www.starmovies.org the movies and episodes watched (to at least
  WATCHED_RATIO), from the library or from any streaming addon.
- Synchronises the collection after every video library scan / clean.
"""
import threading
import time
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urlparse

import xbmc
import xbmcvfs

from .starapi import ApiError, call, get_addon, has_credentials, jsonrpc, log, setting_bool, strip_xml, to_int

API_VERSION = '1.22'
WATCHED_RATIO = 0.8


def unwrap_image(url):
    if url and url.startswith('image://'):
        return unquote(url[8:]).rstrip('/')
    return url or ''


def plugin_source(*paths):
    for path in paths:
        if path and path.startswith('plugin://'):
            return urlparse(path).netloc
    return 'player'


# --------------------------------------------------------------------------
# One time migration from Last Played (versions < 7 kept the account there)
# --------------------------------------------------------------------------
def migrate_from_last_played(addon):
    if setting_bool(addon, 'migrated'):
        return
    addon.setSettingBool('migrated', True)
    path = xbmcvfs.translatePath('special://profile/addon_data/plugin.video.last_played/settings.xml')
    if not xbmcvfs.exists(path):
        return
    try:
        handle = xbmcvfs.File(path)
        root = ET.fromstring(bytes(handle.readBytes()))
        handle.close()
    except Exception:
        return
    old = {s.get('id'): (s.text or '') for s in root.iter('setting')}
    if old.get('starmovies') != 'true':
        return
    if not addon.getSetting('usr') and old.get('TMDBusr'):
        addon.setSetting('usr', old['TMDBusr'])
        addon.setSetting('pwd', old.get('TMDBpwd', ''))
    addon.setSettingBool('watch', True)
    addon.setSettingBool('watch_movies', old.get('smovies', 'true') == 'true')
    addon.setSettingBool('watch_tv', old.get('stv', 'true') == 'true')
    log('Settings imported from Last Played', xbmc.LOGINFO)


# --------------------------------------------------------------------------
# Watched registration
# --------------------------------------------------------------------------
def send_watched(info):
    try:
        _send_watched(info)
    except (ApiError, Exception) as exc:
        log('Could not register "%s": %s' % (info.get('title'), exc), xbmc.LOGWARNING)


def _send_watched(info):
    addon = get_addon()
    kind = 'M' if info['type'] == 'movie' else 'S'
    if not setting_bool(addon, 'watch_movies' if kind == 'M' else 'watch_tv', True) or not has_credentials():
        return

    kodi_id = info['id']
    imdb_id = tvdb_id = original_title = ''
    show, season, episode = info['show'], info['season'], info['episode']
    if kodi_id > 0 and kind == 'M':
        details = (jsonrpc('VideoLibrary.GetMovieDetails',
                           {'movieid': kodi_id, 'properties': ['imdbnumber', 'originaltitle']}) or {}).get('moviedetails') or {}
        imdb_id = details.get('imdbnumber', '')
        original_title = details.get('originaltitle', '')
    elif kodi_id > 0:
        details = (jsonrpc('VideoLibrary.GetEpisodeDetails',
                           {'episodeid': kodi_id, 'properties': ['tvshowid', 'season', 'episode']}) or {}).get('episodedetails') or {}
        if details:
            season, episode = details.get('season', season), details.get('episode', episode)
            show_details = (jsonrpc('VideoLibrary.GetTvShowDetails',
                                    {'tvshowid': details['tvshowid'], 'properties': ['imdbnumber', 'originaltitle']}) or {}).get('tvshowdetails') or {}
            show = show_details.get('label', show)
            original_title = show_details.get('originaltitle', '')
            tvdb_id = show_details.get('imdbnumber', '')

    answer = call('kodiWatch',
                  ('tmdbId', ''), ('tvdbId', tvdb_id), ('imdbId', imdb_id), ('kodiId', kodi_id),
                  ('title', info['title']), ('orgtitle', original_title), ('year', info['year']),
                  ('source', info['source']), ('type', kind), ('link', info['link']),
                  ('thumbnail', info['thumbnail']), ('fanart', info['fanart']),
                  ('showtitle', show), ('season', season), ('episode', episode),
                  ('version', API_VERSION), ('date', time.strftime('%Y-%m-%d')))
    log('Registered %s "%s": %s' % (kind, info['title'], strip_xml(answer)[:100]))


class WatchTracker(xbmc.Player):

    def __init__(self):
        super(WatchTracker, self).__init__()
        self._lock = threading.Lock()
        self._current = None

    def onAVStarted(self):
        try:
            info = self._collect()
        except Exception as exc:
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
        if setting_bool(get_addon(), 'watch'):
            threading.Thread(target=send_watched, args=(info,)).start()

    def _collect(self):
        if not setting_bool(get_addon(), 'watch'):
            return None
        players = jsonrpc('Player.GetActivePlayers') or []
        player = next((p for p in players if p.get('type') == 'video'), None)
        if not player:
            return None
        result = jsonrpc('Player.GetItem', {'playerid': player['playerid'], 'properties': [
            'title', 'year', 'showtitle', 'season', 'episode', 'file', 'art', 'runtime']})
        item = (result or {}).get('item') or {}
        if item.get('type') not in ('movie', 'episode'):
            return None
        try:
            playing = self.getPlayingFile()
        except RuntimeError:
            playing = ''
        art = item.get('art') or {}
        episode = to_int(item.get('episode'), -1)
        return {
            'type': item['type'],
            'id': to_int(item.get('id'), -1),
            'title': item.get('title') or item.get('label') or '',
            'year': to_int(item.get('year')) or '',
            'show': item.get('showtitle') or '',
            'season': to_int(item.get('season'), -1) if episode > 0 else '',
            'episode': episode if episode > 0 else '',
            'source': plugin_source(item.get('file'), xbmc.getInfoLabel('Container.FolderPath'),
                                    xbmc.getInfoLabel('ListItem.FolderPath')),
            'link': playing or item.get('file', ''),
            'thumbnail': unwrap_image(art.get('thumb') or art.get('poster')),
            'fanart': unwrap_image(art.get('fanart') or art.get('tvshow.fanart')),
            'position': 0.0,
            'duration': float(item.get('runtime') or 0),
        }


# --------------------------------------------------------------------------
# Collection sync after library updates
# --------------------------------------------------------------------------
class LibraryMonitor(xbmc.Monitor):

    @staticmethod
    def _sync(database):
        if database != 'video' or not has_credentials() or not setting_bool(get_addon(), 'auto_sync', True):
            return
        from .sync import sync_collection
        for video_type in ('S', 'M'):
            try:
                sync_collection(video_type)
            except Exception as exc:
                log('Collection sync failed: %s' % exc, xbmc.LOGWARNING)

    def onScanFinished(self, database):
        threading.Thread(target=self._sync, args=(database,)).start()

    def onCleanFinished(self, database):
        threading.Thread(target=self._sync, args=(database,)).start()


def run():
    migrate_from_last_played(get_addon())
    monitor = LibraryMonitor()
    tracker = WatchTracker()
    log('Service started', xbmc.LOGINFO)
    while not monitor.abortRequested():
        tracker.update_position()
        if monitor.waitForAbort(1):
            break
    del tracker
    del monitor
