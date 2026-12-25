"""
vlog_edit.py — 여행 브이로그: 장(章)별 영상·사진 + 내레이션 + 위치 자막 + 배경음악 → 유튜브
================================================================================
드라이브 폴더(하위 폴더 포함)의 영상·사진과 편집 계획 JSON(travel/vlog/<이름>.json)으로 만든다.

  analyze  : 큰 영상을 받지 않고 드라이브 썸네일·메타데이터만으로 장면 분석 자료를 만든다
             (화면 모음 + 촬영 시각 + GPS 위치 → 지명). 결과는 vlog_sheets/ 에 저장
  voicetest: 내레이션 목소리 시험 (문장 하나를 읽고, 다시 받아써서 제대로 읽혔는지 확인)
  build    : 계획대로 편집 → 공개 업로드

편집 규칙
  - 장(section)마다 내레이션 한 단락 + 화면 아래 소개 문구(위치)
  - 영상은 필요한 만큼만 자름. 사람 목소리가 있으면 그 부분이 들어가도록 구간을 고름
  - 목소리가 나오는 동안: 배경음악·바람 소리를 낮추고 목소리를 키움
  - 내레이션이 나오는 동안: 배경음악과 현장 소리를 낮춤
  - 사진은 흐린 배경 + 천천히 확대/축소 (1920×1080)
  - 큰 영상은 하나씩 받아서 조각을 만든 뒤 바로 지워 디스크를 아낀다

사용법:
    python vlog_edit.py analyze  <폴더 이름 일부>
    python vlog_edit.py voicetest
    python vlog_edit.py build    <폴더 이름 일부> --plan travel/vlog/x.json [--privacy public] [--no-upload]
"""

import argparse
import json
import os
import math
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import requests

import drive_fetch
import youtube_upload
from travel_edit import (ENC, FPS, H, PHOTO_EXT, VIDEO_EXT, W, ass_time, photo_frame, probe, run)

ROOT = Path(__file__).parent
WORK = ROOT / "work" / "vlog"
UA = "music-pipeline-vlog/1.0 (github.com/keiske2/music-pipeline)"


# ── 공통 ───────────────────────────────────────────────────────────────────────

def kind(name: str) -> str | None:
    ext = Path(name).suffix.lower()
    return "video" if ext in VIDEO_EXT else "photo" if ext in PHOTO_EXT else "audio" if ext == ".mp3" else None


def list_media(name: str) -> tuple[str, list]:
    folder = drive_fetch.find_folder(name)
    files = [f for f in drive_fetch.list_tree(folder["id"]) if kind(f["name"])]
    return folder["name"], files


def iso6709(s: str) -> tuple[float, float] | None:
    m = re.match(r"([+-]\d+\.?\d*)([+-]\d+\.?\d*)", s or "")
    return (float(m.group(1)), float(m.group(2))) if m else None


