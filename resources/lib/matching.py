# -*- coding: utf-8 -*-
"""Titles of the Kodi library without a usable imdb id: the user chooses the right one among similar titles.

The page of a title opens before it is chosen, to confirm that it is the right one. The choice is kept here by path and
the id is also written to the Kodi library, so that the rest of the addon (watched, ratings, lists) knows the title too.
"""
import os
import re
import urllib.parse

import xbmc
import xbmcgui

from . import actions, libindex, subtitles
from .starapi import ApiError, get_addon, jsonrpc, log, request, to_int, valid_imdb

CHOICES_FILE = 'library_matches.json'
SAVE = {'movie': ('VideoLibrary.SetMovieDetails', 'movieid'), 'tvshow': ('VideoLibrary.SetTVShowDetails', 'tvshowid')}


# --------------------------------------------------------------------------
# Choices: 'kind|path' -> {'id': chosen imdb id, '' = leave it out; 'was': the id Kodi had then}
# --------------------------------------------------------------------------
def _path():
    return os.path.join(subtitles.profile_folder(), CHOICES_FILE)


def load():
    return subtitles.read_json(_path())


def _choice(choices, kind, path, imdb):
    """The choice, unless Kodi has got another id since (the title was scraped again): then Kodi knows better."""
    choice = choices.get('%s|%s' % (kind, path))
    return choice if choice and (imdb or '') in ('', choice['was'], choice['id']) else None


def chosen(choices, kind, path, imdb):
    choice = _choice(choices, kind, path, imdb)
    return choice['id'] if choice and choice['id'] else imdb


def pending(lines, choices):
    """The unmatched titles the user has not decided to leave out."""
    return [line for line in lines if not _left_out(line, choices)]


def _left_out(line, choices):
    choice = _choice(choices, line['kind'], line['path'], line['imdb'])
    return bool(choice) and not choice['id']


def has_id(line, choices):
    choice = _choice(choices, line['kind'], line['path'], line['imdb'])
    return bool(choice) and bool(choice['id'])


def save(line, imdb):
    choices = load()
    choices['%s|%s' % (line['kind'], line['path'])] = {'id': imdb, 'was': line['imdb']}
    subtitles.write_json(_path(), choices)
    if imdb and imdb != line['imdb']:
        method, key = SAVE[line['kind']]
        if jsonrpc(method, {key: line['dbid'], 'uniqueid': {'imdb': imdb}}) is None:
            log('The id of "%s" is kept in the addon only' % line['title'], xbmc.LOGWARNING)
        else:
            libindex.mark_dirty()  # the title counts do not change, the ids do


# --------------------------------------------------------------------------
# Dialogs
# --------------------------------------------------------------------------
def _label(title, year):
    return '%s (%d)' % (title, year) if year else title


def dialog(lines):
    """The list of titles without id. Returns True when something was chosen."""
    lang = get_addon().getLocalizedString
    left, changed, show_all, position = list(lines), False, False, 0
    while True:
        choices = load()
        rows = left if show_all else pending(left, choices)
        hidden = len(left) - len(rows)
        if not rows and not hidden:
            if not changed:
                actions.notify(lang(30494))
            return changed
        items = []
        for line in rows:
            item = xbmcgui.ListItem(_label(line['title'], line['year']), line['path'])
            item.setArt({'icon': 'DefaultMovies.png' if line['kind'] == 'movie' else 'DefaultTVShows.png'})
            items.append(item)
        if hidden:
            items.append(xbmcgui.ListItem(lang(30499) % hidden))
        position = xbmcgui.Dialog().select(lang(30495), items, preselect=min(position, len(items) - 1), useDetails=True)
        if position < 0:
            return changed
        if position == len(rows):
            show_all = True
            continue
        line = rows[position]
        imdb = _choose(line)
        if imdb is None:
            continue
        save(line, imdb)
        if imdb:
            left.remove(line)
            changed = True


def _idle():
    xbmc.executebuiltin('Dialog.Close(busydialognocancel)')


def _similar(line, title, original, year):
    """The titles of the site that look like it; None when the site does not answer."""
    query = {'title': title, 'type': 'movie' if line['kind'] == 'movie' else 'series'}
    if original and original != title:
        query['originalTitle'] = original
    if year:
        query['year'] = year
    xbmc.executebuiltin('ActivateWindow(busydialognocancel)')  # it can take a few seconds
    try:
        found = request('GET', '/api/kodi/similar?' + urllib.parse.urlencode(query)).get('items') or []
    except ApiError as exc:
        _idle()
        actions.report_error(exc)
        return None
    _idle()
    return found


def _confirm(line, imdb, name, art=None):
    """Opens the StarMovies page of the title and, when it closes, asks whether it is the one of the file."""
    from .info import windows  # only needed here
    windows.Navigator().run('title', imdb, art)
    return xbmcgui.Dialog().yesno(_label(line['title'], line['year']), '%s[CR][B]%s[/B][CR]%s' % (
        get_addon().getLocalizedString(30503), name, line['path']))


def _choose(line):
    """An imdb id, '' to leave the title out, None when nothing was decided."""
    lang = get_addon().getLocalizedString
    title, original, year = line['title'], line['original'], line['year']
    found = None  # None: to be searched
    position = 0
    while True:
        if found is None:
            found, position = _similar(line, title, original, year), 0
            if found is None:
                return None
        items = []
        for entry in found:
            details = [entry['id']]
            if entry.get('originalTitle') and entry['originalTitle'] != entry['title']:
                details.insert(0, entry['originalTitle'])
            if entry.get('avgRating'):
                details.append('%s (%d)' % (entry['avgRating'], to_int(entry.get('numVotes'))))
            item = xbmcgui.ListItem(_label(entry['title'], to_int(entry.get('year'))), ' · '.join(details))
            item.setArt({'icon': entry.get('poster') or 'DefaultVideo.png', 'thumb': entry.get('poster') or 'DefaultVideo.png'})
            items.append(item)
        items += [xbmcgui.ListItem(lang(i)) for i in (30496, 30497, 30498)]
        answer = xbmcgui.Dialog().select(_label(line['title'], line['year']), items, preselect=position, useDetails=True)
        if answer < 0:
            return None
        position = answer
        if answer < len(found):
            entry = found[answer]
            name = '%s  %s' % (_label(entry['title'], to_int(entry.get('year'))), entry['id'])
            if _confirm(line, entry['id'], name, {'poster': entry.get('poster') or ''}):
                return entry['id']
            continue
        if answer == len(found) + 2:
            return ''
        if answer == len(found) + 1:
            imdb = valid_imdb(xbmcgui.Dialog().input(lang(30497)).strip())
            if imdb:
                if _confirm(line, imdb, imdb):
                    return imdb
                continue
            actions.notify(lang(30500), error=True)
            continue
        text = xbmcgui.Dialog().input(lang(30496), _label(title, year)).strip()  # the year may be what is wrong
        found_year = re.search(r'\s*\((\d{4})\)$', text)
        if found_year:
            text = text[:found_year.start()]
        if text:
            title, original, year = text, '', int(found_year.group(1)) if found_year else 0
            found = None
