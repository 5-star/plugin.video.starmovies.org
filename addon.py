# -*- coding: utf-8 -*-
"""Star Movies: browse your www.starmovies.org lists inside Kodi."""
import os
import sys
from urllib.parse import parse_qsl, unquote, urlencode

import xbmc
import xbmcgui
import xbmcplugin
import xbmcvfs

from resources.lib.starapi import ADDON_ID, ApiError, call_json, get_addon, has_credentials, log

# menu id: (label id, list type, video type, order)
MENU = [
    ('ratedMovies', 30004, 'rated', 'M', 'usrrating'),
    ('ratedTv', 30005, 'rated', 'S', 'usrrating'),
    ('watchlistMovies', 30006, 'watchlist', 'M', 'date'),
    ('watchlistTv', 30007, 'watchlist', 'S', 'date'),
    ('favoriteMovies', 30008, 'favorites', 'M', 'date'),
    ('favoriteTv', 30009, 'favorites', 'S', 'date'),
    ('watchedMovies', 30018, 'watched', 'M', 'watched'),
    ('watchedTv', 30019, 'watched', 'S', 'watched'),
]


def build_url(**query):
    return 'plugin://%s/?%s' % (ADDON_ID, urlencode(query))


def to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def playable_link(link):
    """The site may return links url-encoded; Kodi needs them plain."""
    link = (link or '').strip()
    if link and '://' not in link and '%3a' in link.lower():
        link = unquote(link)
    return link


class Plugin(object):

    def __init__(self, argv):
        self.handle = to_int(argv[1], -1)
        self.params = dict(parse_qsl(argv[2].lstrip('?'))) if len(argv) > 2 else {}
        self.addon = get_addon()
        self.lang = self.addon.getLocalizedString
        self.media = os.path.join(xbmcvfs.translatePath(self.addon.getAddonInfo('path')), 'resources', 'media')

    def run(self):
        action = self.params.get('action')
        if action == 'nolink':
            xbmcgui.Dialog().notification(self.addon.getAddonInfo('name'), self.lang(30033),
                                          xbmcgui.NOTIFICATION_INFO, 3000)
            return
        if not has_credentials():
            xbmcgui.Dialog().notification(self.addon.getAddonInfo('name'), self.lang(30016),
                                          xbmcgui.NOTIFICATION_WARNING, 4000)
            self.addon.openSettings()
            xbmcplugin.endOfDirectory(self.handle, succeeded=False)
            return
        entry = next((m for m in MENU if m[0] == (self.params.get('menu') or '')), None)
        if entry:
            self.list_items(entry)
        else:
            self.main_menu()

    def main_menu(self):
        items = []
        for menu_id, label_id, _, video_type, _ in MENU:
            icon = os.path.join(self.media, 'movies.png' if video_type == 'M' else 'episodes.png')
            item = xbmcgui.ListItem(self.lang(label_id), offscreen=True)
            item.setArt({'icon': icon, 'thumb': icon, 'fanart': self.addon.getAddonInfo('fanart')})
            items.append((build_url(menu=menu_id), item, True))
        xbmcplugin.setContent(self.handle, 'files')
        xbmcplugin.addDirectoryItems(self.handle, items, len(items))
        xbmcplugin.endOfDirectory(self.handle)

    def list_items(self, entry):
        _, label_id, list_type, video_type, order = entry
        tv = video_type == 'S'
        xbmcplugin.setPluginCategory(self.handle, self.lang(label_id))
        try:
            rows = call_json('getList', ('listType', list_type), ('videoType', video_type),
                             ('order', order), ('pg', 0), ('pgSize', 5000))
        except ApiError as exc:
            log('getList failed: %s' % exc, xbmc.LOGWARNING)
            xbmcgui.Dialog().notification(self.addon.getAddonInfo('name'), '%s (%s)' % (self.lang(30034), exc),
                                          xbmcgui.NOTIFICATION_ERROR, 5000)
            xbmcplugin.endOfDirectory(self.handle, succeeded=False)
            return

        items = []
        episodes = tv and list_type == 'watched'
        for row in rows or []:
            title = row.get('title') or ''
            item = xbmcgui.ListItem(title, offscreen=True)
            tag = item.getVideoInfoTag()
            tag.setTitle(title)
            if episodes and row.get('season') is not None:
                season, episode = to_int(row.get('season')), to_int(row.get('episode'))
                ep_title = row.get('episodetitle') or ''
                item.setLabel('%s %dx%02d - %s' % (title, season, episode, ep_title))
                tag.setMediaType('episode')
                tag.setTvShowTitle(title)
                tag.setTitle(ep_title or title)
                tag.setSeason(season)
                tag.setEpisode(episode)
            else:
                tag.setMediaType('tvshow' if tv else 'movie')
            released = str(row.get('release_date') or '')
            if to_int(released[:4]):
                tag.setYear(to_int(released[:4]))
            if len(released) >= 10:
                tag.setPremiered(released[:10])
            if row.get('imdbId'):
                tag.setIMDBNumber(row['imdbId'])
                tag.setUniqueIDs({'imdb': row['imdbId']}, 'imdb')
            if to_int(row.get('userrating')):
                tag.setUserRating(to_int(row['userrating']))
            art = {}
            if row.get('poster'):
                art['poster'] = art['thumb'] = row['poster'].strip()
            if row.get('backdrop'):
                art['fanart'] = row['backdrop'].strip()
            item.setArt(art)

            link = playable_link(row.get('link'))
            if link:
                item.setProperty('IsPlayable', 'true')
            else:
                link = build_url(action='nolink')
                item.setProperty('IsPlayable', 'false')
            items.append((link, item, False))

        xbmcplugin.setContent(self.handle, 'episodes' if episodes else ('tvshows' if tv else 'movies'))
        xbmcplugin.addDirectoryItems(self.handle, items, len(items))
        for method in (xbmcplugin.SORT_METHOD_UNSORTED, xbmcplugin.SORT_METHOD_LABEL_IGNORE_THE,
                       xbmcplugin.SORT_METHOD_VIDEO_YEAR, xbmcplugin.SORT_METHOD_VIDEO_USER_RATING):
            xbmcplugin.addSortMethod(self.handle, method)
        xbmcplugin.endOfDirectory(self.handle)


if __name__ == '__main__':
    Plugin(sys.argv).run()
