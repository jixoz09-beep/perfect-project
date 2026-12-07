"""Host the stock garage and its model-specific renderer in feature 3."""
from base64 import b64encode
import json
from pathlib import Path

import streamlit as st

from urllib.parse import quote

MODELS = ("spark-2015", "wrangler-2024", "sorento-2025", "damas-2019", "camaro-2021")
MODULES = {
    "drive-cockpit": "cockpit.js",
    "drive-gltf": "gltf.js",
    "driving-canvas": "canvas.js",
}
RAW = "https://raw.githubusercontent.com/jixoz09-beep/perfect-project/main/"


def _assets(repo):
    locations = (repo / "static" / "autoverse", repo)
    dimensions = {}
    for directory in locations:
        manifest = directory / "vehicle_manifest.json"
        if manifest.is_file():
            dimensions.update(json.loads(manifest.read_text(encoding="utf-8")))
    cars = {}
    for car in MODELS:
        for directory in locations:
            model = directory / (car + ".glb")
            if car not in dimensions or not model.is_file():
                continue
            with model.open("rb") as handle:
                if handle.read(4) != b"glTF":
                    continue
            path = quote(model.relative_to(repo).as_posix())
            cars[car] = {"size": dimensions[car], "url": f"{RAW}{path}?v={model.stat().st_size}"}
            break
    return cars


@st.cache_data(show_spinner=False, max_entries=1)
def _modules(repo, revisions):
    return {
        name: "data:text/javascript;base64," + b64encode((repo / "drive_stock" / file).read_bytes()).decode("ascii")
        for name, file in MODULES.items()
    }


def driving_page(document, cars, modules):
    marker = '<script type="importmap">'
    start = document.index(marker)
    end = document.index("</script>", start)
    maps = json.loads(document[start + len(marker):end])
    maps["imports"].update(modules)
    # The embedded HTML already uses the published-assets list to filter the
    # garage. Leave the user's own workshop JSON import available.
    assets = json.dumps({"cars": cars}, ensure_ascii=True).replace("<", "\\u003c")
    script = '<script id="autoverse-drive-assets" type="application/json">' + assets + '</script>'
    return document[:start] + script + marker + json.dumps(maps, separators=(",", ":")) + document[end:]


def show(repo, runtime):
    try:
        cars = _assets(repo)
        revisions = tuple((repo / "drive_stock" / file).stat().st_mtime_ns for file in MODULES.values())
        html = driving_page(runtime(), cars, _modules(repo, revisions))
    except (OSError, ValueError, TypeError, KeyError) as error:
        st.error(f"주행 자료를 읽을 수 없어요. {error}")
        return
    if missing := [car for car in MODELS if car not in cars]:
        st.warning("아직 연결되지 않은 차량 " + ", ".join(missing))
    st.iframe(html, height=900, alt="종로 주행하기")