def video_meta_remote(file_id: str, token: str) -> dict:
    """영상을 통째로 받지 않고 ffprobe로 길이·소리·위치(아이폰 ISO6709)만 읽는다."""
    try:
        info = json.loads(run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams",
                               "-headers", f"Authorization: Bearer {token}\r\n", drive_fetch.media_url(file_id)]))
    except RuntimeError:
        return {}
    tags = {k.lower(): v for k, v in info.get("format", {}).get("tags", {}).items()}
    loc = iso6709(tags.get("com.apple.quicktime.location.iso6709") or tags.get("location") or "")
    return {"duration": float(info.get("format", {}).get("duration", 0) or 0),
            "has_audio": any(s.get("codec_type") == "audio" for s in info.get("streams", [])),
            "gps": loc, "time": tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time")}


_geo_cache: dict = {}


def place_name(lat: float, lon: float) -> str:
    """위도·경도 → 지명 (OpenStreetMap Nominatim, 초당 1회 이하)."""
    key = (round(lat, 2), round(lon, 2))
    if key in _geo_cache:
        return _geo_cache[key]
    time.sleep(1.1)
    try:
        r = requests.get("https://nominatim.openstreetmap.org/reverse",
                         params={"lat": lat, "lon": lon, "format": "jsonv2", "zoom": 12, "accept-language": "es"},
                         headers={"User-Agent": UA}, timeout=20)
        a = r.json().get("address", {}) if r.ok else {}
        name = ", ".join(x for x in [a.get("city") or a.get("town") or a.get("village") or a.get("county"),
                                     a.get("state")] if x)
    except Exception:
        name = ""
    _geo_cache[key] = name
    return name


# ── 분석 ───────────────────────────────────────────────────────────────────────

def cmd_analyze(name: str):
    from PIL import Image, ImageDraw, ImageOps
    folder, files = list_media(name)
    token = drive_fetch.access_token()
    out = ROOT / "vlog_sheets" / folder
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for f in sorted(files, key=lambda f: (f.get("imageMediaMetadata", {}).get("time") or f["createdTime"], f["name"])):
        k = kind(f["name"])
        row = {"name": f["name"], "kind": k, "subfolder": f.get("subfolder", ""), "created": f["createdTime"],
               "size_mb": round(int(f.get("size", 0)) / 1e6, 1)}
        if k == "photo":
            im = f.get("imageMediaMetadata", {})
            row["time"] = im.get("time")
            if im.get("location"):
                row["gps"] = (im["location"]["latitude"], im["location"]["longitude"])
        elif k == "video":
            row.update(video_meta_remote(f["id"], token))
        if row.get("gps"):
            row["place"] = place_name(*row["gps"])
        thumb = None
        if k in ("photo", "video") and f.get("thumbnailLink"):
            try:
                url = re.sub(r"=s\d+$", "=s480", f["thumbnailLink"])
                r = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=30)
                if r.ok:
                    thumb = out / "thumbs" / (f["name"] + ".jpg")
                    thumb.parent.mkdir(exist_ok=True)
                    thumb.write_bytes(r.content)
            except Exception:
                pass
        row["thumb"] = str(thumb) if thumb else ""
        rows.append(row)
        print(f"{k:5s} {row.get('duration', 0):6.1f}s {row.get('place', ''):35s} {f['name']}")
    (out / "analysis.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    media = [r for r in rows if r["kind"] in ("photo", "video")]
    cell, cols, per = (480, 300), 4, 12
    for n in range(0, len(media), per):
        part = media[n:n + per]
        sheet = Image.new("RGB", (cols * cell[0], ((len(part) + cols - 1) // cols) * (cell[1] + 44)), "black")
        d = ImageDraw.Draw(sheet)
        for i, r in enumerate(part):
            x, y = i % cols * cell[0], i // cols * (cell[1] + 44)
            if r["thumb"]:
                try:
                    with Image.open(r["thumb"]) as im:
                        sheet.paste(ImageOps.contain(im.convert("RGB"), cell), (x, y))
                except Exception:
                    pass
            label = f"{r['name']}  {r.get('duration', 0):.0f}s" if r["kind"] == "video" else r["name"]
            d.text((x + 6, y + cell[1] + 4), label[:62], fill="white")
            d.text((x + 6, y + cell[1] + 22), (r.get("place") or "")[:62], fill=(160, 220, 255))
        sheet.save(out / f"sheet_{n // per + 1:02d}.jpg", quality=85)
    for t in (out / "thumbs").glob("*.jpg"):
        t.unlink()
    print(f"분석 완료: {len(media)}개 → {out}")


# ── 내레이션 목소리 ─────────────────────────────────────────────────────────────

_tts = None


GTTS = "https://texttospeech.googleapis.com/v1"


def google_voices(lang: str = "ko-KR", kind: str = "Chirp3-HD") -> list:
    """구글 음성 목록에서 한국어 Chirp 3 HD 목소리 이름과 성별 (실제 목록을 받아 씀)."""
    import requests
    r = requests.get(f"{GTTS}/voices", params={"languageCode": lang},
                     headers={"X-Goog-Api-Key": os.environ["GOOGLE_TTS_API_KEY"]}, timeout=60)
    r.raise_for_status()
    return sorted((v["name"], v.get("ssmlGender", "")) for v in r.json().get("voices", []) if kind in v["name"])


def google_tts(text: str, out: Path, voice: str, speed: float = 1.0) -> float:
    """구글 Chirp 3 HD 목소리로 읽어 wav 저장, 길이(초) 반환."""
    import base64
    import requests
    body = {"input": {"text": text}, "voice": {"languageCode": voice[:5], "name": voice},
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": 48000, "speakingRate": speed}}
    r = requests.post(f"{GTTS}/text:synthesize", json=body,
                      headers={"X-Goog-Api-Key": os.environ["GOOGLE_TTS_API_KEY"]}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"구글 음성 실패 {r.status_code}: {r.text[:300]}")
    raw = out.with_suffix(".raw.wav")
    raw.write_bytes(base64.b64decode(r.json()["audioContent"]))
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw),
         "-af", "highpass=f=70,loudnorm=I=-16:TP=-1.5,aresample=48000,aformat=channel_layouts=stereo", str(out)])
    raw.unlink(missing_ok=True)
    return float(probe(out)["format"]["duration"])


def tts(text: str, out: Path, speed: float = 1.05, voice: str = "") -> float:
    """나레이션 읽기. voice 가 'ko-KR-Chirp3-HD-…' 면 구글, 비어 있으면 무료 MeloTTS. wav 저장, 길이(초) 반환."""
    voice = voice or os.environ.get("NARRATION_VOICE", "")
    if voice:
        return google_tts(text, out, voice, speed)
    global _tts
    from melo.api import TTS
    if _tts is None:
        _tts = TTS(language="KR", device="cpu")
    spk = _tts.hps.data.spk2id["KR"]
    raw = out.with_suffix(".raw.wav")
    _tts.tts_to_file(text, spk, str(raw), speed=speed)
    # 방송용으로 다듬기: 저역 정리, 살짝 압축, 음량 맞춤, 48kHz 스테레오
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw),
         "-af", "highpass=f=70,acompressor=threshold=0.1:ratio=3:attack=10:release=200,loudnorm=I=-16:TP=-1.5,"
                "aresample=48000,aformat=channel_layouts=stereo", str(out)])
    raw.unlink(missing_ok=True)
    return float(probe(out)["format"]["duration"])


