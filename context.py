# -*- coding: utf-8 -*-
"""Context menu "Rate at StarMovies": watchlist, favourites, watched and rating."""
import xbmc
import xbmcgui

from resources.lib.starapi import ApiError, call, call_json, get_addon, has_credentials, log, strip_xml, tmdb


def info(label):
    return xbmc.getInfoLabel('ListItem.%s' % label)


def find_tmdb_id(db_type, title, year):
    """TMDB id of the focused item, from its unique ids or a search."""
    tmdb_id = info('UniqueID(tmdb)') or info('Top250')  # Top250: legacy, set by old addons
    if tmdb_id:
        return tmdb_id
    tv = db_type == 'tvshow'
    lookups = [('imdb_id', info('UniqueID(imdb)') or (info('IMDBNumber') if not tv else ''))]
    if tv:
        lookups.append(('tvdb_id', info('UniqueID(tvdb)') or info('IMDBNumber')))
    for source, external_id in lookups:
        if not external_id:
            continue
        found = tmdb('find/%s' % external_id, external_source=source)
        results = found.get('tv_results' if tv else 'movie_results') or []
        if results:
            return results[0]['id']
    searches = [{'year': year}, {}] if year and not tv else [{}]
    for params in searches:
        found = tmdb('search/%s' % ('tv' if tv else 'movie'), query=title, **params)
        if found.get('results'):
            return found['results'][0]['id']
    return ''


def main():
    addon = get_addon()
    lang = addon.getLocalizedString
    name = lang(30010)
    if not has_credentials():
        xbmcgui.Dialog().notification(name, lang(30016), xbmcgui.NOTIFICATION_WARNING, 4000)
        addon.openSettings()
        return

    db_type = info('DBTYPE') or ('tvshow' if xbmc.getInfoLabel('Container.Content') == 'tvshows' else 'movie')
    video_type = 'S' if db_type == 'tvshow' else 'M'
    title = info('Title') or info('Label')
    kodi_id = info('DBID') or '0'
    imdb_id = info('UniqueID(imdb)') or (info('IMDBNumber') if video_type == 'M' else '')

    try:
        tmdb_id = find_tmdb_id(db_type, title, info('Year'))
    except Exception as exc:
        log('TMDB lookup failed: %s' % exc, xbmc.LOGWARNING)
        tmdb_id = ''
    if not tmdb_id:
        xbmcgui.Dialog().notification(name, lang(30017), xbmcgui.NOTIFICATION_WARNING, 4000)
        return

    try:
        states = call_json('getStates', ('videoType', video_type), ('tmdbId', tmdb_id), ('imdbId', imdb_id))
    except ApiError as exc:
        xbmcgui.Dialog().notification(name, '%s (%s)' % (lang(30034), exc), xbmcgui.NOTIFICATION_ERROR, 5000)
        return

    def marked(key):
        return states.get(key) not in (None, '', 'None')

    # (label, func, list type, rating)
    options = [
        (lang(30012) if marked('watchlist') else lang(30011), 'unMark' if marked('watchlist') else 'Mark', 'watchlist', 0),
        (lang(30014) if marked('favorites') else lang(30013), 'unMark' if marked('favorites') else 'Mark', 'favorites', 0),
        (lang(30023) if marked('watched') else lang(30022), 'unMark' if marked('watched') else 'Mark', 'watched', 0),
    ]
    if marked('rated'):
        options.append((lang(30015), 'unMark', 'rated', 0))
    options += [('★ %d' % rating, 'Mark', 'rated', rating) for rating in range(10, 0, -1)]

    choice = xbmcgui.Dialog().select('%s - %s' % (name, title), [o[0] for o in options])
    if choice < 0:
        return
    _, func, list_type, rating = options[choice]
    try:
        answer = call('kodiMark', ('func', func), ('lstType', list_type), ('rating', rating),
                      ('videoType', video_type), ('tmdbId', tmdb_id), ('imdbId', imdb_id),
                      ('tvdbId', 0), ('kodiId', kodi_id))
    except ApiError as exc:
        answer = '%s (%s)' % (lang(30034), exc)
    answer = strip_xml(answer)
    xbmcgui.Dialog().notification(name, answer[:120] or name, addon.getAddonInfo('icon'), 3000)


if __name__ == '__main__':
    main()
