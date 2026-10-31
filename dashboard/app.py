"""
Multimodal Disaster Victim Detection System - single-flow dashboard.

One scrolling page, five connected stages:
  1 Pipeline overview  ->  2 Detection (YOLO + audio)  ->  3 Triage score
  ->  4 Situation report (LLM)  ->  5 Route optimization (OSRM roads)

Run from the dashboard folder:   python -m streamlit run app.py
"""

import base64
import hashlib
import html
import io
import os
import sys

import folium
import streamlit as st
from PIL import Image
from streamlit_folium import st_folium

DASHBOARD_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(DASHBOARD_DIR)
sys.path.append(DASHBOARD_DIR)   # ui.py, utils.py
sys.path.append(REPO_ROOT)       # module2_triage/...

from ui import (  # noqa: E402
    URGENCY_STYLE, empty_card, flowchart_html, gauge_html, icon, inject_css,
    metric_card, route_table_html, stage_head_html, topbar, tracker_html,
    victims_table_html,
)
from utils import (  # noqa: E402
    compute_priority_score, load_yolo_model, run_audio_distress_detection,
    run_occlusion_detection,
)
from module2_triage.route_optimization.osrm_routing import get_road_route  # noqa: E402
from module2_triage.route_optimization.priority_routing import optimize_route  # noqa: E402

WEIGHTS = os.path.join(DASHBOARD_DIR, "weights", "best.pt")   # absolute: works locally and on the cloud
DEFAULT_START = (26.2183, 78.1828)

