# -*- coding: utf-8 -*-
"""The imdb ids that were chosen here for titles of the Kodi library without one, by path. It is done in myKodi now, which
writes the id in Kodi; what was chosen before is still respected.
"""
import os

from . import subtitles

CHOICES_FILE = 'library_matches.json'


# --------------------------------------------------------------------------
# Choices: 'kind|path' -> {'id': chosen imdb id, '' = leave it out; 'was': the id Kodi had then}
# --------------------------------------------------------------------------
def _path():
    return os.path.join(subtitles.profile_folder(), CHOICES_FILE)


def load():
    return subtitles.read_json(_path())


def _choice(choices, kind, path, imdb):
    """The choice, unless Kodi has got another id since (the title was scraped again): then Kodi knows better."""
    choice = choices.get('%s|%s' % (kind, path))
    return choice if choice and (imdb or '') in ('', choice['was'], choice['id']) else None


def chosen(choices, kind, path, imdb):
    choice = _choice(choices, kind, path, imdb)
    return choice['id'] if choice and choice['id'] else imdb


def pending(lines, choices):
    """The unmatched titles the user has not decided to leave out."""
    return [line for line in lines if not _left_out(line, choices)]


def _left_out(line, choices):
    choice = _choice(choices, line['kind'], line['path'], line['imdb'])
    return bool(choice) and not choice['id']
