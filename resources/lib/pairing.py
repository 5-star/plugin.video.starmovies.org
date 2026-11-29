# -*- coding: utf-8 -*-
"""Connect Kodi to a StarMovies account with a short code, instead of typing the long API key."""
import time

import xbmc
import xbmcaddon
import xbmcgui

from .starapi import ADDON_ID, ApiError, account_name, base_url, get_addon, me, pair_check, pair_start


def save_key(key):
    """Writes the key and reads it back from a fresh addon object, so it is really saved."""
    for _ in range(3):
        xbmcaddon.Addon(ADDON_ID).setSetting('api_key', key)
        if xbmcaddon.Addon(ADDON_ID).getSetting('api_key') == key:
            return True
        xbmc.sleep(300)
    return False


def run_pair():
    addon = get_addon()
    lang = addon.getLocalizedString
    name = addon.getAddonInfo('name')
    try:
        pairing = pair_start()
    except ApiError as exc:
        xbmcgui.Dialog().ok(name, '%s[CR][I]%s[/I]' % (lang(30062), exc))
        return
    if not pairing['device'] or not pairing['code']:
        xbmcgui.Dialog().ok(name, lang(30062))
        return
    url = pairing['url'] if pairing['url'].startswith('http') else base_url(addon).rstrip('/') + '/' + pairing['url'].lstrip('/')
    message = '%s[CR][B]%s[/B][CR][CR]%s' % (lang(30174) % url, pairing['code'], lang(30178))
    progress = xbmcgui.DialogProgress()
    progress.create(lang(30172), message)
    started = time.time()
    status, key = 'pending', ''
    try:
        while time.time() - started < pairing['expires']:
            if progress.iscanceled():
                return
            remaining = max(0, int(pairing['expires'] - (time.time() - started)))
            progress.update(int(remaining * 100 / pairing['expires']), '%s[CR]%d:%02d' % (message, remaining // 60, remaining % 60))
            for _ in range(pairing['interval'] * 4):  # keep the dialog responsive between requests
                if progress.iscanceled():
                    return
                time.sleep(0.25)
            try:
                status, key = pair_check(pairing['device'])
            except ApiError:
                continue  # a network hiccup: try again
            if status != 'pending':
                break
    finally:
        progress.close()
    if status == 'approved' and key:
        save_key(key)
        try:
            user = account_name(me())
        except ApiError:
            user = ''
        xbmcgui.Dialog().ok(name, lang(30096) + ('[CR][B]%s[/B]' % user if user else ''))
        xbmc.executebuiltin('Addon.OpenSettings(%s)' % ADDON_ID)  # back to the settings, now showing the saved key
    else:
        xbmcgui.Dialog().ok(name, lang(30175))
