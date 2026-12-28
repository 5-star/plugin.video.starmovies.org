# -*- coding: utf-8 -*-
"""The titles of the library of the site that are not in this Kodi, shown after everything is sent. All are marked: the ones the user unmarks leave the library of the site.

Closing a run takes out of that library the files that Kodi no longer has, and their titles. Here the user decides: what
stays marked is put back, as a title the user has without a file. The folder of each title is shown when there is one: a title may only seem to be missing because
Kodi took its file for another title.
"""
import re
import unicodedata

import xbmc
import xbmcgui
import xbmcvfs

from . import actions, matching
from .subtitles import first_file, split_path
from .starapi import ApiError, get_addon, library_menu, list_add, list_page, list_remove, log, to_int

KINDS = (('movies', 342, 'DefaultMovies.png'), ('shows', 20343, 'DefaultTVShows.png'))  # key of the part of the library, Kodi string, icon


ROOT_FOLDERS = 5  # a folder with this many titles inside is one of the folders of the collection


def _words(name):
    """'Conformist, The (1970)' -> ({'conformist'}, 1970)"""
    year = re.search(r'\((\d{4})\)\s*$', name)
    text = unicodedata.normalize('NFKD', name[:year.start()] if year else name).casefold()
    text = ''.join(c for c in text if not unicodedata.combining(c))
    words = re.findall(r'\w+', re.sub(r"['\u2019]", '', text))
    return frozenset(w for w in words if w not in ('the', 'a', 'an')) or frozenset(words), to_int(year.group(1)) if year else 0


def _folder(path):
    """(folder that has the title folder, its name); a TV show is already a folder."""
    path = first_file(path or '')
    if not path.endswith(('/', '\\')):
        path = split_path(path)[0]
    return split_path(path[:-1])


class InKodi(object):
    """The titles of the Kodi library, whether or not their files are sent."""

    def __init__(self):
        self.ids, self.names = set(), set()
        self.roots = {}  # folder: how many titles it has
        self.known = []  # (words, year, folder name, title in Kodi)

    def add(self, item, imdb):
        root, folder = _folder(item.get('file'))
        if folder and root and not (item.get('file') or '').startswith(('plugin://', 'http')):
            self.roots[root] = self.roots.get(root, 0) + 1
            label = '%s%s%s' % (item.get('title') or '', ' (%d)' % item['year'] if item.get('year') else '', ' [%s]' % imdb if imdb else '')
            for name in set((folder, item.get('title') or '', item.get('originaltitle') or '')):
                words, year = _words(name)
                if words:
                    self.known.append((words, year or to_int(item.get('year')), folder, label))
        if imdb:
            self.ids.add(imdb)
        else:  # without id only the name can tell
            for title in (item.get('title'), item.get('originaltitle')):
                self.names.add((title or '').casefold())

    def has(self, entry):
        return entry['id'] in self.ids or entry['title'].casefold() in self.names


def _on_disk(in_kodi):
    """The folders of the collection that Kodi does not have, as InKodi.known."""
    known, found = set(entry[2] for entry in in_kodi.known), []
    for root, count in in_kodi.roots.items():
        if count < ROOT_FOLDERS:
            continue
        try:
            folders = xbmcvfs.listdir(root)[0]
        except Exception:  # disk or server off
            continue
        found += [_words(name) + (name, '') for name in folders if name not in known]
    return found


def _locate(title, known, sent):
    """(folder, what Kodi took its file for): the one with the same name and year, else a similar name of the same
    year (with a question mark), else where it was the last time."""
    words, year = _words(title['title'])[0], title['year']
    similar = None
    for other, other_year, folder, label in known:
        if words == other and (not year or not other_year or abs(year - other_year) <= 1):
            return folder, label
        if similar is None and year and year == other_year and (words < other or other < words) and max(map(len, words & other)) > 3:
            similar = folder + ' ?', label
    if title['id'] in sent:
        return _folder(sent[title['id']])[1], ''
    return similar or ('', '')


def _lists():
    """[(key, list id, its titles)] of the library of the site."""
    found = []
    for item in library_menu().get('library') or []:
        if item['key'] not in [kind[0] for kind in KINDS] or not item['id']:
            continue
        titles, page, more = [], 1, True
        while more:
            entries, more = list_page(item['id'], page, 500)
            titles += [e for e in entries if e['kind'] == 'title' and e['id']]
            more, page = more and bool(entries), page + 1
        found.append((item['key'], item['id'], titles))
    return found


def find(in_kodi, sent):
    """[(key, list id, titles)]: what the site has and Kodi does not. sent: {imdb id: path} of the last time."""
    found = [(key, list_id, [t for t in titles if not in_kodi.has(t)]) for key, list_id, titles in _lists()]
    found = [item for item in found if item[2]]
    known = in_kodi.known + _on_disk(in_kodi) if found else []
    for _key, _list_id, titles in found:
        for title in titles:
            title['folder'], title['as'] = _locate(title, known, sent)
    return found


def _details(title):
    lang = get_addon().getLocalizedString
    return ' · '.join([lang(30508) % title['as'] if title['as'] else lang(30510),
                       lang(30507) % title['folder'] if title['folder'] else lang(30509)])


def _choose(label, icon, titles):
    """The titles that stay; None when the dialog is cancelled."""
    items = []
    for title in titles:
        name = '%s (%d)' % (title['title'], title['year']) if title['year'] else title['title']
        item = xbmcgui.ListItem('StarMovies: %s [%s]' % (name, title['id']),
                                _details(title))
        item.setArt({'icon': title['poster'] or icon, 'thumb': title['poster'] or icon})
        items.append(item)
    chosen = xbmcgui.Dialog().multiselect(get_addon().getLocalizedString(30504) % (xbmc.getLocalizedString(label), len(items)),
                                          items, preselect=list(range(len(items))), useDetails=True)
    return None if chosen is None else [titles[i] for i in chosen]


def review(found):
    """Movies first, then TV shows, each in its own dialog. Cancelling one removes nothing."""
    chosen_now = set(choice['id'] for choice in matching.load().values())  # identified after the comparison
    work = []
    for key, label, icon in KINDS:
        for list_key, list_id, titles in found:
            titles = sorted((t for t in titles if t['id'] not in chosen_now), key=lambda t: t['title'].casefold())
            if list_key != key or not titles:
                continue
            kept = _choose(label, icon, titles)
            kept = set(t['id'] for t in (titles if kept is None else kept))
            work += [(list_id, t, t['id'] in kept) for t in titles]
    if not work:
        return
    name, lang = get_addon().getAddonInfo('name'), get_addon().getLocalizedString
    bar = xbmcgui.DialogProgressBG()
    bar.create(name, '')
    removed = failed = 0
    try:
        there = set((list_id, t['id']) for _key, list_id, titles in _lists() for t in titles)
        for index, (list_id, title, keep) in enumerate(work):
            bar.update(index * 100 // len(work), name, title['title'])
            if keep and (list_id, title['id']) in there:
                continue
            try:
                (list_add if keep else list_remove)(list_id, title['id'])
                removed += not keep
            except ApiError as exc:
                failed += 1
                log('%s not %s: %s' % (title['id'], 'kept' if keep else 'removed', exc), xbmc.LOGWARNING)
                if exc.daily_limit:  # the others would be refused too
                    raise
    except ApiError as exc:
        actions.report_error(exc)
        return
    finally:
        bar.close()
    if failed:
        actions.notify(lang(30506) % failed, error=True)
    elif removed:
        actions.notify(lang(30505) % removed)
