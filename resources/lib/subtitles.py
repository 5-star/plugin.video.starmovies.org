# -*- coding: utf-8 -*-
"""Subtitles of the library videos, and the state the user gives each one: synced, unsynced or unknown.

Only the user says whether a subtitle is in sync (context menu "StarMovies: Subtitles"); nothing is guessed. The states
are kept here, in the addon's profile, and sent to the site when marked; what could not be sent goes before the library.
"""
import json
import os
import re

import xbmc
import xbmcgui
import xbmcvfs

from . import actions
from .starapi import ApiError, get_addon, has_key, jsonrpc, log, request, to_int

SUB_EXT = ('.srt', '.ass', '.ssa', '.sub', '.idx', '.vtt', '.smi', '.sup')
SUB_FOLDERS = ('subs', 'subtitles')
# extension -> format, with the names of ffprobe
FORMATS = {'srt': 'subrip', 'ass': 'ass', 'ssa': 'ass', 'vtt': 'webvtt', 'sub': 'microdvd', 'idx': 'dvd_subtitle', 'smi': 'sami',
           'sup': 'hdmv_pgs_subtitle'}
STATES = ('synced', 'unsynced', 'unknown')
STATE_LABELS = {'synced': 30484, 'unsynced': 30485, 'unknown': 30486}
STATE_COLORS = {'synced': 'limegreen', 'unsynced': 'tomato', 'unknown': 'grey'}
# file name tags that are also language codes
NOT_LANGUAGES = {'hi', 'sdh', 'cc', 'forced', 'sub', 'subs', 'default'}
STATES_FILE = 'subtitle_states.json'


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
def clean_path(path):
    """The path without user:password (smb://user:pass@server/), also when encoded inside zip:// or rar://."""
    path = re.sub(r'(://)[^/\\]*@', r'\1', path or '')
    return re.sub(r'(%3a%2f%2f)(?:(?!%2f).)*%40', r'\1', path, flags=re.I)


def first_file(path):
    """The first file of a stack:// (a movie split in several files)."""
    return path[8:].split(' , ')[0].replace(',,', ',') if path.startswith('stack://') else path


def split_path(path):
    index = max(path.rfind('/'), path.rfind('\\'))
    return path[:index + 1], path[index + 1:]


# --------------------------------------------------------------------------
# Languages
# --------------------------------------------------------------------------
def iso(code):
    """'pt', 'por', 'Portuguese' -> 'por'; Brazilian Portuguese -> 'pob'; '' when unknown."""
    code = (code or '').strip().lower()
    if not code or code == 'und':
        return ''
    if code in ('pob', 'pb') or re.match(r'^pt[-_. ]br$', code):
        return 'pob'
    found = xbmc.convertLanguage(code, xbmc.ISO_639_2) or ''
    if not found and re.match(r'^[a-z]{2,3}[-_]', code):  # en-US
        found = xbmc.convertLanguage(re.split('[-_]', code)[0], xbmc.ISO_639_2) or ''
    return found.lower()


def track_language(track):
    """Language of a track inside a video; when it is not told, the one its name says ("English 5.1")."""
    found = iso(track.get('language'))
    for word in re.findall(r'[^\W\d_]{4,}', track.get('name') or '') if not found else []:
        found = found or iso(word)
    return found


def language_of(tags):
    """Language in the end of a file name: '.pt-BR.forced' -> 'pob'."""
    if re.search(r'(^|[-_. ])(pt[-_. ]?br|pob)($|[-_. ])', tags):
        return 'pob'
    for tag in reversed([t for t in re.split(r'[-_. \[\]()]+', tags) if t]):
        if tag not in NOT_LANGUAGES and not tag.isdigit():
            found = iso(tag)
            if found:
                return found
    return ''


def language_name(code):
    if code == 'pob':
        return 'Português (Brasil)'
    return xbmc.convertLanguage(code, xbmc.ENGLISH_NAME) or code if code else get_addon().getLocalizedString(30487)


