# -*- coding: utf-8 -*-
"""Settings buttons: synchronise the Kodi library with www.starmovies.org, in both directions
(watched status and ratings of movies and TV shows), with a preview of what will be done.
A TV show's watched status is its furthest watched episode (season / episode order, not the order they were watched):
Kodi's furthest one is sent when it is further than the site's; the site's is received by marking every episode up to
it as watched."""
import json
import os
import time

import xbmcgui
import xbmcvfs

from . import episodes
from .actions import ensure_key, report_error
from .starapi import (ApiError, episode_label, furthest_episodes, get_addon, imdb_of, jsonrpc, list_page, mute, rate,
                      set_watched, to_int, valid_imdb)

LOCAL_PROPERTIES = ['title', 'year', 'uniqueid', 'imdbnumber', 'playcount', 'lastplayed', 'userrating']
SET_DETAILS = {'movie': ('VideoLibrary.SetMovieDetails', 'movieid'),
               'tvshow': ('VideoLibrary.SetTVShowDetails', 'tvshowid'),
               'episode': ('VideoLibrary.SetEpisodeDetails', 'episodeid')}  # one that is a movie in IMDb


def lang(string_id):
    return get_addon().getLocalizedString(string_id)


# --------------------------------------------------------------------------
# Reading both sides
# --------------------------------------------------------------------------
def local_titles():
    """{imdb id: item} for the movies and TV shows of the Kodi library."""
    found = {}

    def add(kind, dbid, imdb, item, title):
        found.setdefault(imdb, {'kind': kind, 'id': dbid, 'imdb': imdb, 'title': title or imdb,
                                'year': to_int(item.get('year')), 'playcount': to_int(item.get('playcount')),
                                'lastplayed': str(item.get('lastplayed') or '')[:10],
                                'userrating': to_int(item.get('userrating')), 'last': (0, 0)})
    for kind, method, key, listing in (('movie', 'VideoLibrary.GetMovies', 'movieid', 'movies'),
                                       ('tvshow', 'VideoLibrary.GetTVShows', 'tvshowid', 'tvshows')):
        items = (jsonrpc(method, {'properties': LOCAL_PROPERTIES}) or {}).get(listing, [])
        for item in items:
            if imdb_of(item):
                add(kind, item[key], imdb_of(item), item, item.get('title'))
    for imdb, episode in episodes.as_movies(items):  # items: the TV shows, read last
        add('episode', episode['episodeid'], imdb, dict(episode, year=(episode.get('firstaired') or '')[:4]), episode.get('title'))
    furthest = furthest_episodes()
    for item in found.values():
        if item['kind'] == 'tvshow':
            item['last'] = furthest.get(item['id'], (0, 0))  # (season, episode); episode 0 = none watched
    return found


def site_episode(entry):
    """(season, episode) of a TV show on the site, or None (no episode known: the whole show was marked watched)."""
    return (entry['season'], entry['episode']) if entry and entry.get('episode') else None


CACHE_SECONDS = 1800  # lists and comparisons read the site once in 30 minutes


def cache_path(route):
    folder = xbmcvfs.translatePath(get_addon().getAddonInfo('profile'))
    if not os.path.isdir(folder):
        os.makedirs(folder)
    return os.path.join(folder, 'remote_%s.json' % route)


def cache_read(route):
    try:
        with open(cache_path(route), encoding='utf-8') as handle:
            data = json.load(handle)
        if time.time() - data['time'] < CACHE_SECONDS:
            return data['entries']
    except (OSError, ValueError, KeyError):
        pass
    return None


def cache_write(route, entries):
    try:
        with open(cache_path(route), 'w', encoding='utf-8') as handle:
            json.dump({'time': time.time(), 'entries': entries}, handle)
    except OSError:
        pass


def cache_drop(route):
    try:
        os.remove(cache_path(route))
    except OSError:
        pass


SYNC_PAGE_SIZE = 500  # titles per request (the server's maximum): 3000 watched titles are 7 requests
PAGE_DELAY = 0.25  # seconds between pages
BACKOFF = (5, 15, 30)  # waits after "too many requests" (HTTP 429)


def fetch_page(route, page, progress):
    """One page; waits and tries again when the server asks to slow down. None when cancelled."""
    for attempt in range(len(BACKOFF) + 1):
        try:
            return list_page(route, page, SYNC_PAGE_SIZE)
        except ApiError as exc:
            if exc.status != 429 or attempt == len(BACKOFF):
                raise
        for remaining in range(BACKOFF[attempt], 0, -1):
            if progress.iscanceled():
                return None
            progress.update(0, lang(30167) % remaining)
            time.sleep(1)
    return None


def fetch_all(route, progress, heading):
    """{imdb id: entry} of a StarMovies list (watched, rated), or None when cancelled."""
    entries, page = {}, 1
    while True:
        if progress.iscanceled():
            return None
        progress.update(min(page * 2, 95), '%s[CR]%d' % (heading, len(entries)))
        result = fetch_page(route, page, progress)
        if result is None:
            return None
        batch, more = result
        time.sleep(PAGE_DELAY)
        for entry in batch:
            imdb = valid_imdb(entry['id'])
            if imdb:
                entries[imdb] = entry
        if not more or not batch:
            return entries
        page += 1


