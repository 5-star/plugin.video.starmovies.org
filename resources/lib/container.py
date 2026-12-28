# -*- coding: utf-8 -*-
"""Reads the header of .mkv / .webm and .mp4 / .m4v files: what Kodi does not tell about a video (names and languages
of the tracks, format of the subtitles inside, HDR).

Only the header is read, a few dozen KB, never the video itself. The codec names are the ones of ffprobe.
parse(handle) takes any object with read(n) -> bytes, seek(position) and size; it raises ValueError when the file is not
one of these.
"""
import struct

CHUNK = 32 * 1024
MAX_ELEMENT = 4 * 1024 * 1024  # no element read whole is ever this big; a damaged file could say so
MAX_ELEMENTS = 5000

MKV_CODECS = {
    'V_MPEG4/ISO/AVC': 'h264', 'V_MPEGH/ISO/HEVC': 'hevc', 'V_AV1': 'av1', 'V_VP9': 'vp9', 'V_VP8': 'vp8', 'V_MPEG2': 'mpeg2video',
    'V_MPEG1': 'mpeg1video', 'V_MPEG4/ISO/ASP': 'mpeg4', 'V_MPEG4/ISO/SP': 'mpeg4', 'V_MS/VFW/FOURCC': None,
    'A_AC3': 'ac3', 'A_EAC3': 'eac3', 'A_DTS': 'dts', 'A_TRUEHD': 'truehd', 'A_MLP': 'mlp', 'A_FLAC': 'flac', 'A_OPUS': 'opus',
    'A_VORBIS': 'vorbis', 'A_MPEG/L3': 'mp3', 'A_MPEG/L2': 'mp2', 'A_PCM/INT/LIT': 'pcm_s16le', 'A_PCM/INT/BIG': 'pcm_s16be',
    'S_TEXT/UTF8': 'subrip', 'S_TEXT/ASCII': 'subrip', 'S_TEXT/ASS': 'ass', 'S_ASS': 'ass', 'S_TEXT/SSA': 'ass', 'S_SSA': 'ass',
    'S_TEXT/WEBVTT': 'webvtt', 'D_WEBVTT/SUBTITLES': 'webvtt', 'S_HDMV/PGS': 'hdmv_pgs_subtitle', 'S_VOBSUB': 'dvd_subtitle',
    'S_DVBSUB': 'dvb_subtitle', 'S_HDMV/TEXTST': 'hdmv_text_subtitle'}
MP4_CODECS = {
    'avc1': 'h264', 'avc3': 'h264', 'hvc1': 'hevc', 'hev1': 'hevc', 'dvh1': 'hevc', 'dvhe': 'hevc', 'av01': 'av1', 'vp09': 'vp9',
    'mp4v': 'mpeg4', 'mp4a': 'aac', 'ac-3': 'ac3', 'ec-3': 'eac3', 'dtsc': 'dts', 'dtsh': 'dts', 'dtsl': 'dts', 'dtse': 'dts',
    'fLaC': 'flac', 'Opus': 'opus', '.mp3': 'mp3', 'alac': 'alac', 'mlpa': 'truehd', 'tx3g': 'mov_text', 'wvtt': 'webvtt', 'stpp': 'ttml',
    'mp4s': 'dvd_subtitle', 'c608': 'eia_608'}
TRANSFER = {16: 'hdr10', 18: 'hlg'}  # ITU-T H.273
ACMOD = (2, 1, 2, 3, 3, 4, 4, 5)  # channels of Dolby Digital by audio coding mode


class Reader(object):
    """Small reads and jumps over the file, in chunks: each request over the network is expensive."""

    def __init__(self, handle):
        self.handle, self.size = handle, handle.size
        self.pos, self._start, self._data = 0, 0, b''

    def read(self, count):
        if count < 0 or count > MAX_ELEMENT:
            raise ValueError('element of %d bytes' % count)
        offset = self.pos - self._start
        if offset < 0 or offset + count > len(self._data):
            self.handle.seek(self.pos)
            self._start, self._data, offset = self.pos, bytes(self.handle.read(max(count, CHUNK))), 0
        found = self._data[offset:offset + count]
        if len(found) < count:
            raise ValueError('the file ends too soon')
        self.pos += count
        return found


