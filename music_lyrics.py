"""
music_lyrics.py — 폴더 속 배경음악(mp3)의 노래 가사를 시간과 함께 받아쓰기
결과: vlog_sheets/<폴더>/lyrics.json (단어 단위 시각 포함)  — 자막 타이밍 맞추는 데 사용
사용법: python music_lyrics.py <폴더 이름 일부> [언어 es]
"""
import json
import sys
from pathlib import Path

import drive_fetch
from travel_edit import probe

ROOT = Path(__file__).parent


def main(name: str, lang: str = "es"):
    folder = drive_fetch.find_folder(name)
    mp3s = [f for f in drive_fetch.list_tree(folder["id"]) if f["name"].lower().endswith((".mp3", ".m4a", ".wav"))]
    if not mp3s:
        raise SystemExit("❌ 폴더에 mp3 없음")
    out = ROOT / "vlog_sheets" / folder["name"]
    out.mkdir(parents=True, exist_ok=True)
    from faster_whisper import WhisperModel
    model = WhisperModel("medium", device="cpu", compute_type="int8")
    result = {}
    for f in mp3s:
        p = drive_fetch.download(f["id"], ROOT / "work" / "lyrics" / f["name"])
        dur = float(probe(p)["format"]["duration"])
        segs, _ = model.transcribe(str(p), language=lang, beam_size=5, word_timestamps=True,
                                   vad_filter=False, condition_on_previous_text=False)
        rows = []
        for s in segs:
            rows.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip(),
                         "words": [[round(w.start, 2), round(w.end, 2), w.word] for w in (s.words or [])]})
            print(f"{s.start:7.2f}-{s.end:7.2f} {s.text.strip()}")
        result[f["name"]] = {"duration": dur, "segments": rows}
        print(f"== {f['name']} 길이 {dur:.1f}초")
    (out / "lyrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