def read_both(routes):
    """(local, {route: {imdb: entry}}) or None when cancelled / failed."""
    progress = xbmcgui.DialogProgress()
    progress.create(get_addon().getAddonInfo('name'), lang(30151))
    try:
        remote = {}
        for route in routes:
            remote[route] = cache_read(route)
            if remote[route] is None:
                remote[route] = fetch_all(route, progress, lang(30151))
                if remote[route] is None:
                    return None
                cache_write(route, remote[route])
        progress.update(97, lang(30151))
        return local_titles(), remote
    except ApiError as exc:
        progress.close()
        report_error(exc)
        return None
    finally:
        progress.close()


# --------------------------------------------------------------------------
# Differences
# --------------------------------------------------------------------------
def differences(local, watched=None, rated=None):
    """What differs between the Kodi library and StarMovies, per direction."""
    diff = {'recv_watched': [], 'send_watched': [], 'recv_ratings': [], 'send_ratings': [], 'ratings': []}
    if watched is not None:
        for imdb, item in local.items():
            entry = watched.get(imdb)
            if item['kind'] == 'tvshow':  # the furthest episode on each side
                site, kodi = site_episode(entry), item['last'] if item['last'][1] else None
                if entry and site is None:
                    if item['playcount'] == 0:  # the whole show watched on the site
                        diff['recv_watched'].append((item, entry))
                elif site and (kodi is None or site > kodi):
                    diff['recv_watched'].append((item, entry))
                elif kodi and (site is None or kodi > site):
                    diff['send_watched'].append((item, entry))
                continue
            if entry and item['playcount'] == 0:
                diff['recv_watched'].append((item, entry))
            elif not entry and item['playcount'] > 0:
                diff['send_watched'].append((item, None))
    if rated is not None:
        for imdb, item in local.items():
            entry = rated.get(imdb)
            site = entry['rating'] if entry else 0
            kodi = item['userrating'] if 1 <= item['userrating'] <= 10 else 0
            if site == kodi:
                continue
            if site and not kodi:
                diff['recv_ratings'].append((item, entry))
            elif kodi and not site:
                diff['send_ratings'].append((item, entry))
            elif site and kodi:
                diff['ratings'].append((item, entry))
    return diff


def label_of(item):
    return '%s (%d)' % (item['title'], item['year']) if item['year'] else item['title']


def stars(value):
    return '★ %d' % value if value else '-'


RATING_SECTIONS = ('recv_ratings', 'send_ratings', 'ratings')
SECTION_HEADINGS = {'recv_watched': 30155, 'send_watched': 30156, 'recv_ratings': 30157, 'send_ratings': 30158,
                    'ratings': 30159}


def line_of(section, item, entry):
    if section in RATING_SECTIONS:
        return '%s   |   Kodi %s   |   StarMovies %s' % (label_of(item), stars(item['userrating']),
                                                        stars(entry['rating'] if entry else 0))
    when = (entry['date'] if entry else '') or item['lastplayed']
    line = '%s%s' % (label_of(item), '   |   %s' % when if when else '')
    if item['kind'] == 'tvshow':
        site = site_episode(entry)
        line += '   |   Kodi %s   |   StarMovies %s' % (episode_label(*item['last']) or '-',
                                                       episode_label(*site) if site else ('✓' if entry else '-'))
    return line


def show_list(heading, section, pairs):
    """The titles that differ, as a list. Selecting one shows its details."""
    pairs = sorted(pairs, key=lambda pair: pair[0]['title'].lower())
    lines = [line_of(section, item, entry) for item, entry in pairs]
    dialog = xbmcgui.Dialog()
    while True:
        choice = dialog.select('%s (%d)' % (heading, len(lines)), lines)
        if choice < 0:
            return
        dialog.ok(label_of(pairs[choice][0]), lines[choice].replace('   |   ', '[CR]'))


def confirm(heading, diff, section, count):
    """Asks before changing anything, with a button to see the list of what will be done. True to go on."""
    dialog = xbmcgui.Dialog()
    name = get_addon().getAddonInfo('name')
    while True:
        answer = dialog.yesnocustom(name, count, lang(30152), lang(30165), lang(30164))
        if answer == 2:
            show_list(lang(SECTION_HEADINGS[section]).rsplit(' (', 1)[0], section, diff[section])
            continue
        return answer == 1


