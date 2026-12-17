import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 8000  # ~2000 tokens
TAIL_MARGIN_CHARS = 400
HEAD_MARGIN_CHARS = 80

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
}

SYSTEM_PROMPT = """\
You extract legally required company information ("Impressum" / "Imprint") from
German-language website text.

Return ONLY a valid JSON object (no markdown fences, no commentary) that parses
with json.loads. The JSON must have exactly these keys:

{
  "company_name": "<string or null>",
  "postal_address": {
    "street": "<string or null>",
    "house_no": "<string or null>",
    "postcode": "<string or null>",
    "city": "<string or null>",
    "country": "<string or null>"
  },
  "handelsregister": "<string or null>",
  "vat_number": "<string or null>",
  "phone": "<string or null>",
  "email": "<string or null>",
  "responsible_person": "<string or null>"
}

Rules:
- Extract ONLY information actually present in the text; use null when absent.
- Do not invent or guess values.
- phone: keep the international format when possible (e.g. +49 ...).
- vat_number: German VAT ids look like DE followed by 9 digits.
- email: lowercase.
- responsible_person: the named person or role legally responsible for the
  content (e.g. Geschaeftsfuehrer, Vorstand, "inhaltlich verantwortlich").
- Output valid JSON only.
"""

HEAD_ANCHOR_RE = re.compile(
    r"(angaben\s+gem[äa][ßss]\s*§\s*5\s*(?:tmg|ddg)|impressum|imprint|anbieterkennzeichnung|diensteanbieter|anbieter)",
    re.IGNORECASE,
)

TAIL_SIGNAL_PATTERNS = [
    re.compile(r"(?:\+49|0049)[\s\d()/-]{6,}"),
    re.compile(r"\bDE\s?\d{9}\b"),
    re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"),
    re.compile(r"\b(?:HRB|HRA)\s?\d+\b|Registergericht|Amtsgericht", re.IGNORECASE),
    re.compile(
        r"Verantwortlich|Vertreten\s+durch|Gesch[äa]ftsf[üu]hrer|Inhaltlich\s+verantwortlich",
        re.IGNORECASE,
    ),
]

BOILERPLATE_LINE_RE = re.compile(
    r"^(cookie[s\- ]*(einstellungen|richtlinie|banner|akzeptieren|ablehnen)?|datenschutz(erkl[äa]rung)?|agb|men[üu]|navigation|skip to content|©\s*\d{4}.*|all rights reserved\.?|alle rechte vorbehalten\.?|deutsch|english|français)$",
    re.IGNORECASE,
)


def normalize_url(raw_url: Optional[str]) -> Optional[str]:
    if not raw_url or not raw_url.strip():
        return None
    cleaned = raw_url.strip()
    if not re.match(r"^https?://", cleaned, re.IGNORECASE):
        cleaned = f"https://{cleaned}"
    return cleaned


def find_impressum_link(html: str, base_url: str) -> Optional[str]:
    soup = BeautifulSoup(html, "lxml")
    anchors = soup.find_all("a", href=True)

    for a in anchors:
        visible = a.get_text(" ", strip=True).lower()
        if visible in ("impressum", "imprint"):
            return urljoin(base_url, a["href"].strip())

    for a in anchors:
        href = a["href"].strip()
        if "impressum" in href.lower() or "imprint" in href.lower():
            return urljoin(base_url, href)

    return None


def extract_visible_text(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(
        ["script", "style", "noscript", "svg", "nav", "header", "footer", "form"]
    ):
        tag.decompose()

    raw_text = soup.get_text(separator="\n")
    lines: List[str] = []
    for line in raw_text.splitlines():
        normalized = re.sub(r"[ \t]+", " ", line).strip()
        if normalized:
            lines.append(normalized)
    return "\n".join(lines)


def _strip_boilerplate_lines(text: str) -> str:
    kept: List[str] = []
    for line in text.splitlines():
        if BOILERPLATE_LINE_RE.match(line.strip()):
            continue
        kept.append(line)
    return "\n".join(kept)


def _has_head_and_signal(text: str) -> bool:
    has_head = bool(HEAD_ANCHOR_RE.search(text))
    has_signal = any(pat.search(text) for pat in TAIL_SIGNAL_PATTERNS)
    return has_head and has_signal


def optimize_impressum_text(
    text: str, max_chars: int = MAX_TEXT_CHARS
) -> Tuple[str, Dict[str, int]]:
    before_chars = len(text)
    cleaned = _strip_boilerplate_lines(text)

    if len(cleaned) <= max_chars:
        stats = {
            "before_chars": before_chars,
            "after_chars": len(cleaned),
            "before_tokens": before_chars // 4,
            "after_tokens": len(cleaned) // 4,
        }
        return cleaned, stats

    head_match = HEAD_ANCHOR_RE.search(cleaned)
    start_idx = max(0, head_match.start() - HEAD_MARGIN_CHARS) if head_match else 0

    last_tail_end = None
    for pat in TAIL_SIGNAL_PATTERNS:
        for m in pat.finditer(cleaned):
            if last_tail_end is None or m.end() > last_tail_end:
                last_tail_end = m.end()

    end_idx = (
        min(len(cleaned), last_tail_end + TAIL_MARGIN_CHARS)
        if last_tail_end
        else len(cleaned)
    )
    if end_idx <= start_idx:
        end_idx = len(cleaned)

    sandwich = cleaned[start_idx:end_idx]

    if not _has_head_and_signal(sandwich):
        candidate = cleaned
    else:
        candidate = sandwich

    if len(candidate) > max_chars:
        half = max_chars // 2
        candidate = f"{candidate[:half]}\n...\n{candidate[-half:]}"

    stats = {
        "before_chars": before_chars,
        "after_chars": len(candidate),
        "before_tokens": before_chars // 4,
        "after_tokens": len(candidate) // 4,
    }
    return candidate, stats


def extract_with_deepseek(
    optimized_text: str,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    max_retries: int = 3,
) -> Dict[str, Any]:
    key = api_key or os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set in environment")

    selected_model = model or os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
    url = "https://api.deepseek.com/chat/completions"

    payload = {
        "model": selected_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Extract the Impressum data from the text below and return JSON:\n\n{optimized_text}",
            },
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 1024,
        "temperature": 0,
    }

    last_err: Optional[Exception] = None
    for attempt in range(1, max_retries + 1):
        try:
            resp = requests.post(
                url,
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
                timeout=60,
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            if not content or not content.strip():
                raise ValueError("DeepSeek returned blank JSON content")

            parsed = json.loads(content)
            if not isinstance(parsed, dict):
                raise ValueError("DeepSeek response is not a JSON object")
            return parsed
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            json.JSONDecodeError,
        ) as err:
            last_err = err
            logger.warning(
                "DeepSeek attempt %d/%d failed: %s", attempt, max_retries, err
            )
            if attempt < max_retries:
                time.sleep(1.5 * attempt)

    raise RuntimeError(
        f"DeepSeek extraction failed after {max_retries} attempts: {last_err}"
    )
