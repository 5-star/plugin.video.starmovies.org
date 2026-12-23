# -*- coding: utf-8 -*-
"""The addon's windows with the fonts of the current skin.

A window of an addon can only use the fonts the current skin defines, and their names differ from skin to skin
(Estuary: font13, font30_title...; Arctic Zephyr: Small, Tiny, HeaderLabel...); only font13 is everywhere. So the
window templates (resources/skins/Default/1080i) carry @FONT_<ROLE>@ marks, and a copy with the skin's fonts closest
to each role's size is written to the addon's profile, rebuilt when the skin, its fonts or the addon change.
"""
import os
import re
import shutil
import xml.etree.ElementTree as ET

import xbmc
import xbmcaddon
import xbmcvfs

from .api import ADDON_ID, log

# role: (size at 1080 lines, bold)
ROLES = {
    'TITLE': (54, True),
    'BIG': (38, True),
    'BODY': (29, False),
    'BOLD': (29, True),
    'SMALL': (25, False),
    'TINY': (22, False),
}


def _skin_fonts():
    """[(name, size at 1080 lines, bold, filename, odd style)] of the default fontset of the current skin."""
    skin_dir = xbmcvfs.translatePath('special://skin/')
    try:
        root = ET.parse(os.path.join(skin_dir, 'addon.xml')).getroot()
    except (ET.ParseError, OSError):
        return [], ''
    folder, height = '', 1080
    for res in root.iter('res'):
        if not folder or res.get('default') == 'true':
            folder, height = res.get('folder', ''), int(res.get('height') or 1080)
    path = os.path.join(skin_dir, folder, 'Font.xml')
    if not os.path.exists(path):
        path = os.path.join(skin_dir, folder, 'font.xml')
    try:
        fonts_root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return [], path
    fontsets = fonts_root.findall('fontset')
    fontset = next((f for f in fontsets if (f.get('id') or '').lower() == 'default'), fontsets[0] if fontsets else None)
    found = []
    for font in (fontset.findall('font') if fontset is not None else []):
        name, size = (font.findtext('name') or '').strip(), font.findtext('size')
        if not name or not (size or '').strip().isdigit():
            continue
        filename = (font.findtext('filename') or '').strip()
        style = (font.findtext('style') or '').lower()
        bold = 'bold' in style or 'bold' in name.lower() or 'bold' in filename.lower() or '-bd' in filename.lower()
        odd = any(word in style for word in ('uppercase', 'lowercase', 'capitalize', 'italic'))
        found.append((name, int(size) * 1080.0 / height, bold, filename, odd))
    return found, path


def choose_fonts():
    """{role: font name}; font13 when the skin's fonts cannot be read."""
    fonts, _ = _skin_fonts()
    if not fonts:
        return dict((role, 'font13') for role in ROLES)
    # the skin's own text family: the file most fonts use (leaves out symbol / lyrics / clock fonts)
    counts = {}
    for _, _, bold, filename, _ in fonts:
        base = re.sub(r'(?i)[-_ ]?(bold|bd|regular|light|medium)?\.(ttf|otf)$', '', filename)
        counts[base] = counts.get(base, 0) + 1
    family = max(counts, key=counts.get)
    main = [f for f in fonts if f[3].lower().startswith(family.lower())] or fonts
    chosen = {}
    for role, (size, bold) in ROLES.items():
        def cost(font):
            # all capitals / italic fonts only when nothing else is close
            return abs(font[1] - size) + (0 if font[2] == bold else 6) + (10 if font[4] else 0)
        chosen[role] = min(main, key=cost)[0]
    return chosen


def windows_path():
    """The folder to give WindowXMLDialog: the templates with the fonts of the current skin, kept up to date."""
    addon = xbmcaddon.Addon(ADDON_ID)
    source = xbmcvfs.translatePath(addon.getAddonInfo('path'))
    target = os.path.join(xbmcvfs.translatePath(addon.getAddonInfo('profile')), 'windows')
    _, font_file = _skin_fonts()
    try:
        font_stamp = str(int(os.path.getmtime(font_file))) if font_file else ''
    except OSError:
        font_stamp = ''
    templates = 0
    for folder, _, names in os.walk(os.path.join(source, 'resources', 'skins')):
        for name in names:
            templates = max(templates, int(os.path.getmtime(os.path.join(folder, name))))
    stamp = '|'.join((addon.getAddonInfo('version'), xbmc.getSkinDir(), font_stamp, str(templates)))
    stamp_file = os.path.join(target, 'stamp.txt')
    try:
        with open(stamp_file, encoding='utf-8') as handle:
            if handle.read() == stamp:
                return target
    except OSError:
        pass

    fonts = choose_fonts()
    log('Fonts for %s: %s' % (xbmc.getSkinDir(), fonts), xbmc.LOGINFO)
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(os.path.join(source, 'resources', 'skins'), os.path.join(target, 'resources', 'skins'))
    xml_dir = os.path.join(target, 'resources', 'skins', 'Default', '1080i')
    for name in os.listdir(xml_dir):
        path = os.path.join(xml_dir, name)
        with open(path, encoding='utf-8') as handle:
            text = handle.read()
        for role, font in fonts.items():
            text = text.replace('@FONT_%s@' % role, font)
        # Kodi finds a window's own textures by name, but not its diffuse (mask) textures: those need the full path
        text = text.replace('@MEDIA@', os.path.join(target, 'resources', 'skins', 'Default', 'media').replace('\\', '/'))
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(text)
    with open(stamp_file, 'w', encoding='utf-8') as handle:
        handle.write(stamp)
    return target
