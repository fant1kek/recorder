import os
import requests


def UploadVideo(server_url: str, video_path: str, company_name: str) -> str:
    url = f"{server_url.rstrip('/')}/upload"
    filename = os.path.basename(video_path)
    sidecar_path = f"{video_path}.zoom.json"

    with open(video_path, "rb") as file_obj:
        files = {"file": (filename, file_obj, "video/webm")}
        sidecar_obj = None
        try:
            if os.path.exists(sidecar_path):
                sidecar_obj = open(sidecar_path, "rb")
                files["sidecar"] = (
                    os.path.basename(sidecar_path),
                    sidecar_obj,
                    "application/json",
                )

            data = {"company_name": company_name}
            response = requests.post(url, files=files, data=data, timeout=180)
        finally:
            if sidecar_obj:
                sidecar_obj.close()

    response.raise_for_status()
    payload = response.json()
    return payload.get("processed_video_url") or payload["video_url"]


def GetVideoURL(server_url: str, company_name: str) -> str:
    url = f"{server_url.rstrip('/')}/get_video_url"
    response = requests.get(url, params={"company_name": company_name}, timeout=30)

    response.raise_for_status()
    payload = response.json()
    return payload.get("processed_video_url") or payload["video_url"]