# --------------------------------------------------------------------------
# Kodi -> StarMovies
# --------------------------------------------------------------------------
def run_sync(what):
    addon = get_addon()
    name = addon.getAddonInfo('name')
    if not ensure_key():
        return
    ratings = what == 'ratings'
    heading = lang(30111 if ratings else 30110)
    data = read_both(['rated' if ratings else 'watched'])
    if not data:
        return
    local, remote = data
    section = 'send_ratings' if ratings else 'send_watched'
    diff = differences(local, **({'rated': remote['rated']} if ratings else {'watched': remote['watched']}))
    todo = diff[section] + (diff['ratings'] if ratings else [])
    if not todo:
        xbmcgui.Dialog().ok(name, lang(30112))
        return
    diff[section] = todo
    if not confirm(heading, diff, section, lang(30113) % len(todo)):
        return

    progress = xbmcgui.DialogProgress()
    progress.create(heading)
    sent = failed = 0
    try:
        for index, (item, _entry) in enumerate(todo):
            if progress.iscanceled():
                break
            progress.update(int(index * 100 / len(todo)), '%s[CR]%d / %d' % (item['title'], index + 1, len(todo)))
            try:
                if ratings:
                    rate(item['imdb'], item['userrating'])
                elif item['kind'] == 'tvshow':
                    set_watched(item['imdb'], True, item['lastplayed'] or None, *item['last'])
                else:
                    set_watched(item['imdb'], True, item['lastplayed'] or None)
                sent += 1
            except ApiError as exc:
                if exc.unauthorized:
                    progress.close()
                    report_error(exc)
                    return
                failed += 1
    finally:
        cache_drop('rated' if ratings else 'watched')
        progress.close()
    message = lang(30114) % sent + (' - ' + lang(30115) % failed if failed else '')
    xbmcgui.Dialog().notification(name, message, xbmcgui.NOTIFICATION_WARNING if failed else addon.getAddonInfo('icon'), 5000)


# --------------------------------------------------------------------------
# StarMovies -> Kodi
# --------------------------------------------------------------------------
def apply_watched(item, entry):
    stamp = (entry['date'] or time.strftime('%Y-%m-%d')) + ' 00:00:00'
    if item['kind'] != 'tvshow':
        method, key = SET_DETAILS[item['kind']]
        jsonrpc(method, {key: item['id'], 'playcount': 1, 'lastplayed': stamp})
        return
    # every episode up to the site's furthest one (all of them when the site has the whole show as watched)
    upto = site_episode(entry)
    episodes = (jsonrpc('VideoLibrary.GetEpisodes', {'tvshowid': item['id'], 'properties': ['playcount', 'season', 'episode']})
                or {}).get('episodes', [])
    for episode in episodes:
        mark = (to_int(episode.get('season')), to_int(episode.get('episode')))
        if upto and (mark > upto or mark[0] == 0 < upto[0]):  # further on, or a special (season 0)
            continue
        if to_int(episode.get('playcount')) == 0:
            mute()
            jsonrpc('VideoLibrary.SetEpisodeDetails', {'episodeid': episode['episodeid'], 'playcount': 1, 'lastplayed': stamp})


def apply_rating(item, entry):
    method, key = SET_DETAILS[item['kind']]
    jsonrpc(method, {key: item['id'], 'userrating': entry['rating']})


def run_receive(what):
    addon = get_addon()
    name = addon.getAddonInfo('name')
    if not ensure_key():
        return
    ratings = what == 'ratings'
    heading = lang(30144 if ratings else 30143)
    data = read_both(['rated' if ratings else 'watched'])
    if not data:
        return
    local, remote = data
    diff = differences(local, **({'rated': remote['rated']} if ratings else {'watched': remote['watched']}))
    section = 'recv_ratings' if ratings else 'recv_watched'
    plan = diff[section] + (diff['ratings'] if ratings else [])
    if not plan:
        xbmcgui.Dialog().ok(name, lang(30149))
        return
    diff[section] = plan
    if not confirm(heading, diff, section, lang(30148) % len(plan)):
        return
    progress = xbmcgui.DialogProgress()
    progress.create(heading)
    done = 0
    try:
        for index, (item, entry) in enumerate(plan):
            if progress.iscanceled():
                break
            progress.update(int(index * 100 / len(plan)), '%s[CR]%d / %d' % (item['title'], index + 1, len(plan)))
            mute()
            (apply_rating if ratings else apply_watched)(item, entry)
            done += 1
    finally:
        mute(15)  # the library notifications arrive a moment later
        progress.close()
    xbmcgui.Dialog().notification(name, lang(30150) % done, addon.getAddonInfo('icon'), 5000)


# --------------------------------------------------------------------------
# Compare (nothing is changed): the list of titles that would be sent or received
# --------------------------------------------------------------------------
def run_compare(direction, what):
    name = get_addon().getAddonInfo('name')
    if not ensure_key():
        return
    ratings = what == 'ratings'
    route = 'rated' if ratings else 'watched'
    data = read_both([route])
    if not data:
        return
    local, remote = data
    diff = differences(local, **({'rated': remote[route]} if ratings else {'watched': remote[route]}))
    section = ('send_' if direction == 'send' else 'recv_') + ('ratings' if ratings else 'watched')
    pairs = diff[section] + (diff['ratings'] if ratings else [])
    if not pairs:
        xbmcgui.Dialog().ok(name, lang(30162))
        return
    show_list(lang(SECTION_HEADINGS[section]).rsplit(' (', 1)[0], section, pairs)