HALLUCINATIONS = ("시청해 주셔서", "시청해주셔서", "구독", "좋아요", "MBC", "자막", "감사합니다.")


def speech_report(name: str):
    """모든 영상의 말소리를 넉넉한 기준으로 받아써서 시각과 함께 저장 (편집 구간을 사람이 고르기 위한 자료)."""
    folder, files = list_media(name)
    from faster_whisper import WhisperModel
    model = WhisperModel("small", device="cpu", compute_type="int8")
    out = ROOT / "vlog_sheets" / folder
    out.mkdir(parents=True, exist_ok=True)
    report = []
    vids = sorted((f for f in files if kind(f["name"]) == "video"), key=lambda f: (file_no(f["name"]), f["name"]))
    for f in vids:
        src = drive_fetch.download(f["id"], WORK / "src" / f["name"])
        wav = src.with_suffix(".16k.wav")
        try:
            length = float(probe(src)["format"]["duration"])
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
            # 초마다 소리 크기 (바람 구간 파악용)
            pcm = np.fromfile(wav, dtype=np.int16)[22:].astype(np.float32) / 32768.0
            loud = [round(float(20 * np.log10(np.sqrt(np.mean(pcm[i:i + 16000] ** 2)) + 1e-9)), 1)
                    for i in range(0, len(pcm), 16000)]
            lang = os.environ.get("SPEECH_LANG", "ko")          # "auto" = 영상마다 언어 자동 판별 (한국어·스페인어 섞인 여행)
            segs, info = model.transcribe(str(wav), language=None if lang == "auto" else lang, vad_filter=True,
                                       vad_parameters={"threshold": 0.35, "min_silence_duration_ms": 500},
                                       beam_size=1, condition_on_previous_text=False)
            rows = []
            for g in segs:
                t = g.text.strip()
                hangul = sum("가" <= ch <= "힣" for ch in t)
                if lang == "auto" and info.language != "ko":
                    ok = len(t) >= 6 and g.no_speech_prob < 0.6 and g.avg_logprob > -1.0 and not any(h in t for h in HALLUCINATIONS)
                else:
                    ok = hangul >= 2 and g.no_speech_prob < 0.75 and g.avg_logprob > -1.3 and not any(h in t for h in HALLUCINATIONS)
                rows.append({"start": round(g.start, 1), "end": round(g.end, 1), "text": t, "ok": ok,
                             "nsp": round(g.no_speech_prob, 2), "lp": round(g.avg_logprob, 2)})
        finally:
            src.unlink(missing_ok=True)
            wav.unlink(missing_ok=True)
        report.append({"name": f["name"], "length": round(length, 1), "lang": getattr(info, "language", "ko"),
                       "loud": loud, "segments": rows})
        kept = [r for r in rows if r["ok"]]
        print(f"{f['name']}: {length:.0f}초, 언어 {getattr(info, 'language', '?')}, 말소리 {len(kept)}/{len(rows)}")
        for r in kept:
            print(f"    {r['start']:6.1f}-{r['end']:6.1f}  {r['text']}")
    (out / "speech.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


def cmd_voicetest():
    out = ROOT / "vlog_sheets" / "voicetest"
    out.mkdir(parents=True, exist_ok=True)
    sample = ROOT / "prompts" / "voice_sample.txt"          # 시험할 문장 (없으면 기본 문장)
    text = sample.read_text(encoding="utf-8").strip() if sample.exists() else \
        "안녕하세요. 오늘은 칠레 북부, 안토파가스타에서 아타카마 거인을 지나 이키케까지 달려 보겠습니다."
    if os.environ.get("GOOGLE_TTS_API_KEY"):             # 구글 열쇠가 있으면 한국어 고급 목소리들을 하나씩 들어볼 수 있게
        voices = google_voices()
        print(f"구글 한국어 Chirp 3 HD 목소리 {len(voices)}개: " + ", ".join(f"{n}({g})" for n, g in voices))
        want = os.environ.get("VOICE_PICK", "").split()          # 들어볼 목소리 이름 일부(예: "Kore Puck"); 없으면 앞에서 3+3
        pick = ([v for v in voices if any(v[0].endswith("-" + w) for w in want)] if want else
                [v for v in voices if v[1] == "FEMALE"][:3] + [v for v in voices if v[1] == "MALE"][:3])
        for name, g in pick:
            wav = out / f"{name}.wav"
            d = google_tts(text, wav, name)
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-b:a", "128k", str(out / f"{name}_{g}.mp3")])
            wav.unlink()
            print(f"  {name} ({g}): {d:.1f}초")
        return
    wav = out / "voice.wav"
    dur = tts(text, wav)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-b:a", "128k", str(out / "voice.mp3")])
    wav.unlink()
    from faster_whisper import WhisperModel
    seg, _ = WhisperModel("small", device="cpu", compute_type="int8").transcribe(str(out / "voice.mp3"), language="ko")
    back = " ".join(s.text.strip() for s in seg)
    (out / "result.txt").write_text(f"원문: {text}\n받아쓰기: {back}\n길이: {dur:.1f}초\n", encoding="utf-8")
    print(f"원문: {text}\n받아쓰기: {back}\n길이: {dur:.1f}초")


# ── 편집 ───────────────────────────────────────────────────────────────────────

_whisper = None


def speech_spans(src: Path, has_audio: bool) -> list:
    """영상 속 실제 사람 말소리 구간 [(시작, 끝, 글)…]. 음성 인식으로 확인해 바람·잡음은 뺀다."""
    global _whisper
    if not has_audio:
        return []
    from faster_whisper import WhisperModel
    if _whisper is None:
        _whisper = WhisperModel("small", device="cpu", compute_type="int8")
    wav = src.with_suffix(".16k.wav")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
    try:
        segs, _ = _whisper.transcribe(str(wav), vad_filter=True, beam_size=1,
                                      condition_on_previous_text=False)
        out = []
        for g in segs:
            text = g.text.strip()
            if g.no_speech_prob < 0.5 and g.avg_logprob > -1.0 and len(text) >= 2:
                if out and g.start - out[-1][1] < 0.8:   # 가까운 말은 한 구간으로
                    out[-1] = (out[-1][0], g.end, out[-1][2] + " " + text)
                else:
                    out.append((g.start, g.end, text))
        return out
    finally:
        wav.unlink(missing_ok=True)


def choose_window(length: float, want: float, spans: list, start_hint: float | None) -> float:
    """잘라 쓸 구간의 시작점. 지정값 > 목소리 구간 > 가운데."""
    want = min(want, length)
    if start_hint is not None:
        return max(0.0, min(start_hint, length - want))
    if spans:
        s0 = max(0.0, spans[0][0] - 0.7)
        return min(s0, max(0.0, length - want))
    return max(0.0, (length - want) / 2)


def make_video_part(src: Path, out: Path, start: float, dur: float) -> None:
    vf = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,"
          f"fps={FPS},setsar=1,fade=in:d=0.35,fade=out:st={dur - 0.35:.2f}:d=0.35[v]")
    has_audio = any(s["codec_type"] == "audio" for s in probe(src)["streams"])
    if has_audio:
        af = (f";[0:a]aresample=48000,aformat=channel_layouts=stereo,highpass=f=100,"
              f"afade=in:d=0.3,afade=out:st={dur - 0.3:.2f}:d=0.3[a]")
        extra, amap = [], "[a]"
    else:
        af, extra, amap = "", ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"], "1:a"
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-i", str(src), *extra,
         "-filter_complex", vf + af, "-map", "[v]", "-map", amap, "-t", f"{dur:.2f}", *ENC, str(out)])


