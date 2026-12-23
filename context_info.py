# -*- coding: utf-8 -*-
"""Context menu "StarMovies: Info": the StarMovies page of the focused movie / TV show, inside Kodi."""
import xbmc

from resources.lib.info import api, library, windows


def info(label):
    return xbmc.getInfoLabel('ListItem.%s' % label)


def main():
    if not api.api_key():
        windows.notify(windows.L(30401), error=True)
        xbmc.executebuiltin('Addon.OpenSettings(%s)' % api.ADDON_ID)
        return
    imdb = library.imdb_of_listitem(info)
    if not imdb:
        windows.notify(windows.L(30404), error=True)
        return
    art = {'poster': info('Art(poster)') or info('Art(tvshow.poster)'),
           'fanart': info('Art(fanart)') or info('Art(tvshow.fanart)')}
    windows.Navigator().run('title', imdb, art)


if __name__ == '__main__':
    main()
