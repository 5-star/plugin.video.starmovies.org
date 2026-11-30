# -*- coding: utf-8 -*-
"""Library context menu "StarMovies: Lists": add the title to, or remove it from, your StarMovies lists."""
import xbmc

from resources.lib import actions
from resources.lib.starapi import get_addon, imdb_of, jsonrpc, valid_imdb


def info(label):
    return xbmc.getInfoLabel('ListItem.%s' % label)


def main():
    imdb = valid_imdb(info('UniqueID(imdb)')) or valid_imdb(info('IMDBNumber'))
    dbid = info('DBID')
    if not imdb and dbid.isdigit():
        method, key, result = (('VideoLibrary.GetTVShowDetails', 'tvshowid', 'tvshowdetails')
                               if info('DBTYPE') == 'tvshow' else ('VideoLibrary.GetMovieDetails', 'movieid', 'moviedetails'))
        details = (jsonrpc(method, {key: int(dbid), 'properties': ['uniqueid', 'imdbnumber']}) or {}).get(result) or {}
        imdb = imdb_of(details)
    if not imdb:
        actions.notify(get_addon().getLocalizedString(30095), error=True)
        return
    actions.lists_dialog(imdb, info('Title') or info('Label'))


if __name__ == '__main__':
    main()