def make_photo_part(src: Path, out: Path, dur: float, i: int) -> None:
    """사진은 자르거나 흐리게 하지 않고 원본 그대로 가운데에 (남는 곳은 검은색)."""
    from PIL import Image, ImageOps
    import pillow_heif
    pillow_heif.register_heif_opener()
    img = out.with_suffix(".jpg")
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        canvas = Image.new("RGB", (W, H), "black")
        fg = ImageOps.contain(im, (W, H), Image.LANCZOS)
        canvas.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
        canvas.save(img, quality=95)
    run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(img),
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-filter_complex",
         f"[0:v]fps={FPS},format=yuv420p,setsar=1,fade=in:d=0.35,fade=out:st={dur - 0.35:.2f}:d=0.35[v]",
         "-map", "[v]", "-map", "1:a", "-t", f"{dur:.2f}", *ENC, str(out)])
    img.unlink(missing_ok=True)


def sentences(text: str) -> list:
    return [s.strip() for s in re.split(r"(?<=[.!?。])\s+", text.strip()) if s.strip()]


def write_ass(out: Path, title: str, lowers: list, subs: list):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Title,Noto Sans CJK KR,96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,2,0,1,4,3,5,80,80,0,1
Style: Lower,Noto Sans CJK KR,44,&H00FFFFFF,&H00FFFFFF,&H00000000,&H9A1A1208,1,0,0,0,100,100,1,0,3,14,0,1,70,70,150,1
Style: Sub,Noto Sans CJK KR,42,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,3,1,2,160,160,48,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    c = lambda s: s.replace("{", "(").replace("}", ")").replace("\n", "\\N")
    ev = [f"Dialogue: 2,{ass_time(0.4)},{ass_time(4.6)},Title,,0,0,0,,{{\\fad(700,700)}}{c(title)}"]
    for a, b, t in lowers:
        ev.append(f"Dialogue: 1,{ass_time(a)},{ass_time(b)},Lower,,0,0,0,,{{\\fad(400,400)}}{c(t)}")
    for a, b, t in subs:
        ev.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Sub,,0,0,0,,{{\\fad(120,120)}}{c(t)}")
    out.write_text(head + "\n".join(ev) + "\n", encoding="utf-8")


