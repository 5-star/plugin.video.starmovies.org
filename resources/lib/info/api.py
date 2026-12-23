# -*- coding: utf-8 -*-
"""The routes of the title and person pages, over the addon's own API client (starapi: key, errors, base url).

    GET /api/kodi/titles/{tt}          a title: poster, backdrop, plot, ratings, directors, writers, cast,
                                       backdrops, posters and YouTube videos (TMDb)
    GET /api/kodi/people/{nm}          a person: photo, photos, biography, dates, professions, career
    GET /api/kodi/people/{nm}/titles   the titles of a person, with the user's watched / rating / lists
"""
import re
from urllib.parse import quote

from ..starapi import ADDON_ID, ApiError, absolute, api_key, log, request, valid_imdb  # noqa: F401

PEOPLE_RE = re.compile(r'^nm\d{1,10}$')


def valid_person(value):
    value = (value or '').strip()
    return value if PEOPLE_RE.match(value) else ''


def title(imdb_id):
    return request('GET', '/api/kodi/titles/%s' % quote(imdb_id, safe=''))


def person(people_id):
    return request('GET', '/api/kodi/people/%s' % quote(people_id, safe=''))


def person_titles(people_id):
    """Every main title (actor / director) of a person, newest first, in pages of 500."""
    items, page = [], 1
    while page <= 6:
        data = request('GET', '/api/kodi/people/%s/titles?pageNum=%d&pageSize=500' % (quote(people_id, safe=''), page))
        items.extend(data.get('items') or [])
        if not data.get('hasMore'):
            break
        page += 1
    return items


def bigger(url, size):
    """A TMDb image in another size: .../t/p/w185/x.jpg -> .../t/p/<size>/x.jpg (other urls unchanged)."""
    return re.sub(r'(image\.tmdb\.org/t/p/)[^/]+/', r'\g<1>%s/' % size, absolute(url)) if url else ''