# --------------------------------------------------------------------------
# Subtitles of a video
# --------------------------------------------------------------------------
class Folders(object):
    """Folder listings, each read once: the episodes of a season share theirs. Used by several threads."""

    def __init__(self):
        self._last = {}

    def files(self, folder):
        """(folders, files), or None when the folder cannot be read (disk or server off)."""
        if folder not in self._last:
            try:
                dirs, files = xbmcvfs.listdir(folder)
            except Exception:
                dirs, files = [], []
            self._last[folder] = (dirs, files) if dirs or files else None
        return self._last[folder]


def external_subtitles(video, folders, files):
    """Subtitle files next to the video or in its Subs folder; None when the folder cannot be read."""
    folder, name = split_path(first_file(video))
    listing = folders.files(folder)
    if listing is None or name.lower() not in [f.lower() for f in listing[1]]:
        return None
    base = name.rsplit('.', 1)[0].lower()
    separator = '\\' if '\\' in folder and '://' not in folder else '/'
    candidates = [(folder, f) for f in listing[1]]
    for sub in listing[0]:
        if sub.lower() in SUB_FOLDERS:
            inside = folders.files(folder + sub + separator)
            candidates += [(folder + sub + separator, f) for f in (inside or ([], []))[1]]
    found = []
    for where, filename in candidates:
        lower = filename.lower()
        if not lower.startswith(base) or not lower.endswith(SUB_EXT):
            continue
        rest = lower[len(base):].rsplit('.', 1)[0]
        if rest and rest[0] not in '._-[(':  # "Movie 2.srt" is not a subtitle of "Movie"
            continue
        if lower.endswith('.sub') and any(f.lower() == lower[:-4] + '.idx' for _w, f in candidates):
            continue  # VobSub: .idx and .sub are one subtitle
        language = language_of(rest)
        size, written = files.subtitle(where + filename)
        if written and not (written == 'por' and language == 'pob'):  # the text knows better than the name
            language = written
        found.append({'language': language, 'external': True, 'forced': 'forced' in rest, 'path': where + filename, 'size': size,
                      'codec': FORMATS.get(lower.rsplit('.', 1)[1]), 'name': None, 'default': False})
    return found


def embedded_subtitles(header, streams, external):
    """The subtitles inside the video, by its header; without it, by what Kodi says. Kodi may list the files next to it as well, after the ones inside."""
    if header:
        return [{'language': track_language(t), 'external': False, 'forced': t['forced'], 'path': None, 'size': None,
                 'codec': t['codec'], 'name': t['name'], 'default': t['default']} for t in header['subtitles']]
    languages = [iso(s.get('language')) for s in streams or []]
    outside = sorted(s['language'] for s in external or [])
    if outside and sorted(languages[-len(outside):]) == outside:
        languages = languages[:-len(outside)]
    return [{'language': code, 'external': False, 'forced': False, 'path': None, 'size': None, 'codec': None, 'name': None,
             'default': False} for code in languages]


def read(video, streamdetails, folders, states, files):
    """The subtitles of a video with the state the user gave them; None when its folder cannot be read."""
    external = external_subtitles(video, folders, files)
    if external is None:
        return None
    header = (files.video(video) or {}).get('header')
    found = embedded_subtitles(header, (streamdetails or {}).get('subtitle'), external) + external
    marked = states.get(clean_path(video)) or {}
    for index, sub in enumerate(found):
        sub['path'] = clean_path(sub['path']) if sub['path'] else None
        mark = marked.get(_key(sub, index)) or {}
        # another file with the same name (a new download) is another subtitle
        # None: not marked in this Kodi, the site keeps what it has (another Kodi may have marked it)
        sub['syncState'] = mark.get('state') if mark.get('size') == sub['size'] else None
    return found


# --------------------------------------------------------------------------
# States
# --------------------------------------------------------------------------
def _key(sub, index):
    return sub['path'] or '#%d:%s' % (index, sub['language'])


def profile_folder():
    folder = xbmcvfs.translatePath(get_addon().getAddonInfo('profile'))
    if not xbmcvfs.exists(folder):
        xbmcvfs.mkdirs(folder)
    return folder


