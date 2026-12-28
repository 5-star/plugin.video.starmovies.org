# -*- coding: utf-8 -*-
"""Extra information shown beside a title: your rating and the lists it belongs to.

Read from the site once and kept for a few minutes (the same cache as the synchronisation)."""
from .starapi import LIBRARY, ApiError, get_addon, library_menu, list_page
from .sync import cache_read, cache_write  # noqa: F401 (also used by the screens)

PAGE = 500  # titles per request


def read_all(route, size=PAGE):
    """Every entry of a list route, page after page."""
    entries, page = [], 1
    while True:
        batch, more = list_page(route, page, size)
        entries += batch
        if not more or not batch:
            return entries
        page += 1


def cached(route, loader):
    data = cache_read(route)
    if data is None:
        data = loader()
        cache_write(route, data)
    return data


def ratings():
    """{imdb id: entry} of the titles you rated (same cache as the synchronisation)."""
    def load():
        return dict((e['id'], e) for e in read_all('rated') if e['id'])
    return cached('rated', load)


def memberships():
    """{imdb id: [names of your lists that contain it]}."""
    def load():
        groups = library_menu()
        found = {}
        for entry in groups.get('library', []) + groups.get('lists', []):
            if entry['id'] is None:
                continue
            for title in read_all(entry['id']):
                if title['id']:
                    found.setdefault(title['id'], []).append(get_addon().getLocalizedString(30139) if entry['key'] in LIBRARY else entry['name'])
        return found
    return cached('membership', load)


def load():
    """{'ratings': {imdb: rating}, 'lists': {imdb: [names]}}; empty when the site cannot be read."""
    try:
        return {'ratings': dict((k, v['rating']) for k, v in ratings().items() if v.get('rating')),
                'lists': memberships()}
    except ApiError:
        return {'ratings': {}, 'lists': {}}
