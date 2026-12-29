# -*- coding: utf-8 -*-
"""TV shows that IMDb does not have as such: each episode is a movie there ("When Louis Met... Jimmy").

When the library is sent, a show without imdb id has its episodes looked up among the movies of the site. Each one found
goes to the library of the site as that movie, with its own file, and the id is written in the episode in Kodi: from then
on the rest of the addon (watched, ratings, information) knows it. In Kodi it goes on being a TV show.

What was looked up is kept, so that only new episodes are looked up again; sending everything tries again the ones that
were not found.
"""
import os
import re
import unicodedata
import urllib.parse

import xbmc

from . import libindex, subtitles
from .starapi import ApiError, imdb_of, jsonrpc, log, request, to_int, valid_imdb

FOUND_FILE = 'library_episodes.json'  # {path of the show: {path of the episode: imdb id, '' = not found}}
MOST = 60  # each episode is a request, and they count for the daily limit of the account
SMALL = ('the', 'a', 'an', 'and')
PROPERTIES = ['title', 'uniqueid', 'firstaired', 'file', 'season', 'episode', 'playcount', 'lastplayed', 'userrating']


# --------------------------------------------------------------------------
# Kodi
# --------------------------------------------------------------------------
def of_show(tvshowid):
    return (jsonrpc('VideoLibrary.GetEpisodes', {'tvshowid': tvshowid, 'properties': PROPERTIES}) or {}).get('episodes') or []


def as_movies(shows):
    """[(imdb id, episode)] of the episodes that are movies in IMDb. shows: items of Kodi, with their ids."""
    return [(imdb_of(episode), episode) for show in shows if not imdb_of(show)
            for episode in of_show(show['tvshowid']) if imdb_of(episode)]


# --------------------------------------------------------------------------
# Looking them up
# --------------------------------------------------------------------------
def _words(text):
    text = unicodedata.normalize('NFKD', text or '').casefold()
    text = re.sub(r"['\u2019]", '', ''.join(c for c in text if not unicodedata.combining(c)))
    return [w for w in re.findall(r'\w+', text) if w not in SMALL]


def _begins(words, start):
    return bool(start) and words[:len(start)] == start


def pick(found, show, episode, year, known=''):
    """The id of the only movie of found that can be that episode, or ''. The title has to begin with the one of the show;
    after it, one can say more than the other: "When Louis Met... Jimmy" is "Jimmy Savile".
    known: the id Kodi has, right when the site has it as one of those movies."""
    show, episode = _words(show), _words(episode)
    exact, near = set(), set()
    for entry in found:
        imdb = valid_imdb(entry.get('id'))
        if not imdb:
            continue
        for title in (entry.get('title'), entry.get('originalTitle')):
            words = _words(title)
            if not _begins(words, show):
                continue
            if imdb == known:
                return imdb
            rest, when = words[len(show):], to_int(entry.get('year'))
            if year and when and abs(year - when) > 1:
                continue
            if rest and rest == episode:
                exact.add(imdb)
            elif year and when and (_begins(rest, episode) or _begins(episode, rest)):
                near.add(imdb)
    sure = exact or near
    return sure.pop() if len(sure) == 1 else ''


def _look_up(show, episode, known):
    year = to_int((episode.get('firstaired') or '')[:4])
    query = {'title': '%s %s' % (show.get('title') or '', episode.get('title') or ''), 'type': 'movie'}
    if year:
        query['year'] = year
    found = request('GET', '/api/kodi/similar?' + urllib.parse.urlencode(query)).get('items') or []
    return pick(found, show.get('title'), episode.get('title'), year, known)


def _save_in_kodi(episode, imdb):
    if imdb_of(episode) == imdb:
        return False
    if jsonrpc('VideoLibrary.SetEpisodeDetails', {'episodeid': episode['episodeid'], 'uniqueid': {'imdb': imdb}}) is None:
        log('The id %s of "%s" is kept in the addon only' % (imdb, episode.get('title')), xbmc.LOGWARNING)
        return False
    return True


def find(show, again=False):
    """{path of the episode: imdb id of its movie} of a show without id. again: also the ones that were not found before.
    A problem with the site is raised when an episode was never looked up: without the answer it would look like a movie that
    is gone."""
    path = subtitles.clean_path(show.get('file'))
    items = of_show(show['tvshowid'])
    store_path = os.path.join(subtitles.profile_folder(), FOUND_FILE)
    store = subtitles.read_json(store_path)
    before = store.get(path) or {}
    if not items:  # Kodi did not answer
        return dict((file, imdb) for file, imdb in before.items() if imdb)
    ids, written = {}, False
    asking = len(items) <= MOST
    for episode in items:
        file, known = subtitles.clean_path(episode.get('file')), imdb_of(episode)
        ids[file] = before.get(file)
        if asking and (ids[file] is None or (again and not ids[file])):
            try:
                ids[file] = _look_up(show, episode, known)
            except ApiError as exc:
                log('Episodes of "%s" not looked up: %s' % (show.get('title'), exc), xbmc.LOGWARNING)
                if ids[file] is None:
                    raise
                asking = False
        if ids[file]:
            written = _save_in_kodi(episode, ids[file]) or written
    ids = dict((file, imdb) for file, imdb in ids.items() if imdb is not None)
    if ids != before:
        store[path] = ids
        subtitles.write_json(store_path, store)
        log('"%s": %d of %d episodes are movies in IMDb' % (show.get('title'), sum(1 for i in ids.values() if i), len(items)), xbmc.LOGINFO)
    if written:
        libindex.mark_dirty()
    return dict((file, imdb) for file, imdb in ids.items() if imdb)


def is_movie(path):
    """Whether the site has the file of that episode as a movie."""
    store = subtitles.read_json(os.path.join(subtitles.profile_folder(), FOUND_FILE))
    return any(episodes.get(subtitles.clean_path(path)) for episodes in store.values())
