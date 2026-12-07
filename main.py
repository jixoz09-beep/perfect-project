"""Low-memory launcher: do not restore the application package on the home page."""
from pathlib import Path
import gc
import streamlit as st

st.set_page_config(page_title="AUTOVERSE · 자동차 탐색·제작·주행", page_icon="🚘",
                   layout="wide", initial_sidebar_state="collapsed")

ROOT = Path(__file__).resolve().parent
MEDIA = "https://raw.githubusercontent.com/jixoz09-beep/perfect-project/168d26a628934133ee7976895bd0b4efd0c046c9/"
BOOT_REV = "lazy-home-v4-bounded-catalog"
if st.session_state.get("_av_boot_revision") != BOOT_REV:
    st.session_state["_av_boot_revision"] = BOOT_REV
    st.session_state["_av_page"] = "home"
    # Play once when this browser session first opens the lightweight home.
    st.session_state["_av_intro_requested"] = True
    gc.collect()

def enter(page):
    st.session_state["_av_page"] = page
    st.session_state["_av_home_visited"] = True
    st.session_state["_av_intro_requested"] = False
    gc.collect()

if st.session_state.get("_av_page", "home") == "home":
    # The opening images and movie are delivered directly to the browser.
    # No catalog, photo archive, simulator, temporary package or DB is opened.
    try:
        css = (ROOT / "opening.css").read_text(encoding="utf-8")
        for name in ("first.webp", "final.webp", "first-tall.webp", "final-tall.webp"):
            css = css.replace("__" + name + "__", MEDIA + name)
        with st.container(key="av_home"):
            st.html("<style>" + css + "</style>")
            if st.session_state.pop("_av_intro_requested", False):
                html = (ROOT / "opening.html").read_text(encoding="utf-8")
                for name in ("wide.mp4", "tall.mp4"):
                    html = html.replace("__" + name + "__", MEDIA + name)
                js = (ROOT / "player.js").read_text(encoding="utf-8")
                st.html(html + "<script>" + js + "</script>", unsafe_allow_javascript=True)
            else:
                st.html((ROOT / "finished.html").read_text(encoding="utf-8"))
            with st.container(key="av_home_choices"):
                a,b,c = st.columns(3)
                a.button("기능 1 · 세계 자동차 탐색", on_click=enter, args=("explore",), width="stretch")
                b.button("기능 2 · 자동차 제작", on_click=enter, args=("workshop",), width="stretch")
                c.button("기능 3 · 바로 주행", on_click=enter, args=("drive",), width="stretch")
    except (OSError, ValueError):
        # A working menu remains available even if an opening asset is missing.
        st.title("AUTOVERSE")
        a,b,c = st.columns(3)
        a.button("세계 자동차 탐색", on_click=enter, args=("explore",))
        b.button("자동차 제작", on_click=enter, args=("workshop",))
        c.button("바로 주행", on_click=enter, args=("drive",))
    st.stop()

# Only the chosen feature can trigger package restoration.
from autoverse_app import run
run()
