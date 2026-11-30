# -*- coding: utf-8 -*-
"""Star Movies plugin: browse your www.starmovies.org lists inside Kodi."""
import os
import sys
import time
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcgui
import xbmcplugin
import xbmcvfs

from . import actions, overlay
from .starapi import (ADDON_ID, ApiError, account_name, following_people, get_addon, has_key, jsonrpc, library_index, list_page,
                      library_menu, me, person_titles, to_int, valid_imdb)


def build_url(**query):
    return 'plugin://%s/?%s' % (ADDON_ID, urlencode(query))


class Plugin(object):

    def __init__(self, argv):
        self.handle = to_int(argv[1], -1)
        self.params = dict(parse_qsl(argv[2].lstrip('?'))) if len(argv) > 2 else {}
        self.addon = get_addon()
        self.lang = self.addon.getLocalizedString
        self.media = os.path.join(xbmcvfs.translatePath(self.addon.getAddonInfo('path')), 'resources', 'media')
        self.fanart = self.addon.getAddonInfo('fanart')
        self.sorts = set()  # the ways to sort that the titles of this screen can support

    @staticmethod
    def set_menu(item, entries):
        """Context menu of the addon's items: every option is prefixed with StarMovies."""
        item.addContextMenuItems([('StarMovies: %s' % label, action) for label, action in entries])

    def icon(self, name):
        return os.path.join(self.media, name)

    # -- routing --------------------------------------------------------------
    def run(self):
        action = self.params.get('action') or ('list' if self.params.get('menu') is None and 'id' in self.params else 'root')
        handler = getattr(self, 'do_' + action, None) or self.do_root
        handler()

    def finish(self, items, content='files', category=None, sort=False, succeeded=True):
        if category:
            xbmcplugin.setPluginCategory(self.handle, category)
        xbmcplugin.setContent(self.handle, content)
        xbmcplugin.addDirectoryItems(self.handle, items, len(items))
        if sort:  # Kodi's own "Sort by": the site's order first, then title, year and what the titles carry
            methods = ['UNSORTED', 'LABEL_IGNORE_THE', 'VIDEO_YEAR']
            methods += [name for name in ('VIDEO_RUNTIME', 'VIDEO_USER_RATING', 'VIDEO_RATING', 'DATE', 'LASTPLAYED', 'PLAYCOUNT')
                        if name in self.sorts]
            for name in methods:
                method = getattr(xbmcplugin, 'SORT_METHOD_' + name, None)
                if method is not None:
                    xbmcplugin.addSortMethod(self.handle, method)
        xbmcplugin.endOfDirectory(self.handle, succeeded=succeeded, cacheToDisc=False)

    def message_item(self, label, plot, url, icon='DefaultIconInfo.png', folder=False):
        item = xbmcgui.ListItem(label, offscreen=True)
        item.setArt({'icon': icon, 'thumb': icon, 'fanart': self.fanart})
        item.getVideoInfoTag().setPlot(plot)
        item.setProperty('IsPlayable', 'false')
        return url, item, folder

    def error_items(self, exc):
        if exc.unauthorized:
            return [self.message_item('[B]%s[/B]' % self.lang(30060), '%s[CR][CR]%s' % (exc, self.lang(30061)),
                                      build_url(action='settings'), 'DefaultIconError.png')]
        return [self.message_item('[B]%s[/B]' % self.lang(30062), '%s[CR][CR]%s' % (exc, self.lang(30064)),
                                  build_url(action='refresh'), 'DefaultIconError.png')]

    # -- screens --------------------------------------------------------------
    def do_root(self):
        name = self.addon.getAddonInfo('name')
        if not has_key():
            item = self.message_item('[B]%s[/B]' % self.lang(30063), self.lang(30065), build_url(action='settings'),
                                     self.addon.getAddonInfo('icon'))
            self.finish([item], category=name)
            return
        try:
            groups = library_menu()
        except ApiError as exc:
            self.finish(self.error_items(exc), category=name)
            return
        smart = {'watched': (30121, 30126), 'rated': (30122, 30127), 'following': (30129, 30136)}
        items = []
        for group, heading in (('activity', 30138), ('library', 30139), ('lists', 30140)):
            entries = groups.get(group) or []
            if not entries:
                continue
            head = xbmcgui.ListItem('[COLOR gray]- %s -[/COLOR]' % self.lang(heading).upper(), offscreen=True)
            head.setArt({'icon': self.icon('blank.png'), 'thumb': self.icon('blank.png'), 'fanart': self.fanart})
            head.setProperty('IsPlayable', 'false')
            items.append((build_url(action='noop'), head, False))
            for entry in entries:
                items.append(self.menu_item(entry, smart))
        if not items:
            items = [self.message_item(self.lang(30085), self.lang(30086), build_url(action='refresh'))]
        self.finish(items, category=name)

    def menu_item(self, entry, smart):
        key = entry['key']
        label2 = self.lang(30137) % entry['count'] if key == 'following' else self.lang(30080) % entry['count']
        item = xbmcgui.ListItem('%s  [COLOR gray](%d)[/COLOR]' % (entry['name'], entry['count']), label2=label2, offscreen=True)
        icon = self.icon({'watched': 'watched', 'rated': 'rated', 'following': 'following', 'movies': 'film',
                          'shows': 'shows'}.get(key, 'lists') + '.png')
        item.setArt({'icon': icon, 'thumb': icon, 'fanart': self.fanart})
        self.set_menu(item, [(self.lang(30084), 'Addon.OpenSettings(%s)' % ADDON_ID)])
        if key == 'following':
            target = build_url(action='people', name=entry['name'])
        elif key in smart:
            target = build_url(action='list', id=key, name=entry['name'], count=entry['count'])
        else:
            target = build_url(action='list', id=entry['id'], name=entry['name'], count=entry['count'])
        return target, item, True

    def load_all(self, route, name, count):
        """Every entry of a list (kept for a while); None when cancelled."""
        entries = overlay.cache_read('list_%s' % route)
        # the count of the menu is read fresh: when the site has more (or fewer) titles than the kept copy, read again
        if entries is not None and (not count or route in ('following', 'news') or len(entries) == count):
            return entries
        entries, page = [], 1
        progress = xbmcgui.DialogProgress()
        progress.create(name, self.lang(30151))
        try:
            while True:
                if progress.iscanceled():
                    return None
                progress.update(min(95, int(len(entries) * 100 / count)) if count else min(95, page * 2),
                                '%s[CR]%d' % (self.lang(30151), len(entries)))
                batch, more = list_page(route, page, 500)
                entries += batch
                if not more or not batch:
                    break
                page += 1
                time.sleep(0.1)  # thousands of titles are many requests
        finally:
            progress.close()
        overlay.cache_write('list_%s' % route, entries)
        return entries

    def do_list(self):
        list_id = self.params.get('id')
        name = self.params.get('name', '')
        try:
            entries = self.load_all(list_id, name, to_int(self.params.get('count')))
        except ApiError as exc:
            self.finish(self.error_items(exc), category=name)
            return
        if entries is None:  # cancelled: stay where we were
            xbmcplugin.endOfDirectory(self.handle, succeeded=False)
            return
        index = library_index() if any(e['kind'] == 'title' for e in entries) else {}
        info = overlay.load() if list_id in ('following', 'news') else None  # rating and lists beside each title
        items = [self.person_item(e) if e['kind'] == 'person' else self.title_item(e, index, info) for e in entries]
        types = set(e['type'] for e in entries if e['kind'] == 'title')
        has_people = any(e['kind'] == 'person' for e in entries)
        if has_people and not types:
            content = 'actors'
        elif types == {'series'} and not has_people:
            content = 'tvshows'
        else:  # movies, and mixed lists: the same view as Movies, so the skin shows the year the same way
            content = 'movies'
        if not entries:
            items = [self.message_item(self.lang(30088), '', build_url(action='refresh'))]
        self.finish(items, content=content, category=name, sort=True)

    def title_item(self, entry, index, extra_info=None):
        """extra_info (following lists, people): {'ratings': {imdb: n}, 'lists': {imdb: [names]}} to show beside the title."""
        imdb = valid_imdb(entry['id'])
        series = entry['type'] == 'series'
        if extra_info is not None and not entry['rating']:
            entry['rating'] = extra_info['ratings'].get(imdb, 0)
        label = entry['title']
        if entry['date']:  # "watched" list
            label += '  [COLOR gray](%s)[/COLOR]' % entry['date']
        elif entry['release']:  # "following" lists
            label += '  [COLOR gray](%s)[/COLOR]' % entry['release']
        elif entry['roles']:  # a person's titles: Director, Actor...
            label += '  [COLOR gray](%s)[/COLOR]' % ', '.join(entry['roles'])
        if entry['rating']:
            label += '  [COLOR gold]%s[/COLOR]' % (self.lang(30186) % entry['rating'])
        if extra_info is not None:
            if entry['watched']:
                label += '  [COLOR green]%s[/COLOR]' % self.lang(30089)
            names = extra_info['lists'].get(imdb) or []
            if names:
                label += '  [COLOR deepskyblue]%s: %s[/COLOR]' % (
                    self.lang(30183), ', '.join(names) if len(names) <= 2 else '%d' % len(names))
        extra = entry['date'] or (self.lang(30186) % entry['rating'] if entry['rating'] else entry['release'])
        item = xbmcgui.ListItem(label, label2=extra or entry['subtitle'], offscreen=True)
        tag = item.getVideoInfoTag()
        tag.setMediaType('tvshow' if series else 'movie')
        tag.setTitle(label)
        if entry['year']:
            tag.setYear(entry['year'])
        if entry['runtime']:  # minutes, from the site: also for titles that are not in the library
            tag.setDuration(entry['runtime'] * 60)
            self.sorts.add('VIDEO_RUNTIME')
        if entry['avg'] not in (None, '', 0):
            try:
                tag.setRating(float(entry['avg']))  # the site's average
                self.sorts.add('VIDEO_RATING')
            except (TypeError, ValueError):
                pass
        if entry['release']:
            tag.setPremiered(entry['release'])
            item.setDateTime('%sT00:00:00Z' % entry['release'])
            self.sorts.add('DATE')
        if entry['date'] and entry['date'] != '2000-01-01':
            tag.setLastPlayed('%s 00:00:00' % entry['date'])
            self.sorts.add('LASTPLAYED')
        if imdb:
            tag.setIMDBNumber(imdb)
            tag.setUniqueIDs({'imdb': imdb}, 'imdb')
        if entry['watched'] or entry['date']:
            tag.setPlaycount(1)
            entry['watched'] = True
        if entry['rating']:
            tag.setUserRating(entry['rating'])
            self.sorts.add('VIDEO_USER_RATING')
        if entry['watched']:
            self.sorts.add('PLAYCOUNT')
        plot = []
        if entry['subtitle']:
            plot.append(entry['subtitle'])
        if entry['new']:
            plot.insert(0, '[B]%s[/B]' % self.lang(30133))
        if entry['who']:
            who = self.lang(30131) % ', '.join(entry['who'])
            plot.append(who + (' ' + self.lang(30132) % entry['more'] if entry['more'] else ''))
        if entry['release'] and not entry['date']:
            plot.append(self.lang(30134) % entry['release'])
        if entry['date']:
            plot.append(self.lang(30123) % entry['date'])
        if entry['rating']:
            plot.append(self.lang(30124) % entry['rating'])
        if entry['avg'] not in (None, ''):
            plot.append(self.lang(30125) % entry['avg'])
        if entry['watched'] or not entry['rating']:
            plot.append(self.lang(30089) if entry['watched'] else self.lang(30090))
        art = {'icon': 'DefaultTVShows.png' if series else 'DefaultMovies.png', 'fanart': self.fanart}
        if entry['poster']:
            art.update({'poster': entry['poster'], 'thumb': entry['poster']})
        item.setArt(art)

        local = index.get(imdb) if imdb else None
        menu = []
        if imdb:
            menu.append((self.lang(30071), 'RunPlugin(%s)' % build_url(action='rate', imdb=imdb, title=entry['title'])))
            menu.append((self.lang(30183), 'RunPlugin(%s)' % build_url(action='lists', imdb=imdb, title=entry['title'])))

        if local:
            kind, dbid, path = local
            tag.setDbId(dbid)
            plot.append('[B]%s[/B]' % self.lang(30091))
            if kind == 'movie' and path:
                url, folder = path, False
                item.setProperty('IsPlayable', 'true')
            else:
                url, folder = 'videodb://tvshows/titles/%d/' % dbid, True
        else:
            url, folder = build_url(action='title', imdb=imdb, title=entry['title'], type=entry['type'],
                                    watched=int(entry['watched'])), False
            item.setProperty('IsPlayable', 'false')
            if imdb:  # not in the library: Kodi cannot mark it, so the addon does
                menu.append((self.lang(30078) if entry['watched'] else self.lang(30077),
                             'RunPlugin(%s)' % build_url(action='watched', imdb=imdb, value=0 if entry['watched'] else 1)))
            if imdb and actions.tmdb_helper_installed():
                menu.insert(0, (self.lang(30076), 'ActivateWindow(Videos,"%s",return)'
                                % actions.tmdb_helper_details(imdb, entry['type'])))
                plot.append(self.lang(30092))
        self.set_menu(item, menu)
        tag.setPlot('[CR]'.join(plot))
        return url, item, folder

    def person_item(self, entry):
        """No video info tag here: the skin would draw the "unwatched" circle on every person."""
        label2 = ' · '.join(x for x in (entry['subtitle'], self.lang(30098) % entry['year'] if entry['year'] else '') if x)
        item = xbmcgui.ListItem(entry['title'], label2=label2, offscreen=True)
        icon = entry['poster'] or 'DefaultActor.png'
        item.setArt({'icon': icon, 'thumb': icon, 'poster': icon, 'fanart': self.fanart})
        if actions.tmdb_helper_installed():
            search = 'plugin://%s/?%s' % (actions.TMDB_HELPER, urlencode({'info': 'search', 'tmdb_type': 'person',
                                                                          'query': entry['title']}))
            self.set_menu(item, [(self.lang(30099), 'ActivateWindow(Videos,"%s",return)' % search)])
        return build_url(action='person', name=entry['title'], id=entry['id']), item, True

    def do_people(self):
        name = self.params.get('name') or self.lang(30129)
        try:
            people = following_people()
        except ApiError as exc:
            self.finish(self.error_items(exc), category=name)
            return
        item = xbmcgui.ListItem('[B]%s[/B]' % self.lang(30130), offscreen=True)
        item.setArt({'icon': self.icon('movies.png'), 'thumb': self.icon('movies.png'), 'fanart': self.fanart})
        news = xbmcgui.ListItem('[B]%s[/B]' % self.lang(30128), offscreen=True)
        news.setArt({'icon': self.icon('watched.png'), 'thumb': self.icon('watched.png'), 'fanart': self.fanart})
        items = [(build_url(action='list', id='news', name=self.lang(30128)), news, True),
                 (build_url(action='list', id='following', name=name), item, True)]
        items += [self.person_item(p) for p in people]
        self.finish(items, content='videos', category=name)

    def do_person(self):
        """Every title of the person at the site, with watched, rating and lists; the library is the fallback."""
        name = self.params.get('name', '')
        person_id = self.params.get('id', '')
        titles, info = [], None
        if person_id.startswith('nm'):
            try:
                titles, memberships = person_titles(person_id)
                info = {'ratings': dict((t['id'], t['rating']) for t in titles if t['rating']), 'lists': memberships}
            except ApiError as exc:
                self.finish(self.error_items(exc), category=name)
                return
        if titles:
            index = library_index()
            items = [self.title_item(t, index, info) for t in titles]
            types = set(t['type'] for t in titles)
            content = 'tvshows' if types == {'series'} else 'movies'
            self.finish(items, content=content, category=name, sort=True)
            return
        actor = {'actor': name}
        movies = (jsonrpc('VideoLibrary.GetMovies', {'filter': actor, 'properties': ['title', 'year', 'art', 'file', 'playcount']}) or {}).get('movies', [])
        shows = (jsonrpc('VideoLibrary.GetTVShows', {'filter': actor, 'properties': ['title', 'year', 'art', 'playcount']}) or {}).get('tvshows', [])
        items = []
        for movie in movies:
            item = xbmcgui.ListItem(movie['title'], offscreen=True)
            tag = item.getVideoInfoTag()
            tag.setMediaType('movie')
            tag.setTitle(movie['title'])
            tag.setYear(to_int(movie.get('year')))
            tag.setDbId(movie['movieid'])
            tag.setPlaycount(to_int(movie.get('playcount')))
            item.setArt(movie.get('art') or {})
            item.setProperty('IsPlayable', 'true')
            items.append((movie.get('file', ''), item, False))
        for show in shows:
            item = xbmcgui.ListItem(show['title'], offscreen=True)
            tag = item.getVideoInfoTag()
            tag.setMediaType('tvshow')
            tag.setTitle(show['title'])
            tag.setYear(to_int(show.get('year')))
            tag.setDbId(show['tvshowid'])
            item.setArt(show.get('art') or {})
            items.append(('videodb://tvshows/titles/%d/' % show['tvshowid'], item, True))
        if not items:
            items = [self.message_item(self.lang(30094) % name, '', build_url(action='noop'))]
        self.finish(items, content='movies' if movies and not shows else 'videos', category=name, sort=True)

    # -- actions --------------------------------------------------------------
    def do_title(self):
        imdb = valid_imdb(self.params.get('imdb'))
        if not imdb:
            actions.notify(self.lang(30095), error=True)
            return
        if actions.title_menu(imdb, self.params.get('title', ''), self.params.get('type', 'movie'),
                              self.params.get('watched') == '1'):
            xbmc.executebuiltin('Container.Refresh')

    def do_rate(self):
        imdb = valid_imdb(self.params.get('imdb'))
        if imdb and actions.rate_dialog(imdb, self.params.get('title', '')):
            xbmc.executebuiltin('Container.Refresh')

    def do_lists(self):
        imdb = valid_imdb(self.params.get('imdb'))
        if imdb and actions.lists_dialog(imdb, self.params.get('title', '')):
            xbmc.executebuiltin('Container.Refresh')

    def do_watched(self):
        imdb = valid_imdb(self.params.get('imdb'))
        if imdb and actions.watched_action(imdb, self.params.get('value') == '1'):
            xbmc.executebuiltin('Container.Refresh')

    def do_settings(self):
        self.addon.openSettings()
        xbmc.executebuiltin('Container.Refresh')

    def do_refresh(self):
        xbmc.executebuiltin('Container.Refresh')

    def do_pair(self):
        """Settings button: connect with a code approved at the site, no key to type."""
        from .pairing import run_pair
        run_pair()

    def do_test(self):
        """Settings button: validates the key."""
        try:
            data = me()
        except ApiError as exc:
            actions.report_error(exc) if not exc.unauthorized else \
                xbmcgui.Dialog().ok(self.addon.getAddonInfo('name'), '%s[CR][I]%s[/I]' % (self.lang(30060), exc))
            return
        user = account_name(data)
        xbmcgui.Dialog().ok(self.addon.getAddonInfo('name'),
                            self.lang(30096) + ('[CR][B]%s[/B]' % user if user else ''))

    def do_sync(self):
        from .sync import run_sync
        run_sync(self.params.get('what', 'watched'))

    def do_compare(self):
        from .sync import run_compare
        run_compare(self.params.get('direction', 'send'), self.params.get('what', 'watched'))

    def do_receive(self):
        from .sync import run_receive
        run_receive(self.params.get('what', 'watched'))

    def do_noop(self):
        pass


def run(argv=None):
    Plugin(argv or sys.argv).run()
