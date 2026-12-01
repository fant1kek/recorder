import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "client")))

from apply_zoom import (
    apply_zoom,
    build_ffmpeg_command,
    build_zoom_segments,
    build_zoompan_filter,
    parse_sidecar,
)

def test_ramp_frame_calculation_and_single_pair():
    sidecar = {
        "viewport": {"width": 1280, "height": 720},
        "fps": 25,
        "zoom_factor": 2.0,
        "ramp_sec": 0.5,
        "events": [
            {"t": 2.0, "x": 640, "y": 360, "type": "in"},
            {"t": 6.0, "x": 640, "y": 360, "type": "out"},
        ],
    }
    segments = build_zoom_segments(sidecar)
    assert len(segments) == 1
    seg = segments[0]
    assert seg.start_frame == 50       # 2.0 * 25
    assert seg.ramp_in_end == 62     # 50 + round(0.5 * 25)
    assert seg.hold_end == 150       # 6.0 * 25
    assert seg.ramp_out_end == 162   # 150 + 12

def test_multiple_non_overlapping_pairs():
    sidecar = {
        "viewport": {"width": 1280, "height": 720},
        "fps": 25,
        "zoom_factor": 2.0,
        "ramp_sec": 0.5,
        "events": [
            {"t": 1.0, "x": 200, "y": 200, "type": "in"},
            {"t": 3.0, "x": 200, "y": 200, "type": "out"},
            {"t": 5.0, "x": 900, "y": 500, "type": "in"},
            {"t": 8.0, "x": 900, "y": 500, "type": "out"},
        ],
    }
    segments = build_zoom_segments(sidecar)
    assert len(segments) == 2
    assert segments[0].px == 200 and segments[1].px == 900

    vf = build_zoompan_filter(sidecar)
    assert vf is not None
    assert "between(on,25,87)" in vf
    assert "between(on,125,212)" in vf

def test_open_ended_zoom_holds_to_end():
    sidecar = {
        "viewport": {"width": 1280, "height": 720},
        "fps": 25,
        "zoom_factor": 2.0,
        "ramp_sec": 0.5,
        "events": [
            {"t": 3.0, "x": 100, "y": 100, "type": "in"},
        ],
    }
    segments = build_zoom_segments(sidecar)
    assert len(segments) == 1
    assert segments[0].ramp_out_end is None
    vf = build_zoompan_filter(sidecar)
    assert f"between(on,75,{10**9})" in vf

def test_clamping_and_command_generation():
    sidecar = {
        "viewport": {"width": 1280, "height": 720},
        "fps": 25,
        "zoom_factor": 2.0,
        "ramp_sec": 0.5,
        "events": [
            {"t": 1.0, "x": 0, "y": 720, "type": "in"},
            {"t": 2.0, "x": 0, "y": 720, "type": "out"},
        ],
    }
    vf = build_zoompan_filter(sidecar)
    assert "max(0,min(iw-iw/zoom" in vf
    assert "max(0,min(ih-ih/zoom" in vf

    cmd = build_ffmpeg_command("in.webm", "out.webm", vf, ffmpeg_bin="/custom/ffmpeg")
    assert cmd[0] == "/custom/ffmpeg"
    assert "libvpx-vp9" in cmd

def test_parse_legacy_sidecar_without_type(tmp_path):
    legacy_file = tmp_path / "sample.webm.zoom.json"
    legacy_file.write_text(
        json.dumps(
            {
                "events": [
                    {"t": 1.0, "x": 300, "y": 300},
                    {"t": 4.0, "x": 300, "y": 300},
                ]
            }
        ),
        encoding="utf-8",
    )
    parsed = parse_sidecar(str(legacy_file))
    assert parsed["events"][0]["type"] == "in"
    assert parsed["events"][1]["type"] == "out"

def test_no_events_copies_unchanged(tmp_path):
    src_video = tmp_path / "plain.webm"
    src_video.write_bytes(b"FAKE_WEBM_CONTENT")
    out_video = tmp_path / "plain_zoomed.webm"

    result = apply_zoom(str(src_video), output_path=str(out_video))
    assert result == str(out_video)
    assert out_video.read_bytes() == b"FAKE_WEBM_CONTENT"
