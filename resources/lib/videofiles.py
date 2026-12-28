# -*- coding: utf-8 -*-
"""What the files themselves tell and Kodi does not: size, header of the video, language of the text of a
subtitle. Each file is opened once: the result is kept until its size or date changes."""
import os

import xbmcvfs

from . import container, subtitles, textlang
from .starapi import log

CACHE_FILE = 'library_files.json'
MAX_SIZE = 1 << 43  # 8 TB: no video is this big
MAX_INT = 2 ** 31 - 1  # the site refuses a whole request with a bigger number


def _stat(path, known=None):
    """[size, date]; [0, 0] when the file is not there. Kodi does not say that it is not: it returns whatever was in
    memory, so what is not already known is only believed when the file exists."""
    try:
        stat = xbmcvfs.Stat(path)
        found = [int(stat.st_size()), int(stat.st_mtime())]
    except Exception:
        return [0, 0]
    if not 0 < found[0] < MAX_SIZE or (found != known and not xbmcvfs.exists(path)):
        return [0, 0]
    return found


class Handle(object):
    """A Kodi file (disk, smb://, nfs://...) as container.py reads it."""

    def __init__(self, path):
        self.file = xbmcvfs.File(path)
        self.size = self.file.size()

    def read(self, count):
        return bytes(self.file.readBytes(count))

    def seek(self, position):
        self.file.seek(position, 0)

    def close(self):
        self.file.close()


class Files(object):
    """May be used by several threads, each with its own files."""

    def __init__(self):
        self.known = subtitles.read_json(self._path())  # path -> [size, date, result]
        self.seen = set()

    @staticmethod
    def _path():
        return os.path.join(subtitles.profile_folder(), CACHE_FILE)

    def save(self, prune=False):
        """prune: forget the files this run did not see; only after a run over the whole library."""
        if prune:
            self.known = dict((path, entry) for path, entry in self.known.items() if path in self.seen)
        subtitles.write_json(self._path(), self.known)

    def _get(self, path, work):
        path_key = subtitles.clean_path(path)
        self.seen.add(path_key)
        old = self.known.get(path_key)
        if old and not 0 < old[0] < MAX_SIZE:  # kept by a version that believed anything
            self.known.pop(path_key, None)
            old = None
        size, date = _stat(path, old and old[:2])
        if not size:
            return old
        if not old or old[:2] != [size, date]:
            try:
                result = work(path)
            except Exception as exc:  # another container, a damaged file: known by its size only
                log('Not read: %s: %s' % (path_key, exc))
                result = None
            old = self.known[path_key] = [size, date, result]
        return old

    def video(self, path):
        """{'size', 'header'}; None when the file has never been read and cannot be read now."""
        self.seen.add(subtitles.clean_path(subtitles.first_file(path)))
        entry = self._get(subtitles.first_file(path), _header)
        if not entry:
            return None
        size, header = entry[0], entry[2]
        parts = path[8:].split(' , ')[1:] if path.startswith('stack://') else []
        if parts:  # the header tells the duration of the first part only
            size += sum(self._size(part.replace(',,', ',')) for part in parts)
            header = dict(header, duration=0) if header else None
        return {'size': size, 'header': header}

    @staticmethod
    def _size(path):
        return _stat(path)[0]

    def subtitle(self, path):
        """(size, language of its text) of a subtitle file; the language is '' when it is not clear."""
        if not path.lower().endswith(('.srt', '.ass', '.ssa', '.vtt', '.smi')):
            return self._size(path) or None, ''
        entry = self._get(path, _language)
        return (entry[0], entry[2] or '') if entry else (None, '')


def _header(path):
    handle = Handle(path)
    try:
        return container.parse(handle)
    finally:
        handle.close()


def _language(path):
    handle = Handle(path)
    try:
        return textlang.detect(handle.read(textlang.SAMPLE))
    finally:
        handle.close()


# --------------------------------------------------------------------------
# Kodi's details with the ones of the header
# --------------------------------------------------------------------------
def complete(payload, info):
    """Completes video and audio of a payload in place."""
    header = (info or {}).get('header') or {}
    video, seen = payload['video'], header.get('video') or {}
    for name in ('codec', 'width', 'height', 'hdr'):
        video[name] = seen.get(name) or video[name]
    video['duration'] = header.get('duration') or video['duration']
    video['container'] = header.get('container')
    video['size'] = (info or {}).get('size')
    video['bitrate'] = int(video['size'] * 8 / 1000 / video['duration']) if video['size'] and video['duration'] else None
    if video['bitrate'] and video['bitrate'] > MAX_INT:
        video['bitrate'] = None
    if not header.get('audio'):
        return
    kodi = payload['audio'] if len(payload['audio']) == len(header['audio']) else [{}] * len(header['audio'])
    payload['audio'] = [{
        # Kodi knows the variants the header does not tell: dts -> dtshd_ma
        'codec': known['codec'] if (known.get('codec') or '').startswith(track['codec'] or '?') else track['codec'],
        'channels': known.get('channels') or track['channels'],
        'language': subtitles.track_language(track) or known.get('language'),
        'name': track['name'], 'default': track['default']} for track, known in zip(header['audio'], kodi)]