def between(spans: list) -> str:
    return "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in spans) or "0"


def file_no(name: str) -> int:
    m = re.search(r"(\d+)", name)
    return int(m.group(1)) if m else 0


def plan_items(plan: dict, files: list) -> list:
    """파일 이름 번호순으로 정렬하고 장(from~to 번호)에 나눠 담는다. skip은 뺀다."""
    skip = set(plan.get("skip", []))
    media = sorted((f for f in files if kind(f["name"]) in ("photo", "video") and f["name"] not in skip),
                   key=lambda f: (file_no(f["name"]), f["name"]))
    sections = []
    for sec in plan["sections"]:
        lo, hi = sec["from"], sec["to"]
        sections.append([f for f in media if lo <= file_no(f["name"]) <= hi])
    used = {f["name"] for grp in sections for f in grp}
    left = [f["name"] for f in media if f["name"] not in used]
    if left:
        print(f"⚠️ 어느 장에도 안 들어간 파일: {left}")
    return sections


def cmd_build(name: str, plan_path: Path, privacy: str, upload: bool):
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    folder, files = list_media(name)
    by_name = {f["name"]: f for f in files}
    music_name = plan["music"]
    if music_name not in by_name:
        raise RuntimeError(f"배경음악 '{music_name}'이 폴더에 없음")
    WORK.mkdir(parents=True, exist_ok=True)
    music = drive_fetch.download(by_name[music_name]["id"], WORK / "music.mp3")
    music_len = float(probe(music)["format"]["duration"])
    target = min(float(plan.get("target_max", 330)), max(float(plan.get("target_min", 320)), music_len - 3))
    photo_sec = float(plan.get("photo_sec", 2.8))
    print(f"배경음악 {music_len:.0f}초 → 목표 길이 {target:.0f}초")
    groups = plan_items(plan, files)

    # 1차: 영상마다 길이·실제 말소리 구간 조사 (받고 → 조사 → 삭제)
    info = {}
    for grp in groups:
        for f in grp:
            if kind(f["name"]) != "video":
                continue
            src = drive_fetch.download(f["id"], WORK / "src" / f["name"])
            try:
                pr = probe(src)
                length = float(pr["format"]["duration"])
                has_audio = any(x["codec_type"] == "audio" for x in pr["streams"])
                spans = speech_spans(src, has_audio)
            finally:
                src.unlink(missing_ok=True)
            info[f["name"]] = {"length": length, "spans": spans}
            talk = " / ".join(t for _, _, t in spans)[:80]
            print(f"  조사 {f['name']}: {length:.0f}초, 말소리 {len(spans)}구간 {talk}")

    # 2) 길이 배분: 사진은 한 장에 한 번 photo_sec초, 말소리 영상은 말이 끝날 때까지(최대 speech_max),
    #    나머지 영상이 남은 시간을 나눠 가짐
    speech_max = float(plan.get("speech_max", 16))
    base_min, base_max = 3.0, float(plan.get("scene_max", 12))
    fixed, flex = {}, []
    for grp in groups:
        for f in grp:
            n = f["name"]
            if kind(n) == "photo":
                fixed[n] = photo_sec
                continue
            L = info[n]["length"] - 0.3
            sp = info[n]["spans"]
            if sp:
                fixed[n] = min(L, max(4.0, sp[-1][1] - max(0.0, sp[0][0] - 0.7) + 0.8), speech_max)
            else:
                flex.append(n)
    remain = target - sum(fixed.values())
    durs = dict(fixed)
    if flex:
        cap = {n: min(info[n]["length"] - 0.3, base_max) for n in flex}
        each = remain / len(flex)
        for _ in range(8):
            free = [n for n in flex if base_min <= each <= cap[n]] or flex
            for n in flex:
                durs[n] = max(base_min, min(cap[n], each))
            diff = target - sum(durs.values())
            if abs(diff) < 0.5:
                break
            room = [n for n in flex if (diff > 0 and durs[n] < cap[n]) or (diff < 0 and durs[n] > base_min)]
            if not room:
                break
            each += diff / len(room)
    if sum(durs.values()) > target + 2:   # 그래도 길면 말소리 영상을 비율대로 줄임
        over = sum(durs.values()) - target
        sp_names = [n for n in fixed if kind(n) == "video"]
        tot = sum(durs[n] for n in sp_names) or 1
        for n in sp_names:
            durs[n] = max(4.0, durs[n] - over * durs[n] / tot)

    # 3) 장별 내레이션
    narr = []
    for i, sec in enumerate(plan["sections"]):
        wav = WORK / f"narr_{i:02d}.wav"
        narr.append(tts(sec["narration"], wav) if sec.get("narration") else 0.0)
        print(f"내레이션 {i + 1}: {narr[-1]:.1f}초")

    # 4) 조각 만들기 (다시 받고 → 자르고 → 삭제)
    parts, t, n = [], 0.0, 0
    speech, sec_ranges = [], []
    for i, grp in enumerate(groups):
        s0 = t
        sec_speech = []
        for f in grp:
            dur = durs[f["name"]]
            src = drive_fetch.download(f["id"], WORK / "src" / f["name"])
            out = WORK / "parts" / f"{n:04d}.mp4"
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                if kind(f["name"]) == "video":
                    meta = info[f["name"]]
                    dur = min(dur, meta["length"] - 0.2)
                    if dur < 1.5:
                        continue
                    st = choose_window(meta["length"], dur, meta["spans"], None)
                    make_video_part(src, out, st, dur)
                    for a, b, _ in meta["spans"]:
                        a2, b2 = max(a, st), min(b, st + dur)
                        if b2 - a2 > 0.4:
                            sec_speech.append((t + a2 - st, t + b2 - st))
                else:
                    make_photo_part(src, out, dur, n)
            except RuntimeError as e:
                print(f"⚠️ 건너뜀 {f['name']}: {str(e)[:200]}")
                continue
            finally:
                src.unlink(missing_ok=True)
            parts.append(out)
            print(f"  [{i + 1}] {kind(f['name']):5s} {dur:5.1f}s {f['name']}")
            t += dur
            n += 1
        speech += sec_speech
        sec_ranges.append((s0, t, sec_speech))
    total = t
    print(f"총 {total / 60:.2f}분 ({total:.0f}초), 조각 {len(parts)}개, 말소리 구간 {len(speech)}개")

    listing = WORK / "parts.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    joined = WORK / "joined.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined)])
    for p in parts:
        p.unlink(missing_ok=True)

    # 5) 내레이션 배치: 장 안에서 현장 말소리와 겹치지 않는 첫 빈자리에
    narr_spans, lowers, subs, chapters, inputs, delays = [], [], [], [], [], []
    for i, sec in enumerate(plan["sections"]):
        s0, s1, sp = sec_ranges[i]
        chapters.append((s0, sec.get("chapter", "")))
        if sec.get("caption"):
            lowers.append((s0 + 0.5, min(s1, s0 + 6.5), sec["caption"]))
        if narr[i] <= 0:
            continue
        ns = s0 + 1.0
        for a, b in sorted(sp):
            if a >= ns + narr[i] + 0.3:
                break
            if b > ns - 0.3:
                ns = b + 0.4
        if ns + narr[i] > s1 + 1.0:   # 빈자리가 없으면 장 시작에 (현장 소리는 낮아짐)
            ns = s0 + 1.0
        narr_spans.append((ns, ns + narr[i]))
        inputs.append(WORK / f"narr_{i:02d}.wav")
        delays.append(ns)
        ss = sentences(sec["narration"])
        total_chars = sum(len(x) for x in ss) or 1
        c = ns
        for x in ss:
            d = narr[i] * len(x) / total_chars
            subs.append((c, c + d, x))
            c += d
    ass = WORK / "subs.ass"
    write_ass(ass, plan["title_card"], lowers, subs)

    # 6) 소리: 현장 말소리 → 음악 크게 낮춤, 내레이션 → 음악·현장 소리 낮춤
    sp, nr = between(speech), between(narr_spans)
    fade_st = max(total - 5, 0)
    graph = [
        f"[0:v]subtitles='{str(ass)}',fade=out:st={fade_st:.2f}:d=4[v]",
        f"[0:a]volume='if({nr},0.25,if({sp},1.5,0.35))':eval=frame[orig]",
        f"[1:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{total:.2f},"
        f"volume='if({sp}+{nr},0.12,0.7)':eval=frame,afade=in:d=2,afade=out:st={fade_st:.2f}:d=5[m]",
    ]
    mix = ["[orig]", "[m]"]
    cmd_in = ["-i", str(joined), "-i", str(music)]
    for k, (wav, d) in enumerate(zip(inputs, delays)):
        cmd_in += ["-i", str(wav)]
        ms = int(d * 1000)
        graph.append(f"[{k + 2}:a]adelay={ms}|{ms}[n{k}]")
        mix.append(f"[n{k}]")
    graph.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0,alimiter=limit=0.95[a]")
    final = WORK / "final.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", *cmd_in, "-filter_complex", ";".join(graph),
         "-map", "[v]", "-map", "[a]", "-t", f"{total:.2f}", "-movflags", "+faststart",
         "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", str(final)])
    print(f"완성: {final} ({final.stat().st_size / 1e6:.0f}MB, {total / 60:.2f}분)")
    if not upload:
        return None

    chap = "\n".join(f"{int(x // 60):02d}:{int(x % 60):02d} {c}" for x, c in chapters if c)
    meta = {
        "title": plan["youtube_title"][:100],
        "description": (plan["youtube_description"].strip() + "\n\n" + chap + "\n\n"
                        "🎧 배경음악: Suno AI로 만든 곡 / 내레이션: AI 음성\n\n" + plan.get("hashtags", ""))[:5000],
        "tags": plan.get("tags", []),
        "categoryId": "19",
    }
    vid = youtube_upload.upload(final, meta, privacy)
    if privacy == "public":
        print(f"공개 범위 확인: {youtube_upload.set_privacy(vid, 'public')}")
    res = youtube_upload.verify(vid, privacy, timeout=1800)
    url = f"https://youtu.be/{vid}"
    print(f"업로드 완료: {meta['title']} → {url}")
    print(f"검수 통과: {res['privacy']}, 길이 {res['duration']}")
    rec = ROOT / "travel_uploaded.json"
    data = json.loads(rec.read_text(encoding="utf-8")) if rec.exists() else {}
    data[f"{folder} (vlog {time.strftime('%Y-%m-%d')})"] = url
    rec.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return url


def main():
    ap = argparse.ArgumentParser(description="여행 브이로그 편집")
    ap.add_argument("mode", choices=["analyze", "voicetest", "build", "speech"])
    ap.add_argument("folder", nargs="?", default="")
    ap.add_argument("--plan", type=Path)
    ap.add_argument("--privacy", default="public", choices=["private", "unlisted", "public"])
    ap.add_argument("--no-upload", action="store_true")
    a = ap.parse_args()
    if a.mode == "analyze":
        cmd_analyze(a.folder)
    elif a.mode == "voicetest":
        cmd_voicetest()
    elif a.mode == "speech":
        speech_report(a.folder)
    else:
        cmd_build(a.folder, a.plan, a.privacy, not a.no_upload)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print(f"❌ {e}", file=sys.stderr)
        sys.exit(1)
