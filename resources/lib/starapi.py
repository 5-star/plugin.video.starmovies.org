# -*- coding: utf-8 -*-
"""Client for the StarMovies Kodi API (www.starmovies.org/api/kodi).

Authentication: an API key (sm_...) sent as "Authorization: Bearer <key>".

    GET  /api/kodi/me                    validates the key
    GET  /api/kodi/lists                 lists of the account
    GET  /api/kodi/lists/{id}?pageNum=N  50 entries per page
    GET  /api/kodi/library/movies        the personal library, in pages like a list; also /library/shows
    PUT  /api/kodi/library/titles/{tt}   the user has the title; DELETE: no longer
    POST /api/kodi/rating                {imdbId, rating}       rating 1-10, null removes
    POST /api/kodi/watched               {imdbId, watched, date?}

Field names are read tolerantly (camelCase / PascalCase / Portuguese) so small
changes on the server side do not break the addon.
"""
import json
import re
import os
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON_ID = 'plugin.video.starmovies.org'
DEFAULT_BASE = 'https://www.starmovies.org'
PAGE_SIZE = 50
MAX_PAGE_SIZE = 500
SMART_LISTS = {  # virtual lists -> route
    'watched': '/api/kodi/watched?pageNum=%d',
    'rated': '/api/kodi/rated?pageNum=%d',
    'following': '/api/kodi/following?pageNum=%d&novidades=false',
    'news': '/api/kodi/following?pageNum=%d&novidades=true',
    'movies': '/api/kodi/library/movies?pageNum=%d',
    'shows': '/api/kodi/library/shows?pageNum=%d',
}
LIBRARY = ('movies', 'shows')  # the personal library: kept by the site apart from the lists
TIMEOUT = 20
IMDB_RE = re.compile(r'^tt\d{5,}$')


class ApiError(Exception):

    def __init__(self, message, status=0, data=None):
        super(ApiError, self).__init__(message)
        self.status = status
        self.data = data if isinstance(data, dict) else {}  # what the site said with the error

    @property
    def unauthorized(self):
        return self.status in (401, 403)

    @property
    def daily_limit(self):
        return self.status == 429


# --------------------------------------------------------------------------
# Kodi helpers
# --------------------------------------------------------------------------
def get_addon():
    return xbmcaddon.Addon(ADDON_ID)


def log(msg, level=xbmc.LOGDEBUG):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def setting_bool(addon, key, default=False):
    try:
        return addon.getSettingBool(key)
    except Exception:
        value = addon.getSetting(key).strip().lower()
        return default if value == '' else value == 'true'


def to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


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


MUTE_PROPERTY = 'starmovies.mute_until'


def mute(seconds=30):
    """While the importer writes to the Kodi library, the service must not send those changes back."""
    try:
        xbmcgui.Window(10000).setProperty(MUTE_PROPERTY, str(time.time() + seconds))
    except RuntimeError:
        pass


def is_muted():
    try:
        return float(xbmcgui.Window(10000).getProperty(MUTE_PROPERTY) or 0) > time.time()
    except (ValueError, RuntimeError):
        return False


def valid_imdb(value):
    value = (value or '').strip()
    return value if IMDB_RE.match(value) else ''


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def base_url(addon=None):
    return ((addon or get_addon()).getSetting('api_base').strip() or DEFAULT_BASE).rstrip('/')


def api_key(addon=None):
    return (addon or get_addon()).getSetting('api_key').strip()


def has_key():
    return bool(api_key())


def request(method, path, body=None, key=None, auth=True):
    addon = get_addon()
    headers = {
        'Accept': 'application/json',
        'User-Agent': 'Kodi %s/%s' % (ADDON_ID, addon.getAddonInfo('version')),
        'Accept-Language': xbmc.getLanguage(xbmc.ISO_639_1) or 'en',  # texts the site translates (award names)
    }
    if auth:  # the pairing routes are called before Kodi has a key
        key = api_key(addon) if key is None else key.strip()
        if not key:
            raise ApiError('chave em falta', 401)
        headers['Authorization'] = 'Bearer ' + key
    data = None
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = Request(base_url(addon) + path, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=TIMEOUT) as response:
            raw = response.read().decode('utf-8-sig', 'replace')
    except HTTPError as exc:
        text, data = _error_text(exc)
        raise ApiError(text, exc.code, data)
    except URLError as exc:
        raise ApiError(str(exc.reason))
    except (socket.timeout, OSError) as exc:
        raise ApiError(str(exc))
    if not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        raise ApiError('resposta inválida do servidor')