def parse(handle):
    """{'container', 'duration' (seconds), 'video': {codec, width, height, hdr}, 'audio': [{codec, channels, language, name,
    default}], 'subtitles': [{codec, language, name, default, forced}]}"""
    reader = Reader(handle)
    head = reader.read(12)
    reader.pos = 0
    try:
        if head[:4] == b'\x1a\x45\xdf\xa3':
            return _matroska(reader)
        if head[4:8] in (b'ftyp', b'moov', b'mdat', b'free', b'skip', b'wide'):
            return _mp4(reader)
    except (struct.error, IndexError) as exc:
        raise ValueError(str(exc))
    raise ValueError('unknown container')


def _text(data):
    return data.split(b'\x00', 1)[0].decode('utf-8', 'replace').strip()


def _uint(data):
    return int.from_bytes(data, 'big')


# --------------------------------------------------------------------------
# Matroska
# --------------------------------------------------------------------------
def _vint(data, pos, keep_marker):
    first = data[pos]
    length = 1
    while length <= 8 and not first & (0x80 >> (length - 1)):
        length += 1
    if length > 8:
        raise ValueError('bad element')
    value = _uint(data[pos:pos + length])
    if len(data) < pos + length:
        raise ValueError('bad element')
    if not keep_marker:
        value &= (1 << (7 * length)) - 1
        if value == (1 << (7 * length)) - 1:
            value = -1  # unknown size
    return value, pos + length


def _header(reader):
    start = reader.pos
    data = reader.read(min(12, reader.size - start))
    ident, pos = _vint(data, 0, True)
    size, pos = _vint(data, pos, False)
    reader.pos = start + pos
    return ident, size


def _children(data):
    pos = 0
    while pos < len(data):
        ident, pos = _vint(data, pos, True)
        size, pos = _vint(data, pos, False)
        if size < 0:
            return
        yield ident, data[pos:pos + size]
        pos += size


def _float(data):
    return struct.unpack('>f' if len(data) == 4 else '>d', data)[0] if len(data) in (4, 8) else 0.0


def _matroska(reader):
    _ident, size = _header(reader)
    reader.pos += size
    ident, size = _header(reader)
    if ident != 0x18538067:
        raise ValueError('no segment')
    segment = reader.pos
    found, seek = {}, {}
    for _count in range(MAX_ELEMENTS):
        if reader.pos >= reader.size - 2 or len(found) == 2:
            break
        ident, size = _header(reader)
        if ident == 0x1F43B675 or size < 0:  # the video begins here
            break
        if ident == 0x114D9B74:
            for child, entry in _children(reader.read(size)):
                if child == 0x4DBB:
                    fields = dict(_children(entry))
                    seek[_uint(fields.get(0x53AB, b''))] = _uint(fields.get(0x53AC, b''))
        elif ident in (0x1549A966, 0x1654AE6B):
            found[ident] = reader.read(size)
        else:
            reader.pos += size
    for ident in (0x1549A966, 0x1654AE6B):  # after the video: where the index says
        if ident not in found and ident in seek:
            reader.pos = segment + seek[ident]
            real, size = _header(reader)
            if real == ident:
                found[ident] = reader.read(size)
    if 0x1654AE6B not in found:
        raise ValueError('no tracks')
    info = dict(_children(found.get(0x1549A966, b'')))
    scale = _uint(info.get(0x2AD7B1, b'')) or 1000000
    result = {'container': 'matroska', 'duration': int(round(_float(info.get(0x4489, b'')) * scale / 1e9)), 'video': None,
              'audio': [], 'subtitles': []}
    for ident, entry in _children(found[0x1654AE6B]):
        if ident == 0xAE:
            _matroska_track(entry, result)
    return result


