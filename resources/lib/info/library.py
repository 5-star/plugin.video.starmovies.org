# -*- coding: utf-8 -*-
"""The Kodi video library by IMDb id: {imdb id: LibraryItem}, read once per use of the addon."""
import json

import xbmc

from .api import log, valid_imdb


class LibraryItem(object):

    def __init__(self, kind, dbid, path, watched, art):
        self.kind = kind          # 'movie' / 'tvshow'
        self.dbid = dbid
        self.path = path
        self.watched = watched
        self.art = art or {}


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


_index = None


def index():
    global _index
    if _index is None:
        found = {}
        shows = (jsonrpc('VideoLibrary.GetTVShows', {'properties': ['uniqueid', 'imdbnumber', 'file', 'playcount', 'art']})
                 or {}).get('tvshows') or []
        for show in shows:
            imdb = imdb_of(show)
            if imdb:
                found[imdb] = LibraryItem('tvshow', show['tvshowid'], show.get('file', ''),
                                          (show.get('playcount') or 0) > 0, show.get('art'))
        movies = (jsonrpc('VideoLibrary.GetMovies', {'properties': ['uniqueid', 'imdbnumber', 'file', 'playcount', 'art']})
                  or {}).get('movies') or []
        for movie in movies:  # a movie wins over a show with the same id
            imdb = imdb_of(movie)
            if imdb:
                found[imdb] = LibraryItem('movie', movie['movieid'], movie.get('file', ''),
                                          (movie.get('playcount') or 0) > 0, movie.get('art'))
        _index = found
        log('Library: %d titles with an IMDb id' % len(found))
    return _index


def lookup(imdb_id):
    return index().get(imdb_id)


def imdb_of_listitem(info):
    """IMDb id of the focused item (info(label) reads ListItem.<label>); an episode / season gives its TV show."""
    imdb = valid_imdb(info('UniqueID(imdb)')) or valid_imdb(info('IMDBNumber'))
    dbtype, dbid = info('DBTYPE'), info('DBID')
    if imdb and dbtype not in ('episode', 'season'):
        return imdb
    if not dbid.isdigit():
        return imdb if dbtype not in ('episode', 'season') else ''
    dbid = int(dbid)
    if dbtype == 'movie':
        details = (jsonrpc('VideoLibrary.GetMovieDetails', {'movieid': dbid, 'properties': ['uniqueid', 'imdbnumber']})
                   or {}).get('moviedetails') or {}
        return imdb_of(details)
    if dbtype in ('episode', 'season'):
        method, key, result = (('VideoLibrary.GetEpisodeDetails', 'episodeid', 'episodedetails') if dbtype == 'episode'
                               else ('VideoLibrary.GetSeasonDetails', 'seasonid', 'seasondetails'))
        dbid = ((jsonrpc(method, {key: dbid, 'properties': ['tvshowid']}) or {}).get(result) or {}).get('tvshowid')
        if not dbid:
            return ''
    details = (jsonrpc('VideoLibrary.GetTVShowDetails', {'tvshowid': int(dbid), 'properties': ['uniqueid', 'imdbnumber']})
               or {}).get('tvshowdetails') or {}
    return imdb_of(details)


def play(item):
    """Plays a movie; a TV show opens in the library."""
    if item.kind == 'movie':
        jsonrpc('Player.Open', {'item': {'movieid': item.dbid}})
    else:
        xbmc.executebuiltin('ActivateWindow(Videos,videodb://tvshows/titles/%d/,return)' % item.dbid)
