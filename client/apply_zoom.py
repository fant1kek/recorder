import argparse
import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass
class ZoomSegment:
    start_frame: int
    ramp_in_end: int
    hold_end: int
    ramp_out_end: Optional[int]
    px: float
    py: float
    zoom_factor: float


def parse_sidecar(sidecar_path: str) -> dict:
    if not os.path.exists(sidecar_path):
        return {
            "viewport": {"width": 1280, "height": 720},
            "fps": 25,
            "zoom_factor": 2.0,
            "ramp_sec": 0.5,
            "events": [],
        }

    with open(sidecar_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    raw_events = data.get("events", [])
    normalized_events = []
    toggle_state = "in"

    for ev in raw_events:
        ev_type = ev.get("type")
        if ev_type not in ("in", "out"):
            ev_type = toggle_state
            toggle_state = "out" if toggle_state == "in" else "in"
        else:
            toggle_state = "out" if ev_type == "in" else "in"

        normalized_events.append(
            {
                "t": float(ev["t"]),
                "x": float(ev["x"]),
                "y": float(ev["y"]),
                "type": ev_type,
            }
        )

    return {
        "viewport": data.get("viewport", {"width": 1280, "height": 720}),
        "fps": int(data.get("fps", 25)),
        "zoom_factor": float(data.get("zoom_factor", 2.0)),
        "ramp_sec": float(data.get("ramp_sec", 0.5)),
        "events": normalized_events,
    }


def build_zoom_segments(sidecar: dict) -> List[ZoomSegment]:
    fps = sidecar["fps"]
    zoom_factor = sidecar["zoom_factor"]
    ramp_frames = max(1, int(round(sidecar["ramp_sec"] * fps)))
    events = sidecar["events"]

    segments: List[ZoomSegment] = []
    pending_in: Optional[dict] = None

    for ev in events:
        if ev["type"] == "in":
            if pending_in is None:
                pending_in = ev
        elif ev["type"] == "out" and pending_in is not None:
            start_f = int(round(pending_in["t"] * fps))
            out_f = max(start_f + ramp_frames, int(round(ev["t"] * fps)))
            segments.append(
                ZoomSegment(
                    start_frame=start_f,
                    ramp_in_end=start_f + ramp_frames,
                    hold_end=out_f,
                    ramp_out_end=out_f + ramp_frames,
                    px=pending_in["x"],
                    py=pending_in["y"],
                    zoom_factor=zoom_factor,
                )
            )
            pending_in = None

    if pending_in is not None:
        start_f = int(round(pending_in["t"] * fps))
        segments.append(
            ZoomSegment(
                start_frame=start_f,
                ramp_in_end=start_f + ramp_frames,
                hold_end=10**9,
                ramp_out_end=None,
                px=pending_in["x"],
                py=pending_in["y"],
                zoom_factor=zoom_factor,
            )
        )
    return segments


def _smoothstep_expr(
    start_f: int, end_f: int, z_max: float, reverse: bool = False
) -> str:
    dur = max(1, end_f - start_f)
    delta = z_max - 1.0
    if not reverse:
        u = f"((on-{start_f})/{dur})"
    else:
        u = f"(1-((on-{start_f})/{dur}))"
    return f"1+{delta:.4f}*({u}*{u}*{u}*({u}*(6*{u}-15)+10))"


def build_zoompan_filter(sidecar: dict) -> Optional[str]:
    segments = build_zoom_segments(sidecar)
    if not segments:
        return None

    width = int(sidecar["viewport"]["width"])
    height = int(sidecar["viewport"]["height"])
    fps = int(sidecar["fps"])

    zoom_expr = "1"
    px_expr = f"{width / 2:.1f}"
    py_expr = f"{height / 2:.1f}"

    for seg in reversed(segments):
        end_bound = seg.ramp_out_end if seg.ramp_out_end is not None else 10**9

        in_ramp = _smoothstep_expr(
            seg.start_frame, seg.ramp_in_end, seg.zoom_factor, reverse=False
        )
        if seg.ramp_out_end is None:
            seg_z = f"if(lt(on,{seg.ramp_in_end}),{in_ramp},{seg.zoom_factor:.4f})"
        else:
            out_ramp = _smoothstep_expr(
                seg.hold_end, seg.ramp_out_end, seg.zoom_factor, reverse=True
            )
            seg_z = (
                f"if(lt(on,{seg.ramp_in_end}),{in_ramp},"
                f"if(lt(on,{seg.hold_end}),{seg.zoom_factor:.4f},{out_ramp}))"
            )

        cond = f"between(on,{seg.start_frame},{end_bound})"
        zoom_expr = f"if({cond},{seg_z},{zoom_expr})"
        px_expr = f"if({cond},{seg.px:.1f},{px_expr})"
        py_expr = f"if({cond},{seg.py:.1f},{py_expr})"

    x_expr = f"max(0,min(iw-iw/zoom,({px_expr})-iw/(2*zoom)))"
    y_expr = f"max(0,min(ih-ih/zoom,({py_expr})-ih/(2*zoom)))"

    return (
        f"fps={fps},zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}'"
        f":d=1:s={width}x{height}:fps={fps}"
    )


def build_ffmpeg_command(
    input_video: str,
    output_video: str,
    vf_filter: str,
    ffmpeg_bin: str = "ffmpeg",
) -> List[str]:
    return [
        ffmpeg_bin,
        "-y",
        "-i",
        input_video,
        "-vf",
        vf_filter,
        "-c:v",
        "libvpx-vp9",
        "-crf",
        "30",
        "-b:v",
        "0",
        "-deadline",
        "good",
        "-cpu-used",
        "4",
        "-an",
        output_video,
    ]


def apply_zoom(
    video_path: str,
    output_path: Optional[str] = None,
    sidecar_path: Optional[str] = None,
    ffmpeg_bin: str = "ffmpeg",
    dry_run: bool = False,
) -> str:
    if sidecar_path is None:
        sidecar_path = f"{video_path}.zoom.json"

    if output_path is None:
        base, ext = os.path.splitext(video_path)
        output_path = f"{base}_zoomed{ext or '.webm'}"

    sidecar = parse_sidecar(sidecar_path)
    vf_filter = build_zoompan_filter(sidecar)

    if vf_filter is None:
        if dry_run:
            print(
                f"[DRY-RUN] No zoom events found. Would copy '{video_path}' -> '{output_path}'"
            )
            return output_path
        if os.path.abspath(video_path) != os.path.abspath(output_path):
            shutil.copy2(video_path, output_path)
        return output_path

    cmd = build_ffmpeg_command(
        video_path, output_path, vf_filter, ffmpeg_bin=ffmpeg_bin
    )

    if dry_run:
        print(" ".join(f'"{c}"' if " " in c or "'" in c else c for c in cmd))
        return output_path

    subprocess.run(cmd, check=True)
    return output_path


def main():
    parser = argparse.ArgumentParser(
        description="Apply Camtasia-style smooth zoom effect via FFmpeg."
    )
    parser.add_argument("--video", required=True, help="Path to input .webm video")
    parser.add_argument(
        "--output", default=None, help="Path to output zoomed .webm video"
    )
    parser.add_argument(
        "--sidecar", default=None, help="Optional path to .zoom.json sidecar"
    )
    parser.add_argument("--ffmpeg", default="ffmpeg", help="Path to ffmpeg binary")
    parser.add_argument(
        "--dry-run", action="store_true", help="Print ffmpeg command without encoding"
    )
    args = parser.parse_args()

    out = apply_zoom(
        video_path=args.video,
        output_path=args.output,
        sidecar_path=args.sidecar,
        ffmpeg_bin=args.ffmpeg,
        dry_run=args.dry_run,
    )
    if not args.dry_run:
        print(f"Processed video saved to: {out}")


if __name__ == "__main__":
    main()