def _matroska_track(entry, result):
    fields, dolby_vision = {}, False
    for ident, data in _children(entry):
        if ident == 0x41E4:  # block additions: the Dolby Vision configuration
            dolby_vision |= dict(_children(data)).get(0x41E7, b'')[-4:] in (b'dvcC', b'dvvC', b'dvwC')
        fields[ident] = data
    kind = _uint(fields.get(0x83, b''))
    codec_id = _text(fields.get(0x86, b''))
    codec = MKV_CODECS[codec_id] if codec_id in MKV_CODECS else ('aac' if codec_id.startswith('A_AAC') else codec_id.split('_', 1)[-1].lower()[:30])
    # without the element the language is English: the format says so
    language = _text(fields.get(0x22B59D, b'')) or _text(fields.get(0x22B59C, b'eng'))
    track = {'codec': codec, 'language': language, 'name': _text(fields.get(0x536E, b'')) or None, 'default': _uint(fields.get(0x88, b'\x01')) == 1}
    if kind == 1 and not result['video']:
        video = dict(_children(fields.get(0xE0, b'')))
        colour = dict(_children(video.get(0x55B0, b'')))
        result['video'] = {'codec': codec, 'width': _uint(video.get(0xB0, b'')), 'height': _uint(video.get(0xBA, b'')),
                           'hdr': 'dolbyvision' if dolby_vision else TRANSFER.get(_uint(colour.get(0x55BA, b'')))
                           or _hevc_hdr(codec, fields.get(0x63A2, b''))}
    elif kind == 2:
        audio = dict(_children(fields.get(0xE1, b'')))
        result['audio'].append(dict(track, channels=_uint(audio.get(0x9F, b'\x01'))))
    elif kind == 17:
        result['subtitles'].append(dict(track, forced=_uint(fields.get(0x55AA, b'\x00')) == 1))


# --------------------------------------------------------------------------
# MP4
# --------------------------------------------------------------------------
def _boxes(reader, end):
    """(type, end of the box), with the reader at its content; the caller may move the reader."""
    for _count in range(MAX_ELEMENTS):
        start = reader.pos
        if start + 8 > end:
            return
        size, kind = struct.unpack('>I4s', reader.read(8))
        if size == 1:
            size = _uint(reader.read(8))
        elif size == 0:
            size = end - start
        if size < 8 or start + size > end:
            return  # cut file
        yield kind, start + size
        reader.pos = start + size


def _mp4(reader):
    result = {'container': 'mp4', 'duration': 0, 'video': None, 'audio': [], 'subtitles': []}
    seen = False
    for kind, end in _boxes(reader, reader.size):
        if kind == b'moov':
            seen = True
            for inner, inner_end in _boxes(reader, end):
                if inner == b'mvhd':
                    result['duration'] = int(round(_mp4_time(reader.read(inner_end - reader.pos))[0]))
                elif inner == b'trak':
                    _mp4_track(reader, inner_end, result)
            break
    if not seen:
        raise ValueError('no moov')
    return result


