# -*- coding: utf-8 -*-
"""Library context menu "StarMovies: Rate". Watched / unwatched is followed by the service."""
import xbmc

from resources.lib import actions
from resources.lib.starapi import get_addon, imdb_of, jsonrpc, valid_imdb


def info(label):
    return xbmc.getInfoLabel('ListItem.%s' % label)


def main():
    lang = get_addon().getLocalizedString
    imdb = valid_imdb(info('UniqueID(imdb)')) or valid_imdb(info('IMDBNumber'))
    dbid = info('DBID')
    if not imdb and dbid.isdigit():  # TV shows often do not expose the imdb id as an infolabel: ask the library
        method, key, result = (('VideoLibrary.GetTVShowDetails', 'tvshowid', 'tvshowdetails')
                               if info('DBTYPE') == 'tvshow' else ('VideoLibrary.GetMovieDetails', 'movieid', 'moviedetails'))
        details = (jsonrpc(method, {key: int(dbid), 'properties': ['uniqueid', 'imdbnumber']}) or {}).get(result) or {}
        imdb = imdb_of(details)
    if not imdb:
        actions.notify(lang(30095), error=True)
        return
    title = info('Title') or info('Label')
    current = actions.current_rating_of(info('UserRating'))
    actions.rate_dialog(imdb, title, current)


if __name__ == '__main__':
    main()
