# -*- coding: utf-8 -*-
"""Small client for the www.starmovies.org and TMDB web services."""
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import xbmc
import xbmcaddon

ADDON_ID = 'plugin.video.starmovies.org'
BASE_URL = 'https://www.starmovies.org/WebService.asmx/'
TMDB_URL = 'https://api.themoviedb.org/3/'
TMDB_KEY = 'fb77526161109488c45abd0f75960a0f'
USER_AGENT = 'Mozilla/5.0 (Kodi; plugin.video.starmovies.org)'
TIMEOUT = 20


class ApiError(Exception):
    pass


def get_addon():
    return xbmcaddon.Addon(ADDON_ID)


def log(msg, level=xbmc.LOGDEBUG):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def credentials():
    addon = get_addon()
    return addon.getSetting('usr').strip(), addon.getSetting('pwd')


def has_credentials():
    usr, pwd = credentials()
    return bool(usr and pwd)


def _get(url, params):
    full = url + '?' + urlencode([(k, str(v)) for k, v in params], quote_via=quote)
    try:
        with urlopen(Request(full, headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'}),
                     timeout=TIMEOUT) as response:
            return response.read().decode('utf-8', 'replace')
    except HTTPError as exc:
        raise ApiError('HTTP %s' % exc.code)
    except URLError as exc:
        raise ApiError(str(exc.reason))


def call(method, *params):
    """Calls a StarMovies web method; the account is added automatically."""
    usr, pwd = credentials()
    return _get(BASE_URL + method, list(params) + [('usr', usr), ('pwd', pwd)])


def call_json(method, *params):
    text = call(method, *params)
    try:
        return json.loads(text)
    except ValueError:
        log('%s returned: %s' % (method, text[:200]), xbmc.LOGWARNING)
        raise ApiError(text[:120] or 'empty response')


def post(method, *params):
    """POST form (used for large payloads); the account is added automatically."""
    usr, pwd = credentials()
    data = urlencode([(k, str(v)) for k, v in list(params) + [('usr', usr), ('pwd', pwd)]]).encode('utf-8')
    request = Request(BASE_URL + method, data=data, headers={'User-Agent': USER_AGENT})
    try:
        with urlopen(request, timeout=120) as response:
            return response.read().decode('utf-8', 'replace')
    except HTTPError as exc:
        raise ApiError('HTTP %s' % exc.code)
    except URLError as exc:
        raise ApiError(str(exc.reason))


def strip_xml(text):
    """ASMX web methods wrap plain answers in <string>...</string>."""
    return re.sub(r'<[^>]+>', '', text or '').strip()


def tmdb(path, **params):
    params['api_key'] = TMDB_KEY
    return json.loads(_get(TMDB_URL + path, sorted(params.items())))


def jsonrpc(method, params=None, raw=False):
    request = {'jsonrpc': '2.0', 'id': 1, 'method': method}
    if params is not None:
        request['params'] = params
    response = xbmc.executeJSONRPC(json.dumps(request))
    if raw:
        return response
    try:
        response = json.loads(response)
    except ValueError:
        return None
    if 'error' in response:
        log('JSON-RPC %s failed: %s' % (method, response['error']), xbmc.LOGWARNING)
        return None
    return response.get('result')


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
