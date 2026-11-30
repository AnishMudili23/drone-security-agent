"""Vision-Language Model captioner (real pixels -> security-focused caption).

Uses a local VLM served by Ollama (default `qwen2.5vl:3b`, fits a 6 GB GPU).
The model is asked for strict JSON so the output can be validated; the caption
is then fed through the same `CaptionParser` as simulated frames, which keeps
one downstream code path for both modes.

Why a generative VLM (Qwen2.5-VL) rather than CLIP/BLIP?
* CLIP only scores image<->text similarity against labels we already know; it
  cannot *describe* an unexpected scene ("man climbing fence with a bag").
* BLIP captions are short and generic ("a car parked on a street") and do not
  follow instructions (colour/make/action/zone).
* An instruction-following VLM produces security-relevant, structured captions
  and can be prompted with property context. See docs/EVAL_VLM.md for measurements.
"""
from __future__ import annotations

import base64
import json
import re
import urllib.request
from pathlib import Path

from ..config import settings

PROMPT = """You are the vision module of a security drone patrolling a private property.
Describe ONLY what is visible in this aerial/CCTV frame for a security analyst.
Return strict JSON with this schema and nothing else:
{
  "caption": "<one sentence, e.g. 'Blue Ford F150 pickup truck entering through main gate'>",
  "objects": [
    {"type": "person|vehicle|animal|package", "color": "<main colour or null>",
     "make": "<vehicle make or null>", "model": "<vehicle model or null>",
     "vehicle_type": "<car|truck|suv|van|motorcycle|null>",
     "action": "<walking|standing|loitering|climbing|entering|exiting|parked|running|carrying|null>",
     "count": 1}
  ],
  "suspicious": true|false,
  "zone_hint": "<gate|driveway|garage|parking lot|fence|backyard|warehouse|unknown>"
}
Mention colours, vehicle types and what people are doing. Do not guess licence plates.
If nothing notable is visible, caption should say "No activity" and objects should be []."""


class VLMError(RuntimeError):
    pass


def _extract_json(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise VLMError(f"VLM did not return JSON: {text[:200]}")
        return json.loads(m.group(0))


def caption_from_vlm_json(data: dict) -> str:
    """Build a parser-friendly caption from the VLM JSON (caption + object hints)."""
    caption = (data.get("caption") or "").strip().rstrip(".")
    zone = data.get("zone_hint")
    if zone and zone != "unknown" and zone.lower() not in caption.lower():
        caption = f"{caption} near {zone}" if caption else f"Activity near {zone}"
    return caption or "No activity"


TEXT_PROMPT = """You are the camera analyst of a security drone patrolling a private property.
In two or three short sentences, describe what is visible in this image for a security log:
the vehicles (how many, colours, types such as car/truck/van/suv/motorcycle) and the people
(how many, clothing, what they are doing: walking, standing, running, climbing, carrying something).
Say whether things are parked, moving, entering or leaving. If there are no people, say "no people".
Mention the place if recognisable (gate, driveway, parking lot, road, fence, yard, building entrance).
Do not guess licence plates or identities. Do not speculate beyond what is visible."""


def clean_caption(text: str, max_chars: int = 420) -> str:
    """Normalise a free-text VLM description into a single-line caption for the parser."""
    # drop markdown list/heading syntax and "**Vehicles:**"-style field labels the VLM sometimes emits
    text = re.sub(r"\*\*[^*]{1,40}:\*\*", " ", text)
    text = re.sub(r"(^|\s)[-*#]+\s+", " ", text)
    text = text.replace("**", "")
    # plain field labels: "Vehicles: ... People: No people are visible ..." -> drop the label words.
    # But "there are two vehicles: a white car ..." is a count, not a label: keep the words, drop only the colon
    # (real qwen2.5vl:3b wording on people_parking_day; it had become "there are two a white car").
    count = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|several|multiple|many|few|some|no)"

    def _label(m: re.Match) -> str:
        before = text[max(0, m.start(2) - 20):m.start(2)].strip().split()
        if before and re.fullmatch(count, before[-1], flags=re.I):
            return f"{m.group(1)}{m.group(2)} "
        return f"{m.group(1)} "
    text = re.sub(r"(^|[.\s])(vehicles?|people|persons?|activity|movement|direction|place|location|clothing|"
                  r"objects?|scene|summary|security log)\s*:\s*", _label, text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^(the|this) image (shows|depicts|captures)\s+", "", text, flags=re.I)
    if len(text) > max_chars:
        cut = text[:max_chars]
        text = cut[: cut.rfind(".") + 1] or cut
    return text[:1].upper() + text[1:] if text else "No activity"


class VLMCaptioner:
    """mode="text" (default): free-text description -> CaptionParser.
    mode="json": schema-constrained output (kept for comparison; see report §5.3 -
    with the 3B model JSON mode was ~20x slower and often echoed the schema)."""

    def __init__(self, model: str | None = None, url: str | None = None, timeout: float = 180,
                 mode: str = "text"):
        self.model = model or settings.vlm_model
        self.url = (url or settings.ollama_url).rstrip("/")
        self.timeout = timeout
        self.mode = mode

    def _generate(self, prompt: str, img_b64: str, fmt: str | None) -> str:
        body = {"model": self.model, "prompt": prompt, "images": [img_b64], "stream": False,
                "options": {"temperature": 0.1, "num_predict": 220}}
        if fmt:
            body["format"] = fmt
        req = urllib.request.Request(f"{self.url}/api/generate", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())["response"]
        except Exception as e:  # network / model missing
            raise VLMError(f"VLM call failed ({self.model} @ {self.url}): {e}") from e

    def describe(self, image_path: str | Path, context: str = "") -> dict:
        img_b64 = base64.b64encode(Path(image_path).read_bytes()).decode()
        if self.mode == "json":
            prompt = PROMPT + (f"\nProperty context: {context}" if context else "")
            data = _extract_json(self._generate(prompt, img_b64, "json"))
            data["caption_for_parser"] = caption_from_vlm_json(data)
            return data
        prompt = TEXT_PROMPT + (f"\nProperty zones: {context}" if context else "")
        raw = self._generate(prompt, img_b64, None)
        return {"caption": raw.strip(), "caption_for_parser": clean_caption(raw), "mode": "text"}
