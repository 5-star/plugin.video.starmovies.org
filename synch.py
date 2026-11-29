# -*- coding: utf-8 -*-
"""Settings buttons: RunScript(special://home/addons/plugin.video.starmovies.org/synch.py,<list>,<M|S>)"""
import sys

from resources.lib.sync import run_from_settings

if __name__ == '__main__' and len(sys.argv) > 2 and sys.argv[2] in ('M', 'S') \
        and sys.argv[1] in ('collection', 'rated', 'watched'):
    run_from_settings(sys.argv[1], sys.argv[2])