def _error_text(exc):
    """{"error": "chave invalida"} -> 'chave invalida', and the whole answer."""
    try:
        data = json.loads(exc.read().decode('utf-8', 'replace'))
        if isinstance(data, dict):
            return str(pick(data, 'error', 'message', 'title') or 'HTTP %s' % exc.code), data
    except Exception:
        pass
    return 'HTTP %s' % exc.code, {}


# --------------------------------------------------------------------------
# Tolerant field access
# --------------------------------------------------------------------------
def pick(data, *keys, **kwargs):
    if not isinstance(data, dict):
        return kwargs.get('default')
    lowered = {str(k).lower(): v for k, v in data.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value not in (None, ''):
            return value
    return kwargs.get('default')


def as_list(data, *keys):
    if isinstance(data, list):
        return data
    for key in keys:
        value = pick(data, key)
        if isinstance(value, list):
            return value
    return []


def absolute(url):
    url = (url or '').strip()
    if url.startswith('//'):
        return 'https:' + url
    if url.startswith('/'):
        return base_url() + url
    return url


def count_of(value):
    return len(value) if isinstance(value, list) else to_int(value)


def normalize_list(data):
    return {
        'id': pick(data, 'id', 'listId'),
        'key': str(pick(data, 'key', default='') or ''),
        'name': pick(data, 'name', 'nome', 'title') or '?',
        'count': count_of(pick(data, 'itemCount', 'itemsCount', 'count', 'numItems', 'total', 'items')),
        'public': bool(pick(data, 'isPublic', 'public', 'publica', default=False)),
    }


def normalize_entry(data):
    kind = str(pick(data, 'kind', 'tipo', default='title')).lower()
    media = str(pick(data, 'type', default='movie')).lower()
    subtitle = str(pick(data, 'subtitle', 'subtitulo', 'director') or '')
    if kind.startswith(('person', 'pessoa')):  # professions: "actress,director,writer"
        subtitle = ', '.join(part.strip() for part in subtitle.split(',') if part.strip())
    return {
        'kind': 'person' if kind.startswith('person') or kind.startswith('pessoa') else 'title',
        'id': str(pick(data, 'id', 'imdbId', default='')),
        'title': pick(data, 'title', 'name', 'titulo', 'nome') or '?',
        'year': to_int(pick(data, 'year', 'ano')),
        'poster': absolute(pick(data, 'poster', 'posterUrl', 'image', 'photo')),
        'type': 'series' if media in ('series', 'tv', 'tvshow', 'show') else 'movie',
        'subtitle': subtitle,
        'watched': bool(pick(data, 'watched', 'visto', default=False)),
        'date': str(pick(data, 'watchedDate', 'date') or ''),
        # a TV show: the furthest episode watched (0, 0 = none known)
        'season': to_int(pick(data, 'season')),
        'episode': to_int(pick(data, 'episode')),
        'rating': to_int(pick(data, 'rating', 'nota')),
        'avg': pick(data, 'avgRating', 'average'),
        'release': str(pick(data, 'releaseDate') or ''),
        'new': bool(pick(data, 'isNew', default=False)),
        'who': who_names(pick(data, 'who')),
        'more': to_int(pick(data, 'more')),
        'runtime': to_int(pick(data, 'runtime')),  # minutes
        'roles': [str(r) for r in (pick(data, 'roles') or []) if r],
        'list_ids': pick(data, 'listIds') or [],
    }


def who_names(value):
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    names = []
    for part in value if isinstance(value, list) else [value]:
        name = pick(part, 'name', 'title') if isinstance(part, dict) else part
        if name:
            names.append(str(name))
    return names


# --------------------------------------------------------------------------
# API calls
# --------------------------------------------------------------------------
def pair_start():
    """{deviceId, code, verificationUrl, expiresIn, interval}: a code to approve at the site."""
    data = request('POST', '/api/kodi/pair/start', {}, auth=False)
    return {'device': str(pick(data, 'deviceId', default='')), 'code': str(pick(data, 'code', default='')),
            'url': str(pick(data, 'verificationUrl', default='/Account/Pair')),
            'expires': to_int(pick(data, 'expiresIn'), 600), 'interval': max(1, to_int(pick(data, 'interval'), 3))}


def pair_check(device_id):
    """('pending'|'approved'|'expired', api key or '')."""
    try:
        data = request('GET', '/api/kodi/pair/%s' % quote(device_id, safe=''), auth=False)
    except ApiError as exc:
        if exc.status == 404:
            return 'expired', ''
        raise
    return str(pick(data, 'status', default='pending')).lower(), str(pick(data, 'apiKey', default='') or '')


def me(key=None):
    return request('GET', '/api/kodi/me', key=key)


def account_name(data):
    user = pick(data, 'user', 'account') if isinstance(pick(data, 'user', 'account'), dict) else data
    return pick(user, 'name', 'username', 'userName', 'displayName', 'email', 'nome') or ''


def lists():
    data = request('GET', '/api/kodi/lists')
    return [normalize_list(item) for item in as_list(data, 'lists', 'items', 'data', 'results')]


def library_menu():
    """Main menu from GET /api/kodi/library: {'activity': [...], 'library': [...], 'lists': [...]}.

    Entries are identified by key (watched, rated, following, movies, shows), never by name. The id of movies and shows
    is their key; a site from before the library left the lists still gives the number of a list, which works the same.
    """
    data = request('GET', '/api/kodi/library')
    menu = dict((group, [normalize_list(item) for item in as_list(data, group)])
                for group in ('activity', 'library', 'lists'))
    for item in menu['library']:
        item['id'] = item['id'] or item['key']
    return menu


def list_page(list_id, page=1, size=0):
    """(entries, has_more)."""
    if list_id in SMART_LISTS:  # virtual lists: watched, rated, library
        path = SMART_LISTS[list_id] % page
    else:
        path = '/api/kodi/lists/%s?pageNum=%d' % (quote(str(list_id), safe=''), page)
    if size:  # pageSize: up to MAX_PAGE_SIZE (500) per request, 50 when omitted
        path += '&pageSize=%d' % min(size, MAX_PAGE_SIZE)
    data = request('GET', path)
    entries = [normalize_entry(item) for item in as_list(data, 'items', 'entries', 'data', 'results')]
    more = pick(data, 'hasMore', 'hasNext', 'hasNextPage')
    if more is None:
        total_pages = to_int(pick(data, 'totalPages', 'pageCount', 'pages'))
        if total_pages:
            more = page < total_pages
        else:
            total = to_int(pick(data, 'total', 'totalItems', 'count'))
            more = page * (size or PAGE_SIZE) < total if total else len(entries) >= (size or PAGE_SIZE)
    return entries, bool(more)


def following_people():
    """The people followed (always complete in the response)."""
    data = request('GET', '/api/kodi/following?pageNum=1&novidades=false')
    return [normalize_entry({'kind': 'person', 'id': pick(p, 'id'), 'name': pick(p, 'name'),
                             'photo': pick(p, 'photo'), 'subtitle': pick(p, 'job') or '',
                             'year': pick(p, 'birthYear')})
            for p in as_list(data, 'people')]


def birthdays(date=None):
    """(day, people) born on a day (yyyy-MM-dd, default today), as on the site's home page; each person with 'age' and
    'alive'."""
    data = request('GET', '/api/kodi/birthdays' + ('?date=%s' % quote(date) if date else ''))
    people = []
    for p in as_list(data, 'people'):
        entry = normalize_entry({'kind': 'person', 'id': pick(p, 'id'), 'name': pick(p, 'name'), 'photo': pick(p, 'photo'),
                                 'subtitle': pick(p, 'job') or ''})
        entry['age'], entry['alive'] = to_int(pick(p, 'age')), bool(pick(p, 'alive', default=True))
        people.append(entry)
    return str(pick(data, 'date') or date or ''), people


def memory_lane(date=None):
    """(day, entries) of the site's "Memory lane": titles released on that day N years ago, or awarded N years ago;
    each entry with 'years' and 'award' (None for a release)."""
    data = request('GET', '/api/kodi/memorylane' + ('?date=%s' % quote(date) if date else ''))
    entries = []
    for item in as_list(data, 'items'):
        entry = normalize_entry(item)
        entry['years'], entry['award'] = to_int(pick(item, 'years')), pick(item, 'award')
        entries.append(entry)
    return str(pick(data, 'date') or date or ''), entries


def person_titles(person_id):
    """(entries, {imdb id: [names of your lists]}) from GET /api/kodi/people/{nm}/titles: watched, rating and lists included."""
    data = request('GET', '/api/kodi/people/%s/titles' % quote(person_id, safe=''))
    names = dict((to_int(pick(item, 'id')), pick(item, 'name') or '?') for item in as_list(data, 'lists'))
    entries, memberships = [], {}
    for item in as_list(data, 'items'):
        entry = normalize_entry(item)
        entry['date'] = ''  # watchedDate is only a marker here; the screen shows roles instead
        entry['subtitle'] = ', '.join(entry['roles'])
        if entry['id']:
            memberships[entry['id']] = ([get_addon().getLocalizedString(30139)] if pick(item, 'inLibrary') else []) + [
                names[to_int(i)] for i in entry['list_ids'] if to_int(i) in names]
        entries.append(entry)
    return entries, memberships


def title_lists(imdb_id):
    """Every list of the user for a title: [{id, name, contains, library}] from GET /api/kodi/titles/{imdb}/lists. The
    personal library is the first one; the site knows whether the title is a movie or a TV show."""
    data = request('GET', '/api/kodi/titles/%s/lists' % quote(imdb_id, safe=''))
    has = pick(data, 'inLibrary')
    library = [] if has is None else [{'id': LIBRARY[0], 'name': get_addon().getLocalizedString(30511), 'contains': bool(has),
                                       'library': True}]
    return library + [{'id': pick(item, 'id', 'listId'), 'name': pick(item, 'name', 'nome', 'title') or '?',
             'contains': bool(pick(item, 'contains', default=False)),
             'library': str(pick(item, 'library', 'key', default='') or '') in LIBRARY}  # an older site
            for item in as_list(data, 'lists', 'items', 'data', 'results')]


def _item_path(list_id, imdb_id):
    if list_id in LIBRARY:
        return '/api/kodi/library/titles/%s' % quote(imdb_id, safe='')
    return '/api/kodi/lists/%s/items/%s' % (quote(str(list_id), safe=''), quote(imdb_id, safe=''))


def list_add(list_id, imdb_id):
    """list_id: of a list, or movies / shows for the personal library."""
    request('PUT', _item_path(list_id, imdb_id))
    drop_remote_cache()


def list_remove(list_id, imdb_id):
    """The same. A title whose file Kodi still has is hidden in the library: sending it again does not bring it back,
    list_add does."""
    request('DELETE', _item_path(list_id, imdb_id))
    drop_remote_cache()


def rating_of(imdb_id, title):
    """Your rating (1-10) of a title on the site, 0 if none or unknown (searches your rated list by title)."""
    if not imdb_id or not title:
        return 0
    try:
        for page in (1, 2, 3):
            data = request('GET', '/api/kodi/rated?pageNum=%d&q=%s' % (page, quote(title, safe='')))
            for item in as_list(data, 'items'):
                if str(pick(item, 'id', 'imdbId', default='')) == imdb_id:
                    return to_int(pick(item, 'rating'))
            if not pick(data, 'hasMore'):
                break
    except ApiError:
        pass
    return 0


def drop_remote_cache():
    """The lists kept for the synchronisation and the screens are out of date once something is rated, marked or listed."""
    folder = xbmcvfs.translatePath(get_addon().getAddonInfo('profile'))
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if name.startswith('remote_') and name.endswith('.json'):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass


def rate(imdb_id, rating):
    """rating 1-10; 0 / None removes the rating."""
    value = to_int(rating)
    result = request('POST', '/api/kodi/rating', {'imdbId': imdb_id, 'rating': value if 1 <= value <= 10 else None})
    drop_remote_cache()
    return result


def set_watched(imdb_id, watched=True, date=None, season=None, episode=None):
    """A TV show with season / episode: an episode of it was watched; the site keeps the furthest one (by season and
    episode, not by when it was watched)."""
    body = {'imdbId': imdb_id, 'watched': bool(watched)}
    if watched and date:
        body['date'] = date
    if watched and episode:
        body['season'], body['episode'] = to_int(season), to_int(episode)
    result = request('POST', '/api/kodi/watched', body)
    drop_remote_cache()
    return result


# --------------------------------------------------------------------------
# Kodi library: imdb ids
# --------------------------------------------------------------------------
def episode_label(season, episode):
    return 'S%02dE%02d' % (to_int(season), to_int(episode)) if to_int(episode) else ''


def furthest_episodes(tvshowid=None):
    """{tvshowid: (season, episode)} of the furthest watched episode of each TV show in the library (one show with
    tvshowid)."""
    params = {'properties': ['tvshowid', 'season', 'episode', 'playcount'],
              'filter': {'field': 'playcount', 'operator': 'greaterthan', 'value': '0'}}
    if tvshowid is not None:
        params['tvshowid'] = tvshowid
    found = {}
    for item in (jsonrpc('VideoLibrary.GetEpisodes', params) or {}).get('episodes', []):
        show, mark = to_int(item.get('tvshowid'), -1), (to_int(item.get('season')), to_int(item.get('episode')))
        if show >= 0 and mark[1] > 0 and mark > found.get(show, (0, 0)):
            found[show] = mark
    return found


def imdb_of(item):
    """imdb id of a JSON-RPC library item (uniqueid.imdb or imdbnumber)."""
    return valid_imdb((item.get('uniqueid') or {}).get('imdb')) or valid_imdb(item.get('imdbnumber'))