st.set_page_config(
    page_title="Disaster Victim Detection",
    page_icon="🛰️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

S = st.session_state
S.setdefault("victims_log", [])

model = load_yolo_model(WEIGHTS)
inject_css()
topbar(model is not None)
tracker_ph = st.empty()


def md(markup: str):
    st.markdown(markup, unsafe_allow_html=True)


def image_to_data_uri(img: Image.Image, max_w: int = 960) -> str:
    img = img.copy()
    if img.width > max_w:
        img.thumbnail((max_w, max_w * 4))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def road_route_cached(points):
    """Ask OSRM once per set of points. Failures are not cached, so a retry works."""
    cache = S.setdefault("road_cache", {})
    key = tuple((round(a, 5), round(b, 5)) for a, b in points)
    if key in cache:
        return cache[key]
    result = get_road_route(list(points))
    if result["source"] == "osrm":
        cache[key] = result
    return result


def groq_key():
    try:
        saved = st.secrets["GROQ_API_KEY"]
    except Exception:
        saved = None
    return saved or os.environ.get("GROQ_API_KEY") or S.get("groq_api_key")


# ===========================================================================
with st.container(key="pipeline"):

    # ------------------------------------------------------------------ 1
    with st.container(key="stage1"):
        md(stage_head_html(1, "Pipeline Architecture", True))
        md(flowchart_html())

    # ------------------------------------------------------------------ 2
    with st.container(key="stage2"):
        head2 = st.empty()
        left, right = st.columns([5, 7], gap="large")

        image, img_bytes, audio_bytes = None, None, None
        with left:
            mode = st.radio("Scene source", ["Upload image", "Use camera"], horizontal=True, key="image_mode", label_visibility="collapsed")
            if mode == "Upload image":
                f = st.file_uploader("Scene image", type=["jpg", "jpeg", "png"], label_visibility="collapsed")
            else:
                f = st.camera_input("Capture a scene", label_visibility="collapsed")
            if f is not None:
                img_bytes = f.getvalue()
                image = Image.open(io.BytesIO(img_bytes)).convert("RGB")

            amode = st.radio("Audio (optional)", ["None", "Upload clip", "Microphone"], horizontal=True, key="audio_mode")
            if amode == "Upload clip":
                af = st.file_uploader("Audio clip", type=["wav", "mp3", "m4a", "ogg"], label_visibility="collapsed")
                if af is not None:
                    audio_bytes = af.getvalue()
            elif amode == "Microphone":
                rec = st.audio_input("Record ambient sound or a call for help", label_visibility="collapsed")
                if rec is not None:
                    audio_bytes = rec.getvalue()

        # run each model once per new input (not on every widget click)
        if image is not None:
            sig = hashlib.md5(img_bytes).hexdigest()
            if S.get("det_sig") != sig:
                S["det"] = run_occlusion_detection(image, model)
                S["det_sig"] = sig
        else:
            S["det"], S["det_sig"] = None, None

        if audio_bytes is not None:
            asig = hashlib.md5(audio_bytes).hexdigest()
            if S.get("aud_sig") != asig:
                S["aud"] = run_audio_distress_detection(audio_bytes)
                S["aud_sig"] = asig
        else:
            S["aud"], S["aud_sig"] = None, None

        det, aud = S.get("det"), S.get("aud")
        has_det = bool(det) and not det.get("no_detection")

        with right:
            if image is None:
                md(f'<div class="vempty">{icon("image_search")}<div>Add an image to run detection</div></div>')
            else:
                overlay = ""
                if has_det and det.get("bbox"):
                    x1, y1, x2, y2 = det["bbox"]
                    W, H = image.size
                    l, t = max(0, x1 / W * 100), max(0, y1 / H * 100)
                    w, h = min(100 - l, (x2 - x1) / W * 100), min(100 - t, (y2 - y1) / H * 100)
                    overlay = (
                        f'<div class="vbox" style="left:{l:.1f}%;top:{t:.1f}%;width:{w:.1f}%;height:{h:.1f}%">'
                        f'<span class="vtag">PERSON</span></div>'
                    )
                stats = ""
                if has_det:
                    stats = (
                        f'<div class="vstats"><span>CONFIDENCE: {det["confidence"] * 100:.0f}%</span>'
                        f'<span class="amber">OCCLUSION: {det["occlusion_pct"]:.0f}%</span></div>'
                    )
                md(f'<div class="viewport"><img src="{image_to_data_uri(image)}" alt="scene">{overlay}{stats}</div>')

                if not has_det:
                    md('<div class="tiny" style="margin-top:8px">No person detected in this image.</div>')
                else:
                    md(
                        '<div class="mrow" style="margin-top:14px">'
                        + metric_card("Detection confidence", f"{det['confidence'] * 100:.1f}%", "person, YOLO", "#0284C7")
                        + metric_card("Occlusion (est.)", f"{det['occlusion_pct']:.1f}%", "hidden share of the person", "#F59E0B")
                        + "</div>"
                    )
                    if det.get("is_placeholder"):
                        md('<div class="tiny" style="margin-top:6px">Simulated result: model weights not loaded.</div>')

            if aud:
                md(
                    f'<div class="achip">{icon("record_voice_over", 18)}'
                    f'<span>{html.escape(aud["class"].capitalize())} detected · distress score <b>{aud["distress_score"]:.2f}</b></span></div>'
                )
                if aud.get("is_placeholder"):
                    md('<div class="tiny" style="margin-top:4px">Audio result is simulated until the trained classifier is wired in.</div>')

    # ------------------------------------------------------------------ 3
    result = None
    with st.container(key="stage3"):
        head3 = st.empty()
        if not has_det:
            md(empty_card("hourglass_top", "Waiting for a detection"))
        else:
            cl, cr = st.columns([5, 7], gap="large")
            n = len(S["victims_log"])
            with cr:
                audio_score = st.slider(
                    "Audio distress score",
                    0.0, 1.0,
                    float(aud["distress_score"]) if aud else 0.5,
                    0.05,
                    key=f"distress_{S.get('aud_sig') or 'none'}",
                )
                c1, c2 = st.columns(2)
                time_buried = c1.number_input("Time buried (minutes)", min_value=0, value=30, step=5)
                accessibility = c2.selectbox("Accessibility", ["easy", "moderate", "difficult"], index=1)
                c3, c4 = st.columns(2)
                v_lat = c3.number_input("Latitude", value=DEFAULT_START[0] + n * 0.004, format="%.5f", key=f"lat_{n}")
                v_lon = c4.number_input("Longitude", value=DEFAULT_START[1] + n * 0.004, format="%.5f", key=f"lon_{n}")
                add = st.button("Add to rescue log", key="btn_add")

            result = compute_priority_score(
                occlusion_confidence=det["confidence"],
                occlusion_pct=det["occlusion_pct"],
                audio_distress=audio_score,
            )
            S["last_score"] = result["priority_score"]
            with cl:
                md(gauge_html(result["priority_score"], result["urgency"]))

            if add:
                vid = f"V{n + 1}"
                S["victims_log"].append({
                    "victim_id": vid,
                    "final_confidence": round(result["priority_score"] / 100, 2),
                    "time_buried_minutes": int(time_buried),
                    "accessibility": accessibility,
                    "urgency": result["urgency"],
                    "lat": v_lat,
                    "lon": v_lon,
                })
                with cr:
                    st.success(f"{vid} added to the log.")

    # ------------------------------------------------------------------ 4
    log = S["victims_log"]
    with st.container(key="stage4"):
        head4 = st.empty()
        if not log:
            md(empty_card("playlist_add", "No victims in the log yet"))
        else:
            ranked = sorted(log, key=lambda v: v["final_confidence"], reverse=True)
            for i, v in enumerate(ranked, start=1):
                v["rule_based_rank"] = i

            tl, tr = st.columns([7, 5], gap="large")
            with tl:
                md(victims_table_html(ranked))
                key = groq_key()
                if not key:
                    entered = st.text_input("Free Groq API key (console.groq.com/keys)", type="password")
                    if entered:
                        S["groq_api_key"] = entered
                        key = entered
                b1, b2 = st.columns(2)
                gen = b1.button("Generate SITREP", key="btn_sitrep", disabled=not key)
                clear = b2.button("Clear log", key="btn_clear")

                if gen:
                    try:
                        from module2_triage.sitrep.generate_sitrep_groq import generate_sitrep
                        with st.spinner("Writing the report..."):
                            S["sitrep_text"] = generate_sitrep(ranked, rank_key="rule_based_rank", api_key=key)
                    except ImportError:
                        st.error("The `groq` package is missing. Run: python -m pip install groq")
                    except Exception as e:  # network, quota, bad key...
                        st.error(f"Report generation failed: {e}")
                if clear:
                    S["victims_log"] = []
                    S.pop("sitrep_text", None)
                    st.rerun()

            with tr:
                with st.container(key="sitrep_card"):
                    md(f'<div class="caps" style="margin-bottom:8px">{icon("psychology", 18)} Field SITREP</div>')
                    if S.get("sitrep_text"):
                        st.markdown(S["sitrep_text"])
                    else:
                        md('<div class="tiny">The report appears here after you click Generate.</div>')

    # ------------------------------------------------------------------ 5
    located = [v for v in log if "lat" in v and "lon" in v]
    route, road = [], None
    with st.container(key="stage5"):
        head5 = st.empty()
        if not located:
            md(empty_card("alt_route", "Add at least one victim with a location"))
        else:
            sc1, sc2, _sp = st.columns([1, 1, 2])
            start_lat = sc1.number_input("Start latitude", value=DEFAULT_START[0], format="%.5f", key="start_lat")
            start_lon = sc2.number_input("Start longitude", value=DEFAULT_START[1], format="%.5f", key="start_lon")

            route = optimize_route(start_lat, start_lon, located)
            points = [(start_lat, start_lon)] + [(r["lat"], r["lon"]) for r in route]
            road = road_route_cached(points)

            fmap = folium.Map(location=points[0], zoom_start=14, tiles="OpenStreetMap", control_scale=True)

            def pin(label, color):
                return folium.DivIcon(
                    icon_size=(30, 30), icon_anchor=(15, 15),
                    html=(
                        f'<div style="width:30px;height:30px;border-radius:50%;background:{color};color:#fff;'
                        f'display:flex;align-items:center;justify-content:center;font:600 12px Inter,sans-serif;'
                        f'border:2px solid #fff;box-shadow:0 2px 8px rgba(0,0,0,.35)">{label}</div>'
                    ),
                )

            folium.Marker(points[0], tooltip="Rescue team start", icon=pin("HQ", "#0B2545")).add_to(fmap)
            for r in route:
                solid = URGENCY_STYLE.get(r["urgency"], URGENCY_STYLE["medium"])[2]
                folium.Marker(
                    (r["lat"], r["lon"]),
                    tooltip=f"Stop {r['stop_number']}: {r['victim_id']} ({r['urgency'].upper()})",
                    icon=pin(r["stop_number"], solid),
                ).add_to(fmap)
            folium.PolyLine(road["path"], color="#0B2545", weight=6, opacity=0.9).add_to(fmap)
            folium.PolyLine(road["path"], color="#0284C7", weight=3, opacity=1, dash_array="10 8").add_to(fmap)
            fmap.fit_bounds(points, padding=(40, 40), max_zoom=16)

            st_folium(fmap, height=400, use_container_width=True, returned_objects=[], key="route_map")

            by_road = road["source"] == "osrm"
            dist = road["distance_km"] if by_road else route[-1]["cumulative_km"]
            md(
                '<div class="mrow">'
                + metric_card("Stops", len(route), "in visit order", "#0B2545")
                + metric_card("Distance", f"{dist} km", "by road" if by_road else "straight line (OSRM offline)", "#14532D")
                + metric_card("Travel time", f"{road['duration_min']:.0f} min" if by_road else "n/a", "estimated", "#0284C7")
                + "</div>"
            )
            md(route_table_html(route))

# ---------------------------------------------------------------------------
# fill the placeholders now that every stage has run
# ---------------------------------------------------------------------------
sitrep_done = bool(S.get("sitrep_text"))
head2.markdown(stage_head_html(2, "Multimodal Detection", has_det), unsafe_allow_html=True)
head3.markdown(stage_head_html(3, "Triage & Priority Score", result is not None), unsafe_allow_html=True)
head4.markdown(stage_head_html(4, "Situation Report", sitrep_done), unsafe_allow_html=True)
head5.markdown(stage_head_html(5, "Route Optimization", bool(route)), unsafe_allow_html=True)

tracker_ph.markdown(
    tracker_html([
        ("Pipeline", "READY", True),
        ("Detection", "DETECTED" if has_det else "AWAITING INPUT", has_det),
        ("Triage score", f"SCORED: {result['priority_score']:.0f}" if result else "WAITING", result is not None),
        ("SITREP", "GENERATED" if sitrep_done else (f"LOG: {len(log)}" if log else "WAITING"), sitrep_done),
        ("Routing", "ROUTE READY" if route else "WAITING", bool(route)),
    ]),
    unsafe_allow_html=True,
)

md(
    '<div class="foot"><span>Multimodal Disaster Victim Detection System</span>'
    '<span>Detection → Triage → Situation report → Routing</span></div>'
)
