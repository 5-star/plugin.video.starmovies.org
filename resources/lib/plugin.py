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

from . import actions, libindex, library_export, overlay
from .starapi import (ADDON_ID, ApiError, account_name, birthdays, episode_label, following_people, get_addon, has_key,
                      jsonrpc, library_menu, list_page, log, me, memory_lane, person_titles, to_int, valid_imdb)


# Every list of titles and people is declared as generic videos. Kodi keeps its "unwatched only" filter per
# content type, so 'movies' / 'tvshows' / 'actors' would share it with the library views.
VIDEO_CONTENT = 'videos'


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

    def finish(self, items, content='files', category=None, sort=False, succeeded=True, standard_sort=False):
        if category:
            xbmcplugin.setPluginCategory(self.handle, category)
        xbmcplugin.setContent(self.handle, content)
        xbmcplugin.addDirectoryItems(self.handle, items, len(items))
        if sort:  # Kodi's own "Sort by": the site's order first, then title, year and what the titles carry
            methods = ['UNSORTED', 'LABEL_IGNORE_THE', 'VIDEO_YEAR']
            if not standard_sort:  # the other ways only make sense when the whole list is on screen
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
        if exc.daily_limit:
            return [self.message_item('[B]%s[/B]' % self.lang(30452), str(exc), build_url(action='refresh'), 'DefaultIconError.png')]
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
        # what the site's home page shows for the day: birthdays and "Memory lane"
        head = xbmcgui.ListItem('[COLOR gray]- %s -[/COLOR]' % self.lang(30188).upper(), offscreen=True)
        head.setArt({'icon': self.icon('blank.png'), 'thumb': self.icon('blank.png'), 'fanart': self.fanart})
        head.setProperty('IsPlayable', 'false')
        items.append((build_url(action='noop'), head, False))
        for action, label, icon in (('birthdays', 30189, 'following.png'), ('memorylane', 30191, 'film.png')):
            entry = xbmcgui.ListItem(self.lang(label), offscreen=True)
            entry.setArt({'icon': self.icon(icon), 'thumb': self.icon(icon), 'fanart': self.fanart})
            items.append((build_url(action=action), entry, True))
        # the add-on's settings, last
        settings = xbmcgui.ListItem(self.lang(30084), offscreen=True)
        settings.setArt({'icon': 'DefaultAddonProgram.png', 'thumb': 'DefaultAddonProgram.png', 'fanart': self.fanart})
        settings.setProperty('IsPlayable', 'false')
        items.append((build_url(action='settings'), settings, False))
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

    def do_list(self):
        list_id = self.params.get('id')
        name = self.params.get('name', '')
        page = max(1, to_int(self.params.get('page'), 1))
        count = to_int(self.params.get('count'))
        pages = (count + 49) // 50 if count else 0
        try:
            entries, more = list_page(list_id, page)  # 50 titles per page, in the site's order
        except ApiError as exc:
            self.finish(self.error_items(exc), category=name)
            return
        if list_id in ('following', 'news'):  # newest first (this page): by release date, else by year
            people = [e for e in entries if e['kind'] != 'title']
            titles = sorted((e for e in entries if e['kind'] == 'title'),
                            key=lambda e: (e['release'] or ('%04d-00-00' % e['year'] if e['year'] else '')), reverse=True)
            entries = people + titles
        index = libindex.lookup([valid_imdb(e['id']) for e in entries if e['kind'] == 'title'])
        info = overlay.load() if list_id in ('following', 'news') else None  # rating and lists beside each title
        items = [self.person_item(e) if e['kind'] == 'person' else self.title_item(e, index, info) for e in entries]
        if more:
            label = self.lang(30097) % (page + 1, pages) if pages > page else self.lang(30087) % (page + 1)
            item = xbmcgui.ListItem('[B]%s[/B]' % label, offscreen=True)
            item.setArt({'icon': 'DefaultFolderBack.png', 'thumb': 'DefaultFolderBack.png', 'fanart': self.fanart})
            item.setProperty('SpecialSort', 'bottom')
            items.append((build_url(action='list', id=list_id, name=name, count=count, page=page + 1), item, True))
        if not entries:
            items = [self.message_item(self.lang(30088), '', build_url(action='refresh'))]
        category = name if page == 1 else '%s (%d/%s)' % (name, page, pages or '?')
        self.finish(items, content=VIDEO_CONTENT, category=category, sort=True, standard_sort=True)

    def title_item(self, entry, index, extra_info=None):
        """extra_info (following lists, people): {'ratings': {imdb: n}, 'lists': {imdb: [names]}} to show beside the title."""
        imdb = valid_imdb(entry['id'])
        series = entry['type'] == 'series'
        if extra_info is not None and not entry['rating']:
            entry['rating'] = extra_info['ratings'].get(imdb, 0)
        label = entry['title']
        if entry['date']:  # "watched" list; a TV show with its furthest episode watched
            label += '  [COLOR gray](%s)[/COLOR]' % ' · '.join(
                p for p in (entry['date'], episode_label(entry.get('season'), entry.get('episode'))) if p)
        elif entry.get('reason'):  # Memory lane: why it is there ("released 27 years ago"), as on the site
            label += '  [COLOR gray](%s)[/COLOR]' % entry['reason']
        elif entry['release'] or (extra_info is not None and entry['year']):  # "following" lists: the year
            label += '  [COLOR gray](%s)[/COLOR]' % (entry['year'] or entry['release'][:4])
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
            if kind == 'episode':
                tag.setMediaType(kind)
            if kind != 'tvshow' and path:
                url, folder = path, False
                item.setProperty('IsPlayable', 'true')
            else:
                url, folder = 'videodb://tvshows/titles/%d/' % dbid, True
        else:
            url, folder = build_url(action='title', imdb=imdb, title=entry['title'], type=entry['type'],
                                    watched=int(entry['watched']), year=entry['year'] or ''), False
            item.setProperty('IsPlayable', 'false')
            if imdb and not series and actions.umbrella_installed():
                menu.insert(0, (self.lang(30187), 'PlayMedia("%s")' % actions.umbrella_play(imdb, entry['title'], entry['year'])))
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
        return build_url(action='person', name=entry['title'], id=entry['id'], photo=entry['poster'] or ''), item, True

    def person_heading(self, person_id, name):
        """First line of the titles of a person: who it is, as not every skin shows the name of the list. Opens their page."""
        item = xbmcgui.ListItem('[B]%s[/B]' % name, offscreen=True)
        icon = self.params.get('photo') or 'DefaultActor.png'
        item.setArt({'icon': icon, 'thumb': icon, 'poster': icon, 'fanart': self.fanart})
        item.setProperty('SpecialSort', 'top')
        item.setProperty('IsPlayable', 'false')
        return build_url(action='info', person=person_id) if person_id.startswith('nm') else build_url(action='noop'), item, False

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
        self.finish(items, content=VIDEO_CONTENT, category=name)

    # -- the day, as on the site's home page -------------------------------------
    def day_heading(self, today_label, on_label, day):
        """'Birthdays today', or 'Birthdays on 25/12' for another day."""
        if not day or day == time.strftime('%Y-%m-%d'):
            return self.lang(today_label)
        return self.lang(on_label) % ('%s/%s' % (day[8:10], day[5:7]))

    def other_day_item(self, action):
        item = xbmcgui.ListItem('[B]%s[/B]' % self.lang(30197), offscreen=True)
        item.setArt({'icon': 'DefaultYear.png', 'thumb': 'DefaultYear.png', 'fanart': self.fanart})
        item.setProperty('IsPlayable', 'false')
        return build_url(action='pickday', target=action), item, False

    def do_pickday(self):
        """Asks for a day and opens the screen (birthdays / memory lane) for it."""
        text = xbmcgui.Dialog().numeric(1, self.lang(30197), time.strftime('%d/%m/%Y'))
        parts = [p for p in (text or '').replace(' ', '').split('/') if p]
        if len(parts) < 2 or not all(p.isdigit() for p in parts):
            return
        day = '%04d-%02d-%02d' % (int(time.strftime('%Y')), int(parts[1]), int(parts[0]))
        target = self.params.get('target') if self.params.get('target') in ('birthdays', 'memorylane') else 'birthdays'
        xbmc.executebuiltin('Container.Update(%s)' % build_url(action=target, date=day))

    def do_birthdays(self):
        """People born on this day (the site's "Birthdays today"); each opens their titles."""
        try:
            day, people = birthdays(self.params.get('date'))
        except ApiError as exc:
            self.finish(self.error_items(exc), category=self.lang(30189))
            return
        heading = self.day_heading(30189, 30190, day)
        items = [self.other_day_item('birthdays')]
        for person in people:
            url, item, folder = self.person_item(person)
            age = self.lang(30193 if person['alive'] else 30194) % person['age'] if person['age'] else ''
            # why they are there, beside the name as on the site: "turns 66"
            item.setLabel('%s%s%s' % (person['title'], '' if person['alive'] else ' †',
                                      '  [COLOR gray](%s)[/COLOR]' % age if age else ''))
            item.setLabel2(' · '.join(x for x in (age, person['subtitle']) if x))
            items.append((url, item, folder))
        if not people:
            items.append(self.message_item(self.lang(30198), '', build_url(action='noop')))
        self.finish(items, content=VIDEO_CONTENT, category=heading)

    def do_memorylane(self):
        """Titles released on this day N years ago, or awarded N years ago (the site's "Memory lane")."""
        try:
            day, entries = memory_lane(self.params.get('date'))
        except ApiError as exc:
            self.finish(self.error_items(exc), category=self.lang(30191))
            return
        heading = self.day_heading(30191, 30192, day)
        for entry in entries:  # beside the title, as the second line and in the plot
            entry['subtitle'] = entry['reason'] = (self.lang(30196) % (entry['years'], entry['award']) if entry['award']
                                                   else self.lang(30195) % entry['years'])
        index = libindex.lookup([valid_imdb(e['id']) for e in entries])
        items = [self.other_day_item('memorylane')] + [self.title_item(e, index) for e in entries]
        if not entries:
            items.append(self.message_item(self.lang(30198), '', build_url(action='noop')))
        self.finish(items, content=VIDEO_CONTENT, category=heading)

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
            index = libindex.lookup([valid_imdb(t['id']) for t in titles])
            items = [self.person_heading(person_id, name)] if name else []
            items += [self.title_item(t, index, info) for t in titles]
            self.finish(items, content=VIDEO_CONTENT, category=name, sort=True)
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
        elif name:
            items.insert(0, self.person_heading(person_id, name))
        self.finish(items, content=VIDEO_CONTENT, category=name, sort=True)

    # -- actions --------------------------------------------------------------
    def do_title(self):
        imdb = valid_imdb(self.params.get('imdb'))
        if not imdb:
            actions.notify(self.lang(30095), error=True)
            return
        if actions.title_menu(imdb, self.params.get('title', ''), self.params.get('type', 'movie'),
                              self.params.get('watched') == '1', year=to_int(self.params.get('year'))):
            xbmc.executebuiltin('Container.Refresh')

    def do_info(self):
        """The page of a title, asked for by another add-on (myKodi), or of a person. state: a property of the Home window that says
        'open' while the page is open and is cleared when it closes."""
        home, state = xbmcgui.Window(10000), self.params.get('state', '')
        try:
            if state:
                home.setProperty(state, 'open')
            imdb = valid_imdb(self.params.get('imdb'))
            person = self.params.get('person', '')
            if (imdb or person) and actions.ensure_key():
                from .info import windows
                windows.Navigator().run('title' if imdb else 'person', imdb or person)
        finally:
            if state:
                home.clearProperty(state)

    def _for_addon(self, work):
        """Something asked for by another add-on, without windows. state: as in do_info; the property <state>.answer gets
        what went wrong, or nothing."""
        home, state, answer = xbmcgui.Window(10000), self.params.get('state', ''), ''
        try:
            if state:
                home.setProperty(state, 'open')
            if has_key():
                work()
            else:
                answer = self.lang(30063)
        except ApiError as exc:
            answer = self.lang(30452) if exc.daily_limit else str(exc)
        except Exception as exc:  # the other add-on is waiting for an answer
            answer = repr(exc)
        finally:
            if answer:
                log('%s: %s' % (self.params.get('action'), answer), xbmc.LOGWARNING)
            if state:
                home.setProperty(state + '.answer', answer)
                home.clearProperty(state)

    def do_library_export(self):
        """The library of the site to a file, for myKodi to compare with Kodi."""
        self._for_addon(library_export.export)

    def do_library_set(self):
        """Put a title in the library of the site (keep=1) or take it out. kind: movies or shows."""
        self._for_addon(lambda: library_export.change(self.params.get('kind'), valid_imdb(self.params.get('imdb')),
                                                      self.params.get('keep') == '1'))

    def do_rate(self):
        imdb = valid_imdb(self.params.get('imdb'))
        if imdb and actions.rate_dialog(imdb, self.params.get('title', '')):
            xbmc.executebuiltin('Container.Refresh')

    def do_lists(self):
        imdb = valid_imdb(self.params.get('imdb'))
        if imdb and actions.lists_dialog(imdb, self.params.get('title', '')):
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

    def do_sendlibrary(self):
        """Settings button: sends the Kodi library (files, video, audio, subtitles)."""
        from .collection import run_send
        run_send()

    def do_noop(self):
        pass


def run(argv=None):
    Plugin(argv or sys.argv).run()
