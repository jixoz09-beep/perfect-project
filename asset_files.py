"""Load checked-in assets from disk so code and media can be updated separately."""
import base64
from pathlib import Path

import streamlit as st

ASSETS = Path(__file__).resolve().parent


def text(name):
    return (ASSETS / name).read_text(encoding="utf-8")


@st.cache_data(show_spinner=False, max_entries=4)
def _data_url(path, mime_type, revision):
    encoded = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def data_url(name, mime_type):
    path = ASSETS / name
    info = path.stat()
    if info.st_size > 256*1024:
        # Do not retain serialized copies of large binary assets in the data cache.
        return f'data:{mime_type};base64,' + base64.b64encode(path.read_bytes()).decode('ascii')
    return _data_url(str(path), mime_type, (info.st_size, info.st_mtime_ns))


# These media files are public, immutable repository assets. Browsers load them
# directly; Streamlit never base64-encodes or transmits the 12.5 MB films.
_OPENING_MEDIA = frozenset(("wide.mp4", "tall.mp4", "first.webp", "final.webp", "first-tall.webp", "final-tall.webp"))
_OPENING_REVISION = "168d26a628934133ee7976895bd0b4efd0c046c9"

def opening_media_url(name):
    if name not in _OPENING_MEDIA:
        raise ValueError("Unknown opening media")
    return f"https://raw.githubusercontent.com/jixoz09-beep/perfect-project/{_OPENING_REVISION}/{name}"
