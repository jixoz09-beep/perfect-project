"""Read-only catalogue for photos with confirmed identity and display rights."""
from __future__ import annotations

import base64
import gzip
import html
import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

REGISTRY_DIRECTORY = 'verified_vehicle_photos'
_MANIFEST = 'index.json.gz'
_PACK = re.compile(r'photos-[0-9]{3,5}\.zip\Z')
_DIGEST = re.compile(r'[0-9a-f]{64}\Z')
_MAX_IMAGE_BYTES = 220_000


@lru_cache(maxsize=2)
def _index(path, revision):
    with gzip.open(path, 'rt', encoding='utf-8') as manifest:
        index = json.load(manifest)
    if index.get('schema') != 1:
        return {}
    return index


def _read_index(root):
    directory = Path(root) / REGISTRY_DIRECTORY
    manifest = directory / _MANIFEST
    try:
        stat = manifest.stat()
        return directory, _index(manifest, (stat.st_mtime_ns, stat.st_size))
    except (OSError, EOFError, ValueError):
        return directory, {}


def _valid_url(url):
    try:
        parsed = urlsplit(url)
        return parsed.scheme == 'https' and bool(parsed.hostname) and not (parsed.username or parsed.password)
    except ValueError:
        return False


def render(st, root, record=None, *, research_id=None, detail=False):
    """Read one photo for the visible card, with no cache of image bytes."""
    directory, index = _read_index(root)
    if research_id is not None:
        digest = index.get('research', {}).get(research_id)
    elif record is not None and record.get('year') is not None:
        year = str(record['year'])
        digest = index.get('vehicles', {}).get(record.get('vehicle_id', '') + ':' + year)
        if not digest and record.get('av_group'):
            digest = index.get('groups', {}).get(record['av_group'] + ':' + year)
        if not digest:
            research = index.get('research', {})
            matches = {research[key] for key in record.get('photo_research_ids', {}).get(year, ())
                       if key in research}
            if len(matches) == 1:
                digest = next(iter(matches))
    else:
        return False

    photo = index.get('photos', {}).get(digest)
    if not photo or not _DIGEST.fullmatch(digest) or not _PACK.fullmatch(photo['pack']):
        return False
    if not all(_valid_url(photo[k]) for k in ('page', 'license_url')):
        return False
    try:
        with ZipFile(directory / photo['pack']) as archive:
            name = digest + '.webp'
            if archive.getinfo(name).file_size > _MAX_IMAGE_BYTES:
                return False
            data = base64.b64encode(archive.read(name)).decode('ascii')
    except (OSError, KeyError, BadZipFile):
        return False

    label = html.escape(photo['label'], quote=True)
    st.html(
        f'<img src="data:image/webp;base64,{data}" alt="{label}" '
        f'width="{int(photo["width"])}" height="{int(photo["height"])}" loading="lazy" decoding="async" '
        'style="display:block;width:100%;height:auto;object-fit:contain;border-radius:.35rem">'
    )
    credit = html.escape(photo['author'])
    licence = html.escape(photo['license'])
    page = html.escape(photo['page'], quote=True)
    licence_url = html.escape(photo['license_url'], quote=True)
    changes = ' · 크기 조정 및 WebP 변환' if detail else ''
    preview = ' · ' + label if photo.get('replica') else ''
    st.html(
        f'<small>{credit} · <a href="{page}" target="_blank" rel="noopener noreferrer">사진 원본</a>'
        f' · <a href="{licence_url}" target="_blank" rel="noopener noreferrer">{licence}</a>{changes}{preview}</small>'
    )
    return True
