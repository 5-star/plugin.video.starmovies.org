# -*- coding: utf-8 -*-
"""Rating / watched actions shared by the lists and the library context menu."""
import json
from urllib.parse import urlencode

import xbmc
import xbmcgui

from .starapi import ApiError, get_addon, has_key, list_add, list_remove, rate, rating_of, title_lists, to_int

TMDB_HELPER = 'plugin.video.themoviedb.helper'
UMBRELLA = 'plugin.video.umbrella'


def _lang(string_id):
    return get_addon().getLocalizedString(string_id)


def notify(message, error=False):
    addon = get_addon()
    xbmcgui.Dialog().notification(addon.getAddonInfo('name'), message,
                                  xbmcgui.NOTIFICATION_ERROR if error else addon.getAddonInfo('icon'),
                                  5000 if error else 3000)


def report_error(exc):
    """Explains an API error; offers the settings when the key is the problem."""
    if exc.unauthorized:
        if xbmcgui.Dialog().yesno(get_addon().getAddonInfo('name'),
                                  '%s[CR][I]%s[/I][CR][CR]%s' % (_lang(30060), exc, _lang(30061))):
            get_addon().openSettings()
    elif exc.daily_limit:
        notify(_lang(30452), error=True)
    else:
        notify('%s (%s)' % (_lang(30062), exc), error=True)


def ensure_key():
    if has_key():
        return True
    if xbmcgui.Dialog().yesno(get_addon().getAddonInfo('name'), _lang(30063)):
        get_addon().openSettings()
    return False


def rate_dialog(imdb_id, title, current=0):
    """Asks for a rating and sends it. Returns True when something changed."""
    if not ensure_key():
        return False
    current = rating_of(imdb_id, title) or current  # the site's rating wins over Kodi's
    options = ['★ %d' % value for value in range(10, 0, -1)]
    values = list(range(10, 0, -1))
    options.append(_lang(30070))  # remove rating
    values.append(0)
    heading = '%s - %s' % (_lang(30071), title)
    preselect = values.index(current) if current in values[:-1] else -1
    choice = xbmcgui.Dialog().select(heading, options, preselect=preselect)
    if choice < 0:
        return False
    try:
        rate(imdb_id, values[choice])
    except ApiError as exc:
        report_error(exc)
        return False
    notify(_lang(30072) % values[choice] if values[choice] else _lang(30073))
    return True


def lists_dialog(imdb_id, title):
    """All the lists, those the title belongs to ticked: ticking adds it, unticking removes it."""
    if not ensure_key():
        return False
    try:
        lists = title_lists(imdb_id)
    except ApiError as exc:
        report_error(exc)
        return False
    if not lists:
        notify(_lang(30085), error=True)
        return False
    # rows: the personal library (Movies, Shows) under its own subtitle, then the other lists
    rows = []
    for heading, group in ((30185, [i for i in lists if i['library']]), (30140, [i for i in lists if not i['library']])):
        if group:
            rows.append(heading)  # subtitle (a string id): shown, never changes anything
            rows += group
    names = [('[COLOR gray]- %s -[/COLOR]' % _lang(row).upper()) if isinstance(row, int) else row['name'] for row in rows]
    before = [i for i, row in enumerate(rows) if isinstance(row, dict) and row['contains']]
    chosen = xbmcgui.Dialog().multiselect('%s - %s' % (_lang(30183), title), names, preselect=before)
    if chosen is None:
        return False
    added = [rows[i] for i in chosen if isinstance(rows[i], dict) and i not in before]
    removed = [rows[i] for i in before if i not in chosen]
    done = {list_add: 0, list_remove: 0}
    failed = 0
    for item, call in [(item, list_add) for item in added] + [(item, list_remove) for item in removed]:
        try:
            call(item['id'], imdb_id)
            done[call] += 1
        except ApiError as exc:
            if exc.unauthorized:
                report_error(exc)
                return False
            failed += 1
    if added or removed:
        message = _lang(30184) % (done[list_add], done[list_remove])
        notify(message if not failed else '%s - %s' % (message, _lang(30115) % failed), error=bool(failed))
    return bool(done[list_add] or done[list_remove])


def tmdb_helper_installed():
    return xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % TMDB_HELPER)


def tmdb_helper_details(imdb_id, media_type):
    """TMDb Helper's page for a title (it resolves the TMDb id from the imdb id)."""
    query = urlencode({'info': 'details', 'tmdb_type': 'tv' if media_type == 'series' else 'movie',
                       'imdb_id': imdb_id})
    return 'plugin://%s/?%s' % (TMDB_HELPER, query)


def umbrella_installed():
    return xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % UMBRELLA)


def umbrella_play(imdb_id, title, year=0):
    """The url Umbrella itself plays a movie with (the one TMDb Helper uses): started with PlayMedia, because
    action=play only works inside a directory listing and the stream chosen in its dialog never starts."""
    meta = {'imdb': imdb_id, 'imdbnumber': imdb_id, 'mediatype': 'movie', 'title': title}
    query = {'action': 'play_Item', 'title': title, 'imdb': imdb_id}
    if year:
        query['year'] = year
        meta['year'] = str(year)
    query['meta'] = json.dumps(meta)
    return 'plugin://%s/?%s' % (UMBRELLA, urlencode(query))


def title_menu(imdb_id, title, media_type, watched, current_rating=0, year=0):
    """Actions dialog for a title that is not in the Kodi library."""
    labels, handlers = [], []
    if tmdb_helper_installed():
        labels.append(_lang(30076))
        handlers.append(lambda: xbmc.executebuiltin('ActivateWindow(Videos,"%s",return)'
                                                    % tmdb_helper_details(imdb_id, media_type)))
    if media_type != 'series' and umbrella_installed():
        labels.append(_lang(30187))
        handlers.append(lambda: xbmc.executebuiltin('PlayMedia("%s")' % umbrella_play(imdb_id, title, year)) or False)
    labels.append(_lang(30071))
    handlers.append(lambda: rate_dialog(imdb_id, title, current_rating))
    choice = xbmcgui.Dialog().contextmenu(labels)
    if choice < 0:
        return False
    return bool(handlers[choice]())


def current_rating_of(value):
    rating = to_int(round(float(value or 0))) if str(value or '').replace('.', '', 1).isdigit() else 0
    return rating if 1 <= rating <= 10 else 0
