"""Read-only catalogue for photos with confirmed identity and display rights."""
from __future__ import annotations

import gzip
from base64 import b64encode
import hashlib
import html
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

REGISTRY_DIRECTORY = 'verified_vehicle_photos'
_MANIFEST = 'index.json.gz'
_PACK = re.compile(r'photos-[0-9]{3,5}\.zip\Z')
_DIGEST = re.compile(r'[0-9a-f]{64}\Z')
_MAX_IMAGE_BYTES = 220_000


@lru_cache(maxsize=1)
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


def _read_photo(directory, pack, digest):
    name = digest + '.webp'
    with ZipFile(directory / pack) as archive:
        if archive.getinfo(name).file_size > _MAX_IMAGE_BYTES:
            return None
        data = archive.read(name)
    if hashlib.sha256(data).hexdigest() != digest:
        return None
    return data


def _static_photo(directory, pack, digest):
    root = directory.parent
    target = root / 'static' / 'vehicle-photos' / (digest + '.webp')
    if not target.is_file():
        data = _read_photo(directory, pack, digest)
        if data is None:
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        scratch = root / '.autoverse-runtime'
        scratch.mkdir(exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(dir=scratch, delete=False) as output:
                temporary = Path(output.name)
                output.write(data)
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return 'app/static/vehicle-photos/' + target.name


def render(st, root, record=None, *, research_id=None, detail=False):
    """Serve verified WebP files separately from the card markup."""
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
    source = None
    data = None
    try:
        if st.get_option('server.enableStaticServing'):
            try:
                source = _static_photo(directory, photo['pack'], digest)
            except OSError:
                # Local deployments may mount the checkout read-only.
                pass
        if source is None:
            # A static-serving failure must not hide a verified list thumbnail.
            # Only this card's bounded, compressed WebP is read; no decoded
            # image or Streamlit media-manager entry is retained for the list.
            data = _read_photo(directory, photo['pack'], digest)
            if data is None:
                return False
            if not detail:
                source = 'data:image/webp;base64,' + b64encode(data).decode('ascii')
                data = None
    except (OSError, KeyError, BadZipFile):
        return False

    label = html.escape(photo['label'], quote=True)
    if source is None:
        st.image(data, width='stretch')
    else:
        st.html(
            f'<img src="{source}" alt="{label}" '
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