def read_json(path):
    try:
        with open(path, encoding='utf-8') as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def write_json(path, value):
    """Written aside and swapped in: a Kodi that is closed half way does not leave a broken file."""
    with open(path + '.tmp', 'w', encoding='utf-8') as handle:
        json.dump(value, handle)
    os.replace(path + '.tmp', path)


def _states_path():
    return os.path.join(profile_folder(), STATES_FILE)


def load_states():
    return read_json(_states_path())


def save_state(video, sub, index, state, pending=None):
    """pending: the request the site has not taken yet."""
    states = load_states()
    mark = {'state': state, 'size': sub['size']}
    if pending:
        mark['pending'] = pending
    states.setdefault(clean_path(video), {})[_key(sub, index)] = mark
    write_json(_states_path(), states)


def _send_state(body):
    """True when the site has it."""
    from .collection import library_id
    try:
        return bool(request('POST', '/api/kodi/library/subtitle', dict(body, deviceId=library_id())).get('updated'))
    except ApiError as exc:
        log('Subtitle state kept in Kodi, not sent: %s' % exc, xbmc.LOGWARNING)
        return False


def send_pending():
    """The states the site did not get when they were marked."""
    states, changed = load_states(), False
    for mark in [m for marks in states.values() for m in marks.values() if m.get('pending')]:
        if _send_state(mark['pending']):
            del mark['pending']
            changed = True
    if changed:
        write_json(_states_path(), states)


# --------------------------------------------------------------------------
# Context menu
# --------------------------------------------------------------------------
def dialog(media_type, dbid):
    """Choose a subtitle of a library movie / episode and say whether it is in sync."""
    from .episodes import is_movie
    from .videofiles import Files
    addon = get_addon()
    lang = addon.getLocalizedString
    method, key, result = (('VideoLibrary.GetEpisodeDetails', 'episodeid', 'episodedetails') if media_type == 'episode'
                           else ('VideoLibrary.GetMovieDetails', 'movieid', 'moviedetails'))
    properties = ['title', 'file', 'streamdetails'] + (['season', 'episode'] if media_type == 'episode' else [])
    item = (jsonrpc(method, {key: dbid, 'properties': properties}) or {}).get(result) or {}
    video = item.get('file') or ''
    subs = read(video, item.get('streamdetails'), Folders(), load_states(), Files()) if video else None
    if subs is None:
        actions.notify(lang(30489), error=True)
        return
    if not subs:
        actions.notify(lang(30488))
        return
    for sub in subs:
        sub['syncState'] = sub['syncState'] or 'unknown'
    chosen = 0
    while True:
        lines = []
        for sub in subs:
            where = split_path(sub['path'])[1] if sub['external'] else ' - '.join(t for t in (lang(30490), sub['name']) if t)
            lines.append('[COLOR %s]%s[/COLOR]  %s  [COLOR grey]%s[/COLOR]' % (
                STATE_COLORS[sub['syncState']], lang(STATE_LABELS[sub['syncState']]), language_name(sub['language']), where))
        chosen = xbmcgui.Dialog().select('%s: %s' % (lang(30483), item.get('title') or ''), lines, preselect=chosen)
        if chosen < 0:
            return
        sub = subs[chosen]
        answer = xbmcgui.Dialog().select(language_name(sub['language']), [lang(STATE_LABELS[s]) for s in STATES],
                                         preselect=STATES.index(sub['syncState']))
        if answer < 0 or STATES[answer] == sub['syncState']:
            continue
        sub['syncState'] = STATES[answer]
        numbered = media_type == 'episode' and not is_movie(video)
        body = {'path': clean_path(video), 'subtitlePath': sub['path'], 'index': chosen, 'syncState': sub['syncState'],
                'season': to_int(item.get('season')) if numbered else None,
                'episode': to_int(item.get('episode')) if numbered else None}
        # not in the site yet, or no answer: it goes the next time the library is compared
        save_state(video, sub, chosen, sub['syncState'], None if has_key() and _send_state(body) else body)
