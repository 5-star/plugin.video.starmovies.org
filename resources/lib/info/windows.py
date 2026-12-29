# -*- coding: utf-8 -*-
"""The title and person windows, and the navigation between them.

A title opens its people (cast and crew); a person opens their titles. Back returns to the previous window,
Esc / Home closes them all. The data of each title / person is fetched once per use of the addon.
"""
import datetime
import threading

import xbmc
import xbmcaddon
import xbmcgui

from . import api, library, skin

ADDON = xbmcaddon.Addon(api.ADDON_ID)
ACTION_MOVE_LEFT = 1
ACTION_MOVE_RIGHT = 2
ACTION_PREVIOUS_MENU = 10
ACTION_NAV_BACK = 92
ACTION_STOP = 13
LIGHTBOX_BUTTON = 900
YOUTUBE_ID = 'plugin.video.youtube'
CLOSE_ALL = (ACTION_PREVIOUS_MENU, ACTION_STOP)
MAX_DEPTH = 40

IMDB_YELLOW = 'FFF5C518'
LIBRARY_GREEN = 'FF43A047'


# TMDb size of the small portrait pictures (cast, crew, posters, filmography: 160x240 at most on screen): w185 is
# 185x278, a third of the bytes of w342, so a page with hundreds of people fills in sooner
THUMB = 'w185'


def L(string_id):
    return ADDON.getLocalizedString(string_id)


def color(text, value):
    return '[COLOR %s]%s[/COLOR]' % (value, text)


def grey(text):
    return color(text, 'FFA8A8A8')


def notify(message, error=False):
    xbmcgui.Dialog().notification('Star Movies', message,
                                  xbmcgui.NOTIFICATION_ERROR if error else xbmcgui.NOTIFICATION_INFO, 5000)


class Busy(object):

    def __enter__(self):
        xbmc.executebuiltin('ActivateWindow(busydialognocancel)')

    def __exit__(self, *args):
        xbmc.executebuiltin('Dialog.Close(busydialognocancel)')


# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------
JOBS = {  # IMDb job -> string id
    'actor': 30440, 'actress': 30441, 'director': 30442, 'writer': 30443, 'producer': 30444, 'composer': 30445,
    'cinematographer': 30446, 'editor': 30447, 'production_designer': 30448, 'casting_director': 30449,
    'self': 30450, 'archive_footage': 30451, 'archive_sound': 30451,
}
ACTING = ('actor', 'actress', 'self', 'archive_footage', 'archive_sound')
VIDEO_TYPES = {  # TMDb video type -> string id
    'trailer': 30460, 'teaser': 30461, 'clip': 30462, 'featurette': 30463, 'behind the scenes': 30464,
    'bloopers': 30465, 'opening credits': 30466,
}


def job_name(job):
    job = (job or '').strip().lower()
    return L(JOBS[job]) if job in JOBS else job.replace('_', ' ').capitalize()


