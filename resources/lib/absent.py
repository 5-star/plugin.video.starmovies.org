# -*- coding: utf-8 -*-
"""The library of the site, and how many of its titles this Kodi does not have: said after everything is sent. They are
solved in myKodi (differences between Kodi and StarMovies)."""
from .starapi import library_menu, list_page

KINDS = ('movies', 'shows')  # keys of the parts of the library


class InKodi(object):
    """The titles of the Kodi library, whether or not their files are sent."""

    def __init__(self):
        self.ids, self.names = set(), set()

    def add(self, item, imdb):
        if imdb:
            self.ids.add(imdb)
        else:  # without id only the name can tell
            for title in (item.get('title'), item.get('originaltitle')):
                self.names.add((title or '').casefold())

    def has(self, entry):
        return entry['id'] in self.ids or entry['title'].casefold() in self.names


def lists():
    """[(key, list id, its titles)] of the library of the site."""
    found = []
    for item in library_menu().get('library') or []:
        if item['key'] not in KINDS or not item['id']:
            continue
        titles, page, more = [], 1, True
        while more:
            entries, more = list_page(item['id'], page, 500)
            titles += [e for e in entries if e['kind'] == 'title' and e['id']]
            more, page = more and bool(entries), page + 1
        found.append((item['key'], item['id'], titles))
    return found


def count(in_kodi):
    """(movies, TV shows) that the site has and Kodi does not."""
    found = dict((key, sum(not in_kodi.has(t) for t in titles)) for key, _list_id, titles in lists())
    return tuple(found.get(key, 0) for key in KINDS)
