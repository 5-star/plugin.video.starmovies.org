# -*- coding: utf-8 -*-
"""A local, indexed copy of the Kodi video library: {imdb id: (kind, dbid, file)}. kind: movie, tvshow, or episode
(of a TV show that IMDb does not have, whose episodes are movies there).

Every page of a list needs to know which of its titles are already in the Kodi library. Asking Kodi for the
whole library each time (thousands of movies) is slow on a TV box, so the library is read once into a small
SQLite database in the addon's profile, kept between sessions, and a page only looks up the ~50 ids it shows.

The copy is rebuilt only when the library changes: the title counts differ, or the library was scanned /
cleaned / had something removed (the service marks it dirty). Never because of the time that has passed.
"""
import os
import sqlite3
import time

import xbmc
import xbmcvfs

from .starapi import get_addon, imdb_of, jsonrpc, log

_PROPERTIES = ['uniqueid', 'imdbnumber', 'file']


def _connect():
    folder = xbmcvfs.translatePath(get_addon().getAddonInfo('profile'))
    if not xbmcvfs.exists(folder):
        xbmcvfs.mkdirs(folder)
    conn = sqlite3.connect(os.path.join(folder, 'library_index.db'), timeout=30)
    conn.execute('CREATE TABLE IF NOT EXISTS lib (imdb TEXT PRIMARY KEY, kind TEXT NOT NULL, '
                 'dbid INTEGER NOT NULL, file TEXT NOT NULL) WITHOUT ROWID')
    conn.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID')
    return conn


def _meta(conn):
    return dict(conn.execute('SELECT key, value FROM meta'))


def _totals():
    """(movies, tv shows) in the Kodi library, read without loading them; None when Kodi does not answer."""
    counts = []
    for method in ('VideoLibrary.GetMovies', 'VideoLibrary.GetTVShows'):
        result = jsonrpc(method, {'properties': [], 'limits': {'start': 0, 'end': 1}})
        total = ((result or {}).get('limits') or {}).get('total')
        if total is None:
            return None
        counts.append(int(total))
    return tuple(counts)


def _is_current(conn):
    meta = _meta(conn)
    if 'built_at' not in meta or meta.get('dirty') == '1':
        return False
    totals = _totals()
    if totals is None:  # Kodi is busy: keep using the copy we have
        return True
    return (int(meta.get('movies', -1)), int(meta.get('shows', -1))) == totals


def rebuild(conn=None):
    """Read the whole Kodi library once and replace the local copy."""
    own = conn is None
    conn = conn or _connect()
    try:
        movies = (jsonrpc('VideoLibrary.GetMovies', {'properties': _PROPERTIES}) or {}).get('movies')
        shows = (jsonrpc('VideoLibrary.GetTVShows', {'properties': _PROPERTIES}) or {}).get('tvshows')
        if movies is None or shows is None:
            log('Library index not rebuilt: Kodi did not answer', xbmc.LOGWARNING)
            return False
        from . import episodes  # it marks this copy as old
        rows = dict((imdb, (imdb, 'episode', item['episodeid'], item.get('file', ''))) for imdb, item in episodes.as_movies(shows))
        for show in shows:
            imdb = imdb_of(show)
            if imdb:
                rows[imdb] = (imdb, 'tvshow', show['tvshowid'], show.get('file', ''))
        for movie in movies:  # a movie wins over a show with the same id
            imdb = imdb_of(movie)
            if imdb:
                rows[imdb] = (imdb, 'movie', movie['movieid'], movie.get('file', ''))
        with conn:  # one transaction: readers see the old copy or the new one, never half
            conn.execute('DELETE FROM lib')
            conn.executemany('INSERT INTO lib VALUES (?, ?, ?, ?)', list(rows.values()))
            conn.execute('DELETE FROM meta')
            conn.executemany('INSERT INTO meta VALUES (?, ?)', [
                ('built_at', str(time.time())), ('movies', str(len(movies))), ('shows', str(len(shows))), ('dirty', '0')])
        log('Library index rebuilt: %d movies, %d shows, %d with an imdb id' % (len(movies), len(shows), len(rows)))
        return True
    finally:
        if own:
            conn.close()


def refresh():
    """Bring the copy up to date if the library changed (used by the service, in the background)."""
    try:
        conn = _connect()
        try:
            if not _is_current(conn):
                rebuild(conn)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log('Library index not refreshed: %s' % exc, xbmc.LOGWARNING)


def mark_dirty():
    """The library was scanned / cleaned / had items removed: rebuild the copy on its next use."""
    try:
        conn = _connect()
        try:
            with conn:
                conn.execute("INSERT OR REPLACE INTO meta VALUES ('dirty', '1')")
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log('Library index not marked: %s' % exc, xbmc.LOGWARNING)


def lookup(imdb_ids):
    """{imdb id: (kind, dbid, file)} for the given ids that are in the Kodi library.

    A problem with the copy never breaks a page: the titles are then shown as not in the library.
    """
    ids = sorted(set(i for i in imdb_ids if i))
    if not ids:
        return {}
    found = {}
    try:
        conn = _connect()
        try:
            if not _is_current(conn):
                rebuild(conn)
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                query = 'SELECT imdb, kind, dbid, file FROM lib WHERE imdb IN (%s)' % ','.join('?' * len(chunk))
                for imdb, kind, dbid, path in conn.execute(query, chunk):
                    found[imdb] = (kind, dbid, path)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log('Library index unavailable: %s' % exc, xbmc.LOGWARNING)
    return found