def runtime_text(minutes):
    minutes = api_int(minutes)
    if minutes <= 0:
        return ''
    return '%dh %02dm' % (minutes // 60, minutes % 60) if minutes >= 60 else '%dm' % minutes


def api_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def votes_text(value):
    votes = api_int(value)
    if votes >= 1000000:
        return '%.1fM' % (votes / 1000000.0)
    if votes >= 1000:
        return '%dk' % round(votes / 1000.0)
    return str(votes) if votes else ''


def date_text(iso):
    try:
        return datetime.datetime.strptime(iso, '%Y-%m-%d').strftime(xbmc.getRegion('dateshort'))
    except (TypeError, ValueError):
        return iso or ''


def age(birth_iso, birth_year, end_iso=None, end_year=None):
    """Age in years at end (today when None); by the year alone when the dates are not known."""
    try:
        birth = datetime.datetime.strptime(birth_iso, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        birth = None
    try:
        end = datetime.datetime.strptime(end_iso, '%Y-%m-%d').date() if end_iso else None
    except ValueError:
        end = None
    if birth and (end or not end_year):
        end = end or datetime.date.today()
        return end.year - birth.year - ((end.month, end.day) < (birth.month, birth.day))
    start = birth.year if birth else api_int(birth_year)
    stop = end.year if end else (api_int(end_year) or datetime.date.today().year)
    return stop - start if start else 0


# --------------------------------------------------------------------------
# Windows
# --------------------------------------------------------------------------
def unique_urls(urls):
    """The urls without repeats (the same TMDb file in another size counts as a repeat), in order."""
    out, seen = [], set()
    for url in urls:
        name = url.rsplit('/', 1)[-1] if url else ''
        if name and name not in seen:
            seen.add(name)
            out.append(url)
    return out


def picture_items(urls, thumb_size):
    items = []
    for index, url in enumerate(urls):
        item = xbmcgui.ListItem(offscreen=True)
        item.setArt({'thumb': api.bigger(url, thumb_size)})
        item.setProperty('index', str(index))
        items.append(item)
    return items


class _Window(xbmcgui.WindowXMLDialog):
    """Base of the two windows: back / close all, and the lightbox (one picture over everything)."""

    def __init__(self, *args, **kwargs):
        super(_Window, self).__init__(*args)
        self.result = None  # None = back, 'close' = close all, ('title'|'person', id, fanart) = open, ('play', key)
        self.lightbox = None  # (urls, index, control id to give the focus back to)

    def open_lightbox(self, urls, index, back_to):
        if urls:
            self.lightbox = (urls, max(0, min(index, len(urls) - 1)), back_to)
            self._show_lightbox()
            self.setFocusId(LIGHTBOX_BUTTON)

    def _show_lightbox(self):
        urls, index, _ = self.lightbox
        self.setProperty('lightbox', urls[index])
        self.setProperty('lightboxcount', '%d / %d' % (index + 1, len(urls)) if len(urls) > 1 else '')
        self.setProperty('lightboxmulti', 'true' if len(urls) > 1 else '')

    def _move_lightbox(self, step):
        urls, index, back_to = self.lightbox
        self.lightbox = (urls, (index + step) % len(urls), back_to)
        self._show_lightbox()

    def close_lightbox(self):
        _, index, back_to = self.lightbox
        self.lightbox = None
        self.clearProperty('lightbox')
        if back_to != 30:  # a list follows the picture that was last shown
            try:
                self.getControl(back_to).selectItem(index)
            except (RuntimeError, TypeError, AttributeError):
                pass
        self.setFocusId(back_to)

    def onAction(self, action):
        if self.lightbox:
            if action.getId() == ACTION_MOVE_LEFT:
                self._move_lightbox(-1)
            elif action.getId() == ACTION_MOVE_RIGHT:
                self._move_lightbox(1)
            elif action.getId() in CLOSE_ALL or action.getId() == ACTION_NAV_BACK:
                self.close_lightbox()
            return
        if action.getId() in CLOSE_ALL:
            self.result = 'close'
            self.close()
        elif action.getId() == ACTION_NAV_BACK:
            self.result = None
            self.close()


class TitleWindow(_Window):

    def __init__(self, *args, **kwargs):
        super(TitleWindow, self).__init__(*args)
        self.data = kwargs['data']
        self.lib = kwargs['lib']
        self.fallback_art = kwargs.get('art') or {}
        self.directors = []
        self.backdrops = []
        self.posters = []

    def onInit(self):
        data, lib = self.data, self.lib
        art = dict(self.fallback_art)
        if lib:
            art.update(dict((k, v) for k, v in lib.art.items() if v))
        series = data.get('type') == 'series'

        self.setProperty('title', data.get('title') or '')
        meta = [str(data['year']) if data.get('year') else '', L(30411) if series else L(30410)]
        if series and api_int(data.get('seasons')):
            meta.append(L(30412).format(api_int(data['seasons'])))
        meta += [runtime_text(data.get('runtime')), ' / '.join(data.get('genres') or []), data.get('country') or '']
        original = data.get('originalTitle') or ''
        if original and original != data.get('title'):
            meta.append(original)
        self.setProperty('meta', '  •  '.join(m for m in meta if m))
        self.setProperty('tagline', data.get('tagline') or '')

        ratings = []
        if data.get('avgRating'):
            votes = votes_text(data.get('numVotes'))
            ratings.append('%s %s%s' % (color('IMDb', IMDB_YELLOW), data['avgRating'], grey(' (%s)' % votes) if votes else ''))
        if api_int(data.get('rating')):
            ratings.append('%s %d' % (color(L(30420), IMDB_YELLOW), api_int(data['rating'])))
        if data.get('watched'):
            ratings.append(color(('%s %s' % (L(30419), date_text(data.get('watchedDate')))).strip(), 'FF64B5F6'))
        if lib:
            ratings.append(color(L(30418), LIBRARY_GREEN))
        lists = (['StarMovies: ' + L(30139)] if data.get('inLibrary') else []) + (data.get('lists') or [])
        if lists:
            ratings.append(grey(', '.join(lists)))
        self.setProperty('ratings', '     '.join(ratings))

        def names(key):
            return ', '.join(p.get('name') or '' for p in data.get(key) or [])
        writers = names('writers')
        self.setProperty('writers', '%s  %s' % (grey(L(30415)), writers) if writers else '')
        self.setProperty('plot', data.get('overview') or '')
        self.setProperty('poster', api.bigger(data.get('poster'), 'w500') or art.get('poster', ''))
        self.setProperty('fanart', api.bigger(data.get('backdrop'), 'w1280') or art.get('fanart', ''))
        if lib:
            self.setProperty('playlabel', L(30417) if lib.kind == 'tvshow' else L(30416))

        # the director, highlighted below the plot (button 11 opens them)
        self.directors = [p for p in data.get('directors') or [] if p.get('id')]
        if self.directors:
            self.setProperty('directorlabel', L(30414))
            self.setProperty('director', names('directors'))
            self.setProperty('directorphoto', api.bigger(self.directors[0].get('photo'), THUMB))

        # two carousels: the cast (with the character) and the crew (one card per person, with all their jobs)
        cast = data.get('cast') or []
        acting, seen = [], set()
        for person in cast:
            if (person.get('job') or '').lower() in ACTING and person.get('id') and person['id'] not in seen:
                seen.add(person['id'])
                acting.append((person, person.get('characters') or job_name(person.get('job'))))
        crew, jobs = [], {}
        for person in ([dict(p, job=p.get('job') or 'director') for p in data.get('directors') or []]
                       + [dict(p, job=p.get('job') or 'writer') for p in data.get('writers') or []]
                       + [p for p in cast if (p.get('job') or '').lower() not in ACTING]):
            if not person.get('id'):
                continue
            if person['id'] not in jobs:
                jobs[person['id']] = []
                crew.append((person, jobs[person['id']]))
            name = job_name(person.get('job'))
            if name not in jobs[person['id']]:
                jobs[person['id']].append(name)

        def cards(people):
            items = []
            for person, label2 in people:
                item = xbmcgui.ListItem(person.get('name') or '?', label2 if isinstance(label2, str) else ', '.join(label2),
                                        offscreen=True)
                item.setArt({'thumb': api.bigger(person.get('photo'), THUMB)})
                item.setProperty('id', person['id'])
                items.append(item)
            return items
        # videos (YouTube), fanart and posters from TMDb
        videos = []
        for video in data.get('videos') or []:
            if not video.get('key'):
                continue
            kind = (video.get('type') or '').strip()
            item = xbmcgui.ListItem(video.get('name') or kind or '?',
                                    L(VIDEO_TYPES[kind.lower()]) if kind.lower() in VIDEO_TYPES else kind, offscreen=True)
            item.setArt({'thumb': 'https://i.ytimg.com/vi/%s/mqdefault.jpg' % video['key']})
            item.setProperty('key', video['key'])
            videos.append(item)
        self.backdrops = unique_urls([api.absolute(u) for u in data.get('backdrops') or []]
                                     or [self.getProperty('fanart')])
        self.posters = unique_urls([api.absolute(u) for u in data.get('posters') or []])

        rows = [
            (100, 30413, cards(acting)),
            (200, 30433, cards(crew)),
            (500, 30434, videos),
            (600, 30435, picture_items(self.backdrops, 'w300')),
            (700, 30436, picture_items(self.posters, THUMB)),
        ]
        shown = []
        for control_id, label, items in rows:
            header = {100: 'castheader', 200: 'crewheader', 500: 'videosheader', 600: 'fanartheader',
                      700: 'postersheader'}[control_id]
            self.setProperty(header, '%s  %s' % (L(label), grey(str(len(items)))) if items else '')
            control = self.getControl(control_id)
            control.reset()
            control.addItems(items)
            if items:
                shown.append(control)

        # up / down between the visible carousels; up from the first one to the director (or the play button)
        above = self.getControl(11) if self.directors else self.getControl(10) if lib else None
        for index, control in enumerate(shown):
            if index:
                control.controlUp(shown[index - 1])
            elif above is not None:
                control.controlUp(above)
            if index + 1 < len(shown):
                control.controlDown(shown[index + 1])
        if shown:
            for button in (10, 11):
                self.getControl(button).controlDown(shown[0])
        self.setFocusId(shown[0].getId() if shown else 11 if self.directors else 10)

    def open_person(self, people_id):
        self.result = ('person', people_id, self.getProperty('fanart'))
        self.close()

    def onClick(self, control_id):
        if control_id == 10 and self.lib:
            library.play(self.lib)
            self.result = 'close'
            self.close()
        elif control_id == 11 and self.directors:
            chosen = 0
            if len(self.directors) > 1:
                chosen = xbmcgui.Dialog().select(L(30414), [p.get('name') or '?' for p in self.directors])
            if chosen >= 0:
                self.open_person(self.directors[chosen]['id'])
        elif control_id in (100, 200):
            item = self.getControl(control_id).getSelectedItem()
            if item:
                self.open_person(item.getProperty('id'))
        elif control_id == 500:
            item = self.getControl(500).getSelectedItem()
            if item:
                self.result = ('play', item.getProperty('key'))
                self.close()
        elif control_id in (600, 700):
            item = self.getControl(control_id).getSelectedItem()
            if item:
                urls = self.backdrops if control_id == 600 else [api.bigger(u, 'w780') for u in self.posters]
                self.open_lightbox(urls, api_int(item.getProperty('index')), control_id)
        elif control_id == LIGHTBOX_BUTTON and self.lightbox:
            self._move_lightbox(1)


class PersonWindow(_Window):

    def __init__(self, *args, **kwargs):
        super(PersonWindow, self).__init__(*args)
        self.data = kwargs['data']
        self.titles = kwargs['titles']
        self.fanart = kwargs.get('fanart') or ''
        self.tab = 'films'

    def onInit(self):
        data = self.data
        self.setProperty('name', data.get('name') or '')
        self.setProperty('professions', '  •  '.join(job_name(p) for p in data.get('professions') or []))

        born = date_text(data.get('birthDate')) or (str(data['birthYear']) if data.get('birthYear') else '')
        dead = data.get('deathDate') or data.get('deathYear')
        if born:
            years = age(data.get('birthDate'), data.get('birthYear'), data.get('deathDate'), data.get('deathYear'))
            text = '%s  %s' % (grey(L(30424)), born)
            if years and not dead:
                text += grey('  (%s)' % L(30426).format(years))
            if data.get('birthplace'):
                text += grey('  •  ') + data['birthplace']
            self.setProperty('born', text)
        elif data.get('birthplace'):
            self.setProperty('born', '%s  %s' % (grey(L(30424)), data['birthplace']))
        if dead:
            died = date_text(data.get('deathDate')) or str(data.get('deathYear'))
            years = age(data.get('birthDate'), data.get('birthYear'), data.get('deathDate'), data.get('deathYear'))
            self.setProperty('died', '%s  %s%s' % (grey(L(30425)), died, grey('  (%s)' % L(30426).format(years)) if years else ''))

        career = []
        if data.get('firstYear'):  # years of the first and last title, not of birth and death: say so
            career.append('%s %s–%s' % (grey(L(30438)), data['firstYear'], data.get('lastYear') or ''))
        if data.get('avgRating'):
            career.append('%s %s' % (color('IMDb', IMDB_YELLOW), data['avgRating']))
        if data.get('following'):
            career.append(color(L(30429), 'FF64B5F6'))
        if api_int(data.get('rating')):
            career.append('%s %d' % (color(L(30420), IMDB_YELLOW), api_int(data['rating'])))
        self.setProperty('career', '     '.join(career))
        self.setProperty('biography', data.get('biography') or grey(L(30430)))
        self.setProperty('fanart', self.fanart)
        self.setProperty('librarybadge', L(30418))

        photos = unique_urls([api.bigger(data.get('photo'), 'h632')] + [api.absolute(u) for u in data.get('photos') or []])
        self.photos = photos
        self.photo_index = 0  # the photo shown big (the button over it opens the lightbox there)
        self.setProperty('photo', photos[0] if photos else '')
        self.getControl(300).reset()
        self.getControl(300).addItems(picture_items(photos, 'w185'))

        self.in_library = sum(1 for t in self.titles if t['lib'])
        self.setProperty('tab21', '%s  %d' % (L(30421), len(self.titles)))
        self.setProperty('tab22', '%s  %d' % (L(30418), self.in_library))
        self.setProperty('tab23', '%s  %d' % (L(30423), len(photos)) if len(photos) > 1 else '')
        self.show_tab(self.tab)

    def show_tab(self, tab):
        switching = (tab == 'photos') != (self.tab == 'photos')
        self.tab = tab
        self.setProperty('tab', tab)
        # down from the tabs goes to the list on show (a grouplist would send every tab to the filmography)
        target = self.getControl(300 if tab == 'photos' else 400)
        for button in (21, 22, 23):
            self.getControl(button).controlDown(target)
        if switching:  # the list becomes visible on the next frame: only then can it take the focus
            xbmc.sleep(120)
        for control_id, name in ((21, 'films'), (22, 'library'), (23, 'photos')):
            self.setProperty('tab%dcolor' % control_id, 'FF2E7D32' if name == tab else '40FFFFFF')
        self.setProperty('empty', '')
        if tab == 'photos':
            self.setFocusId(300)
            return
        titles = [t for t in self.titles if t['lib']] if tab == 'library' else self.titles
        items = []
        for t in titles:
            year = str(t['year']) if t.get('year') else ''
            roles = ', '.join(job_name(r) for r in t.get('roles') or [])
            label2 = '  •  '.join(x for x in (year, roles) if x)
            if t.get('watched'):
                label2 = color('• ', 'FF64B5F6') + label2  # watched
            item = xbmcgui.ListItem(t.get('title') or '?', label2, offscreen=True)
            item.setArt({'thumb': api.bigger(t.get('poster'), THUMB) or (t['lib'].art.get('poster', '') if t['lib'] else '')})
            item.setProperty('id', t.get('id') or '')
            item.setProperty('library', 'true' if t['lib'] else 'false')
            item.setProperty('tint', 'FFFFFFFF' if t['lib'] else 'FF8C8C8C')
            items.append(item)
        control = self.getControl(400)
        control.reset()
        control.addItems(items)
        if items:
            self.setFocusId(400)
        else:
            self.setProperty('empty', L(30431) if tab == 'library' else L(30432))
            self.setFocusId(20)

    def onClick(self, control_id):
        if control_id in (21, 22, 23):
            self.show_tab({21: 'films', 22: 'library', 23: 'photos'}[control_id])
        elif control_id == 400:
            item = self.getControl(400).getSelectedItem()
            if item and api.valid_imdb(item.getProperty('id')):
                self.result = ('title', item.getProperty('id'), None)
                self.close()
        elif control_id == 30:
            self.open_lightbox([api.bigger(u, 'original') for u in self.photos], self.photo_index, 30)
        elif control_id == 300:
            item = self.getControl(300).getSelectedItem()
            if item:
                self.open_lightbox([api.bigger(u, 'original') for u in self.photos],
                                   api_int(item.getProperty('index')), 300)
        elif control_id == LIGHTBOX_BUTTON and self.lightbox:
            self._move_lightbox(1)

    def onAction(self, action):
        if self.lightbox or action.getId() in CLOSE_ALL or action.getId() == ACTION_NAV_BACK:
            super(PersonWindow, self).onAction(action)
        elif self.getFocusId() == 300:  # the focused photo is the big one
            item = self.getControl(300).getSelectedItem()
            if item:
                self.photo_index = api_int(item.getProperty('index'))
                self.setProperty('photo', self.photos[self.photo_index])


# --------------------------------------------------------------------------
# Navigation
# --------------------------------------------------------------------------
class _Call(threading.Thread):
    """Runs a function in the background; result() waits for it and returns its value (or raises its error)."""

    def __init__(self, function, *args):
        super(_Call, self).__init__()
        self.daemon = True
        self._function, self._args, self._value, self._error = function, args, None, None
        self.start()

    def run(self):
        try:
            self._value = self._function(*self._args)
        except Exception as exc:  # handed to the caller
            self._error = exc

    def result(self):
        self.join()
        if self._error is not None:
            raise self._error
        return self._value


class Navigator(object):

    def __init__(self):
        self.path = skin.windows_path()
        self.cache = {}

    def _fetch(self, kind, ident):
        key = (kind, ident)
        if key not in self.cache:
            with Busy():
                if kind == 'title':
                    self.cache[key] = (api.title(ident), library.lookup(ident))
                else:
                    # the person and their titles at the same time: two requests, one wait
                    worker = _Call(api.person_titles, ident)
                    data = api.person(ident)
                    titles = [dict(t) for t in worker.result()]
                    found = library.lookup_many([t.get('id') for t in titles])
                    for t in titles:
                        t['lib'] = found.get(t.get('id'))
                    self.cache[key] = (data, titles)
        return self.cache[key]

    def _open(self, kind, ident, extra):
        try:
            first, second = self._fetch(kind, ident)
        except api.ApiError as exc:
            if exc.unauthorized:
                notify(L(30401), error=True)
            elif exc.status == 429:
                notify(L(30452), error=True)
            elif exc.status == 404:
                notify(L(30402) if kind == 'title' else L(30403), error=True)
            else:
                notify(L(30405).format(exc), error=True)
            return None
        if kind == 'title':
            window = TitleWindow('script-starmovies-title.xml', self.path, 'Default', '1080i',
                                 data=first, lib=second, art=extra if isinstance(extra, dict) else None)
        else:
            window = PersonWindow('script-starmovies-person.xml', self.path, 'Default', '1080i',
                                  data=first, titles=second, fanart=extra or '')
        window.doModal()
        result = window.result
        del window
        return result

    @staticmethod
    def play_video(key):
        """Plays a YouTube video with the YouTube add-on and waits for it to end (the window then comes back)."""
        if not xbmc.getCondVisibility('System.HasAddon(%s)' % YOUTUBE_ID):
            notify(L(30437), error=True)
            return True
        player, monitor = xbmc.Player(), xbmc.Monitor()
        player.play('plugin://%s/play/?video_id=%s' % (YOUTUBE_ID, key))
        for _ in range(60):  # up to 30 s for it to start
            if player.isPlaying() or monitor.waitForAbort(0.5):
                break
        while player.isPlaying() and not monitor.abortRequested():
            monitor.waitForAbort(0.5)
        return not monitor.abortRequested()

    def run(self, kind, ident, extra=None):
        stack = [(kind, ident, extra)]
        while stack:
            result = self._open(*stack[-1])
            if result == 'close':
                break
            if isinstance(result, tuple) and result[0] == 'play':
                if not self.play_video(result[1]):
                    break
                continue
            if result is None:
                stack.pop()
            elif len(stack) < MAX_DEPTH:
                stack.append(result)
