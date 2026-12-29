# -*- coding: utf-8 -*-
"""The Kodi video library by IMDb id: {imdb id: LibraryItem}, looked up in the addon's local copy of it."""
import json

import xbmc

from .. import libindex
from .api import log, valid_imdb


class LibraryItem(object):

    def __init__(self, kind, dbid, path):
        self.kind = kind          # 'movie' / 'tvshow' / 'episode' (one that is a movie in IMDb)
        self.dbid = dbid
        self.path = path
        self._art = None

    @property
    def art(self):
        """The item's artwork, asked of Kodi only when it is needed."""
        if self._art is None:
            method, key, result = {'movie': ('VideoLibrary.GetMovieDetails', 'movieid', 'moviedetails'),
                                   'episode': ('VideoLibrary.GetEpisodeDetails', 'episodeid', 'episodedetails'),
                                   'tvshow': ('VideoLibrary.GetTVShowDetails', 'tvshowid', 'tvshowdetails')}[self.kind]
            self._art = ((jsonrpc(method, {key: self.dbid, 'properties': ['art']}) or {}).get(result) or {}).get('art') or {}
        return self._art


def jsonrpc(method, params=None):
    request = {'jsonrpc': '2.0', 'id': 1, 'method': method}
    if params is not None:
        request['params'] = params
    try:
        response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    except ValueError:
        return None
    if 'error' in response:
        log('JSON-RPC %s failed: %s' % (method, response['error']), xbmc.LOGWARNING)
        return None
    return response.get('result')


def imdb_of(item):
    return valid_imdb((item.get('uniqueid') or {}).get('imdb')) or valid_imdb(item.get('imdbnumber'))


def lookup_many(imdb_ids):
    """{imdb id: LibraryItem} of the given ids that are in the library, from the addon's local copy of it (libindex,
    kept up to date by the service): one small query instead of reading the whole library each time."""
    return dict((imdb, LibraryItem(kind, dbid, path)) for imdb, (kind, dbid, path) in libindex.lookup(imdb_ids).items())


def lookup(imdb_id):
    return lookup_many([imdb_id]).get(imdb_id)


def imdb_of_listitem(info):
    """IMDb id of the focused item (info(label) reads ListItem.<label>); an episode / season gives its TV show, or
    itself when that one has no id and the episode is a movie in IMDb."""
    imdb = valid_imdb(info('UniqueID(imdb)')) or valid_imdb(info('IMDBNumber'))
    dbtype, dbid = info('DBTYPE'), info('DBID')
    if imdb and dbtype not in ('episode', 'season'):
        return imdb
    if not dbid.isdigit():
        return imdb if dbtype not in ('episode', 'season') else ''
    dbid, own = int(dbid), ''
    if dbtype == 'movie':
        details = (jsonrpc('VideoLibrary.GetMovieDetails', {'movieid': dbid, 'properties': ['uniqueid', 'imdbnumber']})
                   or {}).get('moviedetails') or {}
        return imdb_of(details)
    if dbtype in ('episode', 'season'):
        method, key, result = (('VideoLibrary.GetEpisodeDetails', 'episodeid', 'episodedetails') if dbtype == 'episode'
                               else ('VideoLibrary.GetSeasonDetails', 'seasonid', 'seasondetails'))
        item = (jsonrpc(method, {key: dbid, 'properties': ['tvshowid'] + (['uniqueid'] if dbtype == 'episode' else [])})
                or {}).get(result) or {}
        dbid, own = item.get('tvshowid'), imdb_of(item)
        if not dbid:
            return ''
    details = (jsonrpc('VideoLibrary.GetTVShowDetails', {'tvshowid': int(dbid), 'properties': ['uniqueid', 'imdbnumber']})
               or {}).get('tvshowdetails') or {}
    return imdb_of(details) or own


def play(item):
    """Plays a movie; a TV show opens in the library."""
    if item.kind != 'tvshow':
        jsonrpc('Player.Open', {'item': {item.kind + 'id': item.dbid}})
    else:
        xbmc.executebuiltin('ActivateWindow(Videos,videodb://tvshows/titles/%d/,return)' % item.dbid)
