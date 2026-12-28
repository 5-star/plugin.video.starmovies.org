# -*- coding: utf-8 -*-
"""The library of the site for another add-on (myKodi: differences between Kodi and StarMovies), which never sees the key."""
import os
import time
from urllib.parse import quote

from . import absent
from .starapi import ApiError, get_addon, library_menu, list_add, list_remove, request
from .subtitles import profile_folder, write_json

FILE = 'site_library.json'


def export():
    """{'at', 'movies': [{id, title, year, runtime (minutes), by (director), poster}], 'shows': [...]}"""
    data = {'at': int(time.time()), 'movies': [], 'shows': []}
    for key, _list_id, titles in absent._lists():
        data[key] = [{'id': t['id'], 'title': t['title'], 'year': t['year'], 'runtime': t['runtime'], 'by': t['subtitle'],
                      'poster': t['poster']} for t in titles]
    write_json(os.path.join(profile_folder(), FILE), data)


def change(kind, imdb, keep):
    list_id = next((item['id'] for item in library_menu().get('library') or [] if item['key'] == kind), None)
    if not imdb or not list_id:
        raise ApiError(get_addon().getLocalizedString(30402), 404)
    try:
        if keep and list_id != kind:  # an older site takes any id: one it does not know would be a line that nobody sees
            request('GET', '/api/kodi/titles/%s' % quote(imdb, safe=''))
        (list_add if keep else list_remove)(list_id, imdb)
    except ApiError as exc:
        raise ApiError(get_addon().getLocalizedString(30402), 404) if exc.status == 404 else exc
