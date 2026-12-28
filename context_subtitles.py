# -*- coding: utf-8 -*-
"""Library context menu "StarMovies: Subtitles": say whether each subtitle of the video is in sync."""
import xbmc

from resources.lib import subtitles


def main():
    dbid = xbmc.getInfoLabel('ListItem.DBID')
    if dbid.isdigit():
        subtitles.dialog(xbmc.getInfoLabel('ListItem.DBTYPE'), int(dbid))


if __name__ == '__main__':
    main()