def _mp4_time(data):
    """(duration in seconds, language) of a mvhd / mdhd."""
    if data[0] == 1:
        scale, duration = struct.unpack('>IQ', data[20:32])
        rest = data[32:34]
    else:
        scale, duration = struct.unpack('>II', data[12:20])
        rest = data[20:22]
    if duration in (0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
        duration = 0
    code = _uint(rest)
    language = ''.join(chr(((code >> shift) & 31) + 0x60) for shift in (10, 5, 0)) if code >= 0x400 else '' if code else 'eng'  # old QuickTime numbers
    return duration / float(scale) if scale else 0.0, language if language.isalpha() else ''


def _mp4_track(reader, end, result):
    track = {'language': '', 'name': None, 'default': False, 'handler': b'', 'entry': b''}

    def walk(limit):
        for kind, box_end in _boxes(reader, limit):
            if kind in (b'mdia', b'minf', b'stbl', b'udta'):
                walk(box_end)
            elif kind == b'tkhd':
                track['default'] = bool(reader.read(4)[3] & 1)
            elif kind == b'mdhd':
                track['language'] = _mp4_time(reader.read(box_end - reader.pos))[1]
            elif kind == b'hdlr':
                track['handler'] = track['handler'] or reader.read(12)[8:12]
            elif kind == b'name':
                track['name'] = _text(reader.read(min(box_end - reader.pos, 1000))) or None
            elif kind == b'stsd':
                track['entry'] = reader.read(min(box_end - reader.pos, 65536))[8:]
    walk(end)
    entry = track.pop('entry')
    handler = track.pop('handler')
    if len(entry) < 16:
        return
    size, fourcc = struct.unpack('>I4s', entry[:8])
    entry = entry[:size]
    fourcc = fourcc.decode('latin-1')
    track['codec'] = MP4_CODECS.get(fourcc)
    if handler == b'vide' and not result['video'] and fourcc not in ('jpeg', 'png ', 'mjpa'):
        inner = _entry_boxes(entry, 86)
        colr = inner.get(b'colr', b'')
        hdr = TRANSFER.get(_uint(colr[6:8])) if colr[:4] in (b'nclx', b'nclc') else None
        if fourcc in ('dvh1', 'dvhe') or b'dvcC' in inner or b'dvvC' in inner:
            hdr = 'dolbyvision'
        hdr = hdr or _hevc_hdr(track['codec'], inner.get(b'hvcC', b''))
        result['video'] = {'codec': track['codec'] or fourcc.strip().lower(), 'width': _uint(entry[32:34]), 'height': _uint(entry[34:36]), 'hdr': hdr}
    elif handler == b'soun':
        track['codec'] = track['codec'] or fourcc.strip().lower()
        track['channels'] = _uint(entry[24:26])
        _mp4_audio(track, _entry_boxes(entry, {0: 36, 1: 52}.get(_uint(entry[16:18]), 72)))
        result['audio'].append(track)
    elif track['codec'] and handler in (b'sbtl', b'subt', b'text', b'subp', b'clcp'):  # 'text' is also the chapters
        flags = _uint(entry[16:20]) if fourcc == 'tx3g' else 0
        result['subtitles'].append(dict(track, forced=flags & 0xC0000000 == 0xC0000000))


def _entry_boxes(entry, pos):
    found = {}
    while pos + 8 <= len(entry):
        size, kind = struct.unpack('>I4s', entry[pos:pos + 8])
        if size < 8:
            break
        found[kind] = entry[pos + 8:pos + size]
        pos += size
    return found


def _mp4_audio(track, inner):
    """The channels the sound really has: the common field says 2 for almost everything."""
    if len(inner.get(b'dac3', b'')) >= 3:
        bits = _uint(inner[b'dac3'][:3])
        track['channels'] = ACMOD[(bits >> 11) & 7] + ((bits >> 10) & 1)
    elif len(inner.get(b'dec3', b'')) >= 5:
        data = inner[b'dec3']
        bits = _uint(data[2:5])
        track['channels'] = ACMOD[(bits >> 9) & 7] + ((bits >> 8) & 1)
        if (bits >> 1) & 15 and len(data) >= 6:  # a dependent stream with more speakers
            places = _uint(data[4:6]) & 0x1FF
            track['channels'] += sum(n for bit, n in ((0x100, 0), (0x80, 1), (0x40, 2), (0x20, 2), (0x10, 2), (0x08, 2), (0x04, 1), (0x02, 1), (0x01, 2))
                                     if places & bit)
    elif b'esds' in inner:
        _esds(track, inner[b'esds'][4:])


def _esds(track, data):
    """MPEG-4 descriptors: 3 (stream) > 4 (kind of sound) > 5 (AAC configuration)."""
    pos = 0
    while pos + 2 <= len(data):
        tag, size, pos = data[pos], 0, pos + 1
        while pos < len(data):
            byte, pos = data[pos], pos + 1
            size = size << 7 | byte & 0x7F
            if not byte & 0x80:
                break
        if tag == 3:
            flags = data[pos + 2]
            pos += 3 + (2 if flags & 0x80 else 0) + (1 + data[pos + 3] if flags & 0x40 else 0) + (2 if flags & 0x20 else 0)
        elif tag == 4:
            track['codec'] = {0x69: 'mp3', 0x6B: 'mp3', 0xA5: 'ac3', 0xA6: 'eac3', 0xA9: 'dts'}.get(data[pos], track['codec'])
            pos += 13
        elif tag == 5:
            bits, count = _uint(data[pos:pos + size]), size * 8

            def take(number, at):
                return (bits >> (count - at - number)) & ((1 << number) - 1) if count >= at + number else 0
            at = 5 if take(5, 0) != 31 else 11
            at += 4 if take(4, at) != 15 else 28
            channels = take(4, at)
            if channels:
                track['channels'] = {7: 8}.get(channels, channels)
            return
        else:
            pos += size


# --------------------------------------------------------------------------
# HEVC configuration: HDR that only the video itself tells (ITU-T H.265, 7.3.2.2 and E.2.1)
# --------------------------------------------------------------------------
class Bits(object):

    def __init__(self, data):
        self.value, self.left = _uint(data), len(data) * 8

    def u(self, count):
        self.left -= count
        if self.left < 0:
            raise ValueError('the configuration ends too soon')
        return (self.value >> self.left) & ((1 << count) - 1)

    def ue(self):
        zeros = 0
        while not self.u(1):
            zeros += 1
            if zeros > 32:
                raise ValueError('bad number')
        return (1 << zeros) - 1 + (self.u(zeros) if zeros else 0)


def _hevc_hdr(codec, config):
    if codec != 'hevc' or len(config) < 23:
        return None
    try:
        pos = 23
        for _array in range(config[22]):
            kind, count = config[pos] & 0x3F, _uint(config[pos + 1:pos + 3])
            pos += 3
            for _unit in range(count):
                size = _uint(config[pos:pos + 2])
                if kind == 33:
                    return TRANSFER.get(_hevc_transfer(config[pos + 4:pos + 2 + size].replace(b'\x00\x00\x03', b'\x00\x00')))
                pos += 2 + size
    except (ValueError, IndexError):
        pass
    return None


def _hevc_transfer(data):
    bits = Bits(data)
    bits.u(4)
    layers = bits.u(3)
    bits.u(1 + 96)
    present = [(bits.u(1), bits.u(1)) for _i in range(layers)]
    if layers:
        bits.u(2 * (8 - layers))
    for profile, level in present:
        bits.u(88 * profile + 8 * level)
    bits.ue()
    if bits.ue() == 3:
        bits.u(1)
    bits.ue(), bits.ue()
    if bits.u(1):
        bits.ue(), bits.ue(), bits.ue(), bits.ue()
    bits.ue(), bits.ue()
    order_bits = bits.ue() + 4
    for _i in range(layers + 1 if bits.u(1) else 1):
        bits.ue(), bits.ue(), bits.ue()
    for _i in range(6):
        bits.ue()
    if bits.u(1) and bits.u(1):
        _hevc_scaling(bits)
    bits.u(2)
    if bits.u(1):
        bits.u(8), bits.ue(), bits.ue(), bits.u(1)
    sets = []
    for index in range(bits.ue()):
        if index and bits.u(1):
            bits.u(1), bits.ue()
            sets.append(sum(1 for _j in range(sets[-1] + 1) if bits.u(1) or bits.u(1)))
        else:
            sets.append(bits.ue() + bits.ue())
            for _j in range(sets[-1]):
                bits.ue(), bits.u(1)
    if bits.u(1):
        for _i in range(bits.ue()):
            bits.u(order_bits + 1)
    bits.u(2)
    if not bits.u(1):
        return 0
    if bits.u(1) and bits.u(8) == 255:
        bits.u(32)
    if bits.u(1):
        bits.u(1)
    if bits.u(1):
        bits.u(4)
        if bits.u(1):
            bits.u(8)
            return bits.u(8)
    return 0


def _hevc_scaling(bits):
    for size in range(4):
        for _matrix in range(0, 6, 3 if size == 3 else 1):
            if not bits.u(1):
                bits.ue()
                continue
            for _i in range(min(64, 1 << (4 + (size << 1))) + (1 if size > 1 else 0)):
                bits.ue()
