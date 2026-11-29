# -*- coding: utf-8 -*-
"""Synchronise the Kodi library with www.starmovies.org.

collection : every movie / TV show in the library (one request)
rated      : library titles with a user rating
watched    : library titles already watched
"""
import unicodedata

import xbmc
import xbmcgui

from .starapi import ApiError, call, get_addon, has_credentials, jsonrpc, log, post, strip_xml, to_int

PROPERTIES = ['imdbnumber', 'userrating', 'playcount', 'lastplayed', 'dateadded', 'file']
LIBRARY = {'M': ('VideoLibrary.GetMovies', 'movies', 'movieid'),
           'S': ('VideoLibrary.GetTvShows', 'tvshows', 'tvshowid')}
NO_DATE = '2000-01-01'


def to_ascii(text):
    """The web service only accepts plain ASCII: 'Amélie' -> 'Amelie'."""
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')


def sync_collection(video_type):
    method, _, _ = LIBRARY[video_type]
    raw = jsonrpc(method, {'properties': PROPERTIES}, raw=True)
    answer = post('synchCollection', ('videoType', video_type), ('json', '[%s]' % to_ascii(raw)))
    log('synchCollection %s: %s' % (video_type, strip_xml(answer)), xbmc.LOGINFO)
    return strip_xml(answer)


def library_items(video_type, list_type):
    method, key, _ = LIBRARY[video_type]
    items = (jsonrpc(method, {'properties': PROPERTIES}) or {}).get(key) or []
    items = [i for i in items if i.get('imdbnumber')]
    if list_type == 'watched':
        items = [i for i in items if to_int(i.get('playcount')) > 0]
    elif list_type == 'rated':
        items = [i for i in items if to_int(i.get('userrating')) > 0]
    return items


def sync_list(list_type, video_type, progress=None):
    """Sends each title; returns (sent, failed)."""
    _, _, id_key = LIBRARY[video_type]
    items = library_items(video_type, list_type)
    sent = failed = 0
    for index, item in enumerate(items):
        if progress:
            progress.update(int(index * 100 / max(1, len(items))), None, item.get('label', ''))
        if list_type == 'watched':
            date, link = str(item.get('lastplayed') or '')[:10] or NO_DATE, item.get('file', '')
        elif list_type == 'collection':
            date, link = str(item.get('dateadded') or '')[:10] or NO_DATE, ''
        else:
            date, link = '', ''
        try:
            call('synchList', ('listType', list_type), ('videoType', video_type),
                 ('kodiId', item[id_key]), ('externalId', item['imdbnumber']),
                 ('rating', to_int(item.get('userrating'))), ('date', date), ('link', link))
            sent += 1
        except ApiError as exc:
            log('synchList %s %s: %s' % (list_type, item['imdbnumber'], exc), xbmc.LOGWARNING)
            failed += 1
    return sent, failed


def run_from_settings(list_type, video_type):
    """Settings buttons: RunScript(.../synch.py,<list type>,<M|S>)."""
    addon = get_addon()
    lang = addon.getLocalizedString
    name = addon.getAddonInfo('name')
    if not has_credentials():
        xbmcgui.Dialog().notification(name, lang(30016), xbmcgui.NOTIFICATION_WARNING, 4000)
        return
    title = lang({('collection', 'M'): 30020, ('collection', 'S'): 30021, ('rated', 'M'): 30004,
                  ('rated', 'S'): 30005, ('watched', 'M'): 30018, ('watched', 'S'): 30019}[(list_type, video_type)])
    if list_type == 'collection':
        xbmcgui.Dialog().notification(name, '%s: %s' % (lang(30035), title), addon.getAddonInfo('icon'), 2000)
        try:
            answer = sync_collection(video_type)
        except ApiError as exc:
            xbmcgui.Dialog().notification(name, '%s (%s)' % (lang(30034), exc), xbmcgui.NOTIFICATION_ERROR, 5000)
            return
        xbmcgui.Dialog().notification(name, answer[:120] or lang(30036), addon.getAddonInfo('icon'), 4000)
        return

    progress = xbmcgui.DialogProgressBG()
    progress.create(name, title)
    try:
        sent, failed = sync_list(list_type, video_type, progress)
    finally:
        progress.close()
    message = lang(30037) % sent
    if failed:
        message += ' - ' + lang(30038) % failed
    xbmcgui.Dialog().notification(name, message, xbmcgui.NOTIFICATION_WARNING if failed else addon.getAddonInfo('icon'), 5000)
