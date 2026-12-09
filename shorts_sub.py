"""
shorts_sub.py — 영상 1개 → 다국어 가사 자막 + 우측 상단 스토리 요약 → 유튜브 쇼츠
=====================================================================
  analyze <폴더 이름 일부> : 영상 정보, 장면 화면 모음(2초 간격), 가사 받아쓰기(구간마다 언어 판별)
                             → shorts_sheets/<영상 이름>/ (브랜치 vlog-sheets 로 올림)
  build   --plan <json>    : 계획대로 자막을 입혀 세로(1080×1920) 쇼츠로 만들어 업로드

계획 JSON:
  {"folder": "갱스터", "file": "....mov", "title": "...", "description": "...", "hashtags": "...", "tags": [...],
   "lyrics": [[시작, 끝, "가사", "언어코드"], ...],         # 화면 아래 가사 자막 (원어 그대로)
   "summary": [[시작, 끝, "요약 문구"], ...],              # 화면 우측 상단 스토리 요약
   "privacy": "public"}
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

import drive_fetch
import youtube_upload
from travel_edit import ass_time, probe, run
from vlog_edit import kind

ROOT = Path(__file__).parent
WORK = ROOT / "work" / "shorts_sub"
SW, SH = 1080, 1920


def find_video(folder: str, file: str | None = None) -> dict:
    f = drive_fetch.find_folder(folder)
    vids = [x for x in drive_fetch.list_tree(f["id"]) if kind(x["name"]) == "video"]
    if file:
        vids = [x for x in vids if x["name"] == file]
    if not vids:
        raise RuntimeError(f"'{folder}' 폴더에 영상이 없음")
    return vids[0]


def analyze(folder: str):
    from PIL import Image, ImageDraw, ImageOps
    from faster_whisper import WhisperModel
    v = find_video(folder)
    WORK.mkdir(parents=True, exist_ok=True)
    src = drive_fetch.download(v["id"], WORK / v["name"])
    info = probe(src)
    vs = next(s for s in info["streams"] if s["codec_type"] == "video")
    dur = float(info["format"]["duration"])
    out = ROOT / "shorts_sheets" / Path(v["name"]).stem
    out.mkdir(parents=True, exist_ok=True)

    # 장면 화면 모음 (2초마다)
    frames = []
    for k, t in enumerate(np.arange(0.5, dur, 2.0)):
        fp = WORK / f"f{k:03d}.jpg"
        run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1",
             "-vf", "scale=360:-2", str(fp)])
        frames.append((t, fp))
    cols, cw, ch = 6, 360, 0
    with Image.open(frames[0][1]) as im:
        ch = im.height
    for n in range(0, len(frames), 18):
        part = frames[n:n + 18]
        rows = (len(part) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * cw, rows * (ch + 26)), "black")
        d = ImageDraw.Draw(sheet)
        for i, (t, fp) in enumerate(part):
            x, y = i % cols * cw, i // cols * (ch + 26)
            with Image.open(fp) as im:
                sheet.paste(im, (x, y))
            d.text((x + 6, y + ch + 4), f"{t:5.1f}s", fill="white")
        sheet.save(out / f"sheet_{n // 18 + 1:02d}.jpg", quality=85)

    # 가사: 구간마다 언어를 따로 판별해서 받아쓰기
    wav = WORK / "audio16k.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
    audio = np.fromfile(wav, dtype=np.int16)[22:].astype(np.float32) / 32768.0
    model = WhisperModel("medium", device="cpu", compute_type="int8")
    try:
        segs, _ = model.transcribe(audio, multilingual=True, vad_filter=True, beam_size=5,
                                   condition_on_previous_text=False)
    except TypeError:   # multilingual 옵션이 없는 버전
        segs, _ = model.transcribe(audio, vad_filter=True, beam_size=5, condition_on_previous_text=False)
    rows = []
    for g in segs:
        piece = audio[int(g.start * 16000):int(g.end * 16000)]
        lang, prob, cands = "?", 0.0, []
        if len(piece) > 16000 * 0.8:
            try:
                lang, prob, allp = model.detect_language(piece)
                cands = [(l, p) for l, p in allp[:3] if p >= 0.08]
            except Exception:
                pass
        # 후보 언어마다 그 언어로 다시 받아쓰기 (첫 받아쓰기가 다른 언어로 번역해 버리는 경우가 있어서)
        alt = {}
        for l, _ in cands:
            try:
                ss, _ = model.transcribe(piece, language=l, beam_size=5, condition_on_previous_text=False)
                alt[l] = " ".join(x.text.strip() for x in ss)
            except Exception as e:
                alt[l] = f"(오류 {e})"
        rows.append({"start": round(g.start, 2), "end": round(g.end, 2), "text": g.text.strip(),
                     "lang": lang, "lang_prob": round(float(prob), 2), "nsp": round(g.no_speech_prob, 2),
                     "candidates": [[l, round(float(p), 2)] for l, p in cands], "by_lang": alt})
        print(f"{g.start:6.2f}-{g.end:6.2f} [{lang} {prob:.2f}] {g.text.strip()}")
        for l, t2 in alt.items():
            print(f"            {l}: {t2}")
    meta = {"name": v["name"], "duration": dur, "width": vs.get("width"), "height": vs.get("height"),
            "rotation": vs.get("side_data_list", [{}])[0].get("rotation") if vs.get("side_data_list") else None,
            "segments": rows}
    (out / "analysis.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"길이 {dur:.1f}초, {vs.get('width')}x{vs.get('height')}, 가사 {len(rows)}구간 → {out}")


def write_ass(out: Path, lyrics: list, summary: list):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {SW}
PlayResY: {SH}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Lyric,Noto Sans CJK KR,50,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,1,0,0,0,100,100,0,0,1,4,2,2,60,60,105,1
Style: Lang,Noto Sans CJK KR,30,&H0000D7FF,&H0000D7FF,&H00000000,&H90000000,1,0,0,0,100,100,0,0,1,3,1,2,60,60,225,1
Style: Summary,Noto Sans CJK KR,40,&H00FFFFFF,&H00FFFFFF,&H00000000,&HA0000000,1,0,0,0,100,100,0,0,3,12,0,7,40,180,48,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    c = lambda s: s.replace("{", "(").replace("}", ")").replace("\n", "\\N")
    names = {"ko": "한국어", "en": "English", "es": "Español", "ja": "日本語", "zh": "中文", "fr": "Français",
             "pt": "Português", "it": "Italiano", "de": "Deutsch", "ru": "Русский", "ar": "العربية", "hi": "हिन्दी"}
    ev = []
    for a, b, text, lang in lyrics:
        ev.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Lyric,,0,0,0,,{{\\fad(120,120)}}{c(text)}")
        if lang:
            ev.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Lang,,0,0,0,,{c(names.get(lang, lang))}")
    for a, b, text in summary:
        ev.append(f"Dialogue: 1,{ass_time(a)},{ass_time(b)},Summary,,0,0,0,,{{\\fad(300,300)}}{c(text)}")
    out.write_text(head + "\n".join(ev) + "\n", encoding="utf-8")


def build(plan_path: Path, upload: bool):
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    v = find_video(plan["folder"], plan.get("file"))
    WORK.mkdir(parents=True, exist_ok=True)
    src = drive_fetch.download(v["id"], WORK / v["name"])
    dur = min(float(probe(src)["format"]["duration"]), 180.0)   # 쇼츠는 3분 이내
    ass = WORK / "subs.ass"
    write_ass(ass, plan["lyrics"], plan["summary"])
    out = WORK / "short.mp4"
    # 세로 1080×1920: 원본 비율 그대로 가운데(남는 곳 검은색), 그 위에 자막
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-t", f"{dur:.2f}",
         "-vf", f"scale={SW}:{SH}:force_original_aspect_ratio=decrease,pad={SW}:{SH}:(ow-iw)/2:(oh-ih)/2:black,"
                f"setsar=1,subtitles='{ass}'",
         "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])
    print(f"완성: {out} ({out.stat().st_size / 1e6:.0f}MB, {dur:.1f}초)")
    if not upload:
        return
    title = plan["title"] if "#shorts" in plan["title"].lower() else f"{plan['title']} #Shorts"
    meta = {"title": title[:100],
            "description": (plan["description"].strip() + "\n\n" + plan.get("hashtags", ""))[:5000],
            "tags": plan.get("tags", []), "categoryId": plan.get("categoryId", "10"),
            "synthetic": bool(plan.get("synthetic", False))}
    privacy = plan.get("privacy", "public")
    vid = youtube_upload.upload(out, meta, privacy)
    if privacy == "public":
        print(f"공개 범위 확인: {youtube_upload.set_privacy(vid, 'public')}")
    res = youtube_upload.verify(vid, privacy, timeout=1200)
    print(f"업로드 완료: {meta['title']} → https://youtube.com/shorts/{vid}")
    print(f"검수 통과: {res['privacy']}, 길이 {res['duration']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["analyze", "build"])
    ap.add_argument("folder", nargs="?", default="")
    ap.add_argument("--plan", type=Path)
    ap.add_argument("--no-upload", action="store_true")
    a = ap.parse_args()
    analyze(a.folder) if a.mode == "analyze" else build(a.plan, not a.no_upload)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print(f"❌ {e}", file=sys.stderr)
        sys.exit(1)
