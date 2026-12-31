"""
vlog_story.py — 스토리형 여행 브이로그 (훅 인트로 + 장면 계획 + 자막 이야기 + 잔잔한 배경음악)
======================================================================================
계획 JSON(travel/vlog/*_story.json)에 적힌 그대로 만든다. 사람이 영상 말소리 보고서(speech.json)를 보고
영상마다 쓸 구간(start, dur)과 화면에 띄울 말(say)을 정해 둔 계획이다.

  - 인트로(훅): 하이라이트 빠른 컷 → 사진 콜라주가 천천히 회전하며 들어왔다가 오른쪽으로 하나씩 빠지며 본편 시작
  - 비슷한 사진은 한 화면(콜라주)에 묶음. 사진은 자르거나 흐리게 하지 않음 (남는 곳은 검은색)
  - 이야기는 목소리 없이 화면 아래 자막으로 계속
  - 배경음악은 처음부터 끝까지 끊기지 않게 잔잔히. 영상 속 내 목소리가 나올 때만 부드럽게 조금 낮춤
  - 바람 소리는 없애지 않고 줄임 (저역 차단 + 잡음 감소 + 말 없는 구간은 소리 낮춤)
  - 끝: 화면이 천천히 어두워지고 음악도 천천히 사라짐

사용법:
    python vlog_story.py <폴더 이름 일부> --plan travel/vlog/x_story.json [--privacy public] [--no-upload]
"""

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

import drive_fetch
import youtube_upload
from travel_edit import ENC, FPS, H, W, ass_time, probe, run
from vlog_edit import kind, list_media

ROOT = Path(__file__).parent
WORK = ROOT / "work" / "story"
FONTS = ["/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
         "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "/usr/share/fonts/opentype/unifont/unifont.otf"]


def font(size: int):
    from PIL import ImageFont
    for f in FONTS:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def open_image(path: Path):
    from PIL import Image, ImageOps
    import pillow_heif
    pillow_heif.register_heif_opener()
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).convert("RGB")


def collage(paths: list, size=(W, H), gap=16, tones: dict | None = None):
    """사진 여러 장을 한 화면에. 각 사진은 원본 비율 그대로(자르지 않음), 남는 곳은 검은색."""
    from PIL import Image, ImageOps
    imgs = [open_image(p) for p in paths]
    imgs = [tone(im, tones[p.name]) if p.name in (tones or {}) else im for im, p in zip(imgs, paths)]
    n = len(imgs)
    cols = n if n <= 3 else math.ceil(n / 2)
    rows = math.ceil(n / cols)
    cw, ch = (size[0] - gap * (cols + 1)) // cols, (size[1] - gap * (rows + 1)) // rows
    canvas = Image.new("RGB", size, "black")
    for i, im in enumerate(imgs):
        r, c = divmod(i, cols)
        in_row = min(cols, n - r * cols)
        x0 = (size[0] - (in_row * cw + (in_row - 1) * gap)) // 2   # 마지막 줄 가운데 정렬
        fg = ImageOps.contain(im, (cw, ch), Image.LANCZOS)
        x = x0 + c * (cw + gap) + (cw - fg.width) // 2
        y = gap + r * (ch + gap) + (ch - fg.height) // 2 + (size[1] - (rows * ch + (rows + 1) * gap)) // 2
        canvas.paste(fg, (x, y))
    return canvas


def still_part(img, out: Path, dur: float, punch: bool = False):
    """사진 한 화면. punch=True면 검은 깜빡임 없이 살짝 확대되는 인트로용 컷."""
    jpg = out.with_suffix(".jpg")
    img.save(jpg, quality=95)
    look = (f"scale=w='iw*(1+0.07*t/{dur:.2f})':h='ih*(1+0.07*t/{dur:.2f})':eval=frame,crop={W}:{H}" if punch
            else f"fade=in:d=0.35,fade=out:st={dur - 0.35:.2f}:d=0.35")
    run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(jpg),
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-filter_complex",
         f"[0:v]fps={FPS},{look},format=yuv420p,setsar=1[v]",
         "-map", "[v]", "-map", "1:a", "-t", f"{dur:.2f}", *ENC, str(out)])
    jpg.unlink(missing_ok=True)


def video_part(src: Path, out: Path, start: float, dur: float, punch: bool = False, fade: float = 0.35,
               rotate: str = ""):
    """원본 비율 그대로(검은 여백). rotate="ccw"/"cw"는 옆으로 누워 찍힌 영상을 바로 세움. 소리: 저역 차단 + 잡음(바람) 줄임. punch=True면 살짝 확대되는 인트로용 컷."""
    zoom = (f",scale=w='iw*(1+0.07*t/{dur:.2f})':h='ih*(1+0.07*t/{dur:.2f})':eval=frame,crop={W}:{H}"
            if punch else "")
    turn = {"ccw": "transpose=2,", "cw": "transpose=1,"}.get(rotate, "")
    vf = (f"[0:v]{turn}scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,"
          f"setsar=1{zoom},fps={FPS},format=yuv420p")
    vf += f",fade=in:d={fade},fade=out:st={dur - fade:.2f}:d={fade}[v]" if fade > 0 else "[v]"
    has_audio = any(s["codec_type"] == "audio" for s in probe(src)["streams"])
    if has_audio:
        af = (f";[0:a]aresample=48000,aformat=channel_layouts=stereo,highpass=f=130,afftdn=nr=12:nf=-35,"
              f"afade=in:d=0.25,afade=out:st={dur - 0.25:.2f}:d=0.25[a]")
        extra, amap = [], "[a]"
    else:
        af, extra, amap = "", ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"], "1:a"
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-i", str(src), *extra,
         "-filter_complex", vf + af, "-map", "[v]", "-map", amap, "-t", f"{dur:.2f}", *ENC, str(out)])


def clips_part(clips: list, out: Path, dur: float, punch: bool = False):
    """세로 영상 2~3개를 자르지 않고 나란히 한 화면에. clips: [(파일, 시작 초)]. 소리는 첫 영상 것만 작게."""
    n, gap = len(clips), 24
    cw = (W - gap * (n + 1)) // n // 2 * 2
    ins, vf = [], ""
    for i, (src, start) in enumerate(clips):
        ins += ["-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-i", str(src)]
        vf += (f"[{i}:v]scale={cw}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
               f"setsar=1,fps={FPS},format=yuv420p,tpad=stop_mode=clone:stop_duration=1[c{i}];")
    sizes = []
    for src, _ in clips:
        v = next(x for x in probe(src)["streams"] if x["codec_type"] == "video")
        w0, h0 = int(v["width"]), int(v["height"])
        if any(abs(int(d.get("rotation", 0))) % 180 == 90 for d in v.get("side_data_list", [])):
            w0, h0 = h0, w0
        k = min(cw / w0, H / h0)
        sizes.append((round(w0 * k), round(h0 * k)))
    x = (W - sum(a for a, _ in sizes) - gap * (n - 1)) // 2
    vf += f"color=black:s={W}x{H}:r={FPS}:d={dur:.2f}[b0];"
    for i, (w1, h1) in enumerate(sizes):
        vf += f"[b{i}][c{i}]overlay={x}:{(H - h1) // 2}[b{i + 1}];"
        x += w1 + gap
    look = (f"scale=w='iw*(1+0.07*t/{dur:.2f})':h='ih*(1+0.07*t/{dur:.2f})':eval=frame,crop={W}:{H}" if punch
            else f"fade=in:d=0.35,fade=out:st={dur - 0.35:.2f}:d=0.35")
    vf += f"[b{n}]{look},format=yuv420p,setsar=1[v];"
    if any(x["codec_type"] == "audio" for x in probe(clips[0][0])["streams"]):
        vf += (f"[0:a]aresample=48000,aformat=channel_layouts=stereo,highpass=f=130,afftdn=nr=12:nf=-35,"
               f"afade=in:d=0.25,afade=out:st={dur - 0.25:.2f}:d=0.25,apad[a]")
    else:
        vf += "anullsrc=r=48000:cl=stereo[a]"
    run(["ffmpeg", "-y", "-loglevel", "error", *ins, "-filter_complex", vf, "-map", "[v]", "-map", "[a]",
         "-t", f"{dur:.2f}", *ENC, str(out)])


def shown_size(src: Path) -> tuple:
    """화면에 보이는 가로·세로 (세로로 찍은 영상의 회전 정보 반영)."""
    v = next(x for x in probe(src)["streams"] if x["codec_type"] == "video")
    w0, h0 = int(v["width"]), int(v["height"])
    if any(abs(int(d.get("rotation", 0))) % 180 == 90 for d in v.get("side_data_list", [])):
        w0, h0 = h0, w0
    return w0, h0


def split_part(photos: list, src: Path, out: Path, start: float, dur: float, tones: dict | None = None,
               each: float = 3.0, cross: float = 0.6):
    """왼쪽: 사진이 each초마다 스르르 바뀜 / 오른쪽: 세로 영상이 계속 재생. 사진도 영상도 자르지 않는다."""
    from PIL import Image, ImageOps
    gap = 24
    w0, h0 = shown_size(src)
    k = min((W * 0.5) / w0, H / h0)
    vw, vh = round(w0 * k / 2) * 2, round(h0 * k / 2) * 2
    room = W - vw - gap * 3                                          # 사진이 쓸 수 있는 폭
    fit = []
    for p in photos:
        im = open_image(p)
        if p.name in (tones or {}):
            im = tone(im, tones[p.name])
        fit.append(ImageOps.contain(im, (room, H), Image.LANCZOS))
    pw = max(im.width for im in fit) // 2 * 2
    x0 = (W - pw - gap - vw) // 2 // 2 * 2                           # 사진+영상 묶음을 가운데로
    n = min(len(fit), max(1, int((dur + 0.5) // each)))              # 한 장이 each초보다 짧아지지 않게
    if n < len(fit):
        print(f"    ⚠️ 장면이 짧아 사진 {len(fit)}장 중 {n}장만 사용")
    step = dur / n
    ins, vf = [], ""
    for i, im in enumerate(fit[:n]):
        card = Image.new("RGB", (pw, H), "black")
        card.paste(im, ((pw - im.width) // 2, (H - im.height) // 2))
        jpg = out.with_name(f"{out.stem}_{i}.jpg")
        card.save(jpg, quality=95)
        ins += ["-loop", "1", "-framerate", str(FPS), "-t", f"{step + cross:.3f}", "-i", str(jpg)]
        vf += f"[{i}:v]fps={FPS},format=yuv420p,setsar=1,settb=AVTB[p{i}];"
    last = "p0"
    for i in range(1, n):
        vf += f"[{last}][p{i}]xfade=transition=fade:duration={cross}:offset={step * i:.3f}[q{i}];"
        last = f"q{i}"
    ins += ["-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-i", str(src)]
    vf += (f"[{n}:v]scale={vw}:{vh},setsar=1,fps={FPS},format=yuv420p,tpad=stop_mode=clone:stop_duration=2[r];"
           f"color=black:s={W}x{H}:r={FPS}:d={dur:.2f}[b];[b][{last}]overlay={x0}:0:eof_action=repeat[b1];"
           f"[b1][r]overlay={x0 + pw + gap}:{(H - vh) // 2}:eof_action=repeat,"
           f"fade=in:d=0.35,fade=out:st={dur - 0.35:.2f}:d=0.35,format=yuv420p,setsar=1[v];")
    if any(x["codec_type"] == "audio" for x in probe(src)["streams"]):
        vf += (f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,highpass=f=130,afftdn=nr=12:nf=-35,"
               f"afade=in:d=0.25,afade=out:st={dur - 0.25:.2f}:d=0.25,apad[a]")
    else:
        vf += "anullsrc=r=48000:cl=stereo[a]"
    run(["ffmpeg", "-y", "-loglevel", "error", *ins, "-filter_complex", vf, "-map", "[v]", "-map", "[a]",
         "-t", f"{dur:.2f}", *ENC, str(out)])
    for i in range(n):
        out.with_name(f"{out.stem}_{i}.jpg").unlink(missing_ok=True)


def say_chunks(text: str, a: float, b: float, size: int = 38) -> list:
    """긴 나레이션 자막을 문장 단위로 나눠 목소리 흐름에 맞춰 차례로 띄운다(글자 수 비율로 시간 배분)."""
    import re
    out = []
    for x in re.findall(r"[^.?!…]+[.?!…]*\s*", text) or [text]:
        x = x.strip()
        if out and len(out[-1]) + len(x) < size:
            out[-1] += " " + x
        elif x:
            out.append(x)
    total, t, res = sum(len(x) + 4 for x in out), a, []
    for x in out:
        d = (b - a) * (len(x) + 4) / total
        res.append((t, t + d, x))
        t += d
    return res


def fit_items(items: list, needs: list, target: float) -> list:
    """장면 길이 합을 target에 맞춘다. 나레이션보다 짧아지지 않고, 장면의 max(쓸 수 있는 영상 길이)를 넘지 않게."""
    lo = [max(n, float(it.get("min", 3.5))) for it, n in zip(items, needs)]
    hi = [max(float(it.get("max", 1e9 if "photos" in it else float(it["dur"]) * 1.4)), l) for it, l in zip(items, lo)]
    d = [min(max(float(it["dur"]), l), h) for it, l, h in zip(items, lo, hi)]
    for _ in range(60):
        diff = target - sum(d)
        if abs(diff) < 0.02:
            break
        room = [(h - x if diff > 0 else x - l) for x, l, h in zip(d, lo, hi)]
        room = [min(r, x * 0.25) for r, x in zip(room, d)]              # 한 장면만 길어지지 않게 고르게
        if sum(room) < 0.01:
            break
        k = min(1.0, abs(diff) / sum(room))
        d = [x + (r * k if diff > 0 else -r * k) for x, r in zip(d, room)]
    if abs(target - sum(d)) > 3:
        raise RuntimeError(f"장면 길이를 노래에 맞출 수 없음: 필요 {target:.1f}초, 가능 {sum(lo):.1f}초 이상 / 지금 {sum(d):.1f}초")
    return [round(x, 2) for x in d]


def tone(im, amount: float):
    """빛·색만 자연스럽게 보정(어두운 곳 밝게, 색 조금 선명하게). 얼굴·몸 모양은 바꾸지 않는다."""
    from PIL import ImageEnhance
    lut = [round(255 * ((i / 255) ** (1 / (1 + amount)))) for i in range(256)]
    return ImageEnhance.Color(im.point(lut * 3)).enhance(1 + amount * 0.5)


def intro_collage(paths: list, out: Path, title: str, sub: str, dur: float = 4.6):
    """콜라주가 천천히 회전하며 들어와 멈추고, 제목이 뜬 뒤 사진들이 오른쪽으로 하나씩 빠져나간다."""
    from PIL import Image, ImageDraw, ImageOps
    n = len(paths)
    cols, rows = math.ceil(n / 2), 2
    gap = 14
    cw, ch = (W - gap * (cols + 1)) // cols, (H - gap * (rows + 1)) // rows
    tiles = []
    for i, p in enumerate(paths):
        r, c = divmod(i, cols)
        tile = Image.new("RGB", (cw, ch), "black")
        fg = ImageOps.contain(open_image(p), (cw, ch), Image.LANCZOS)
        tile.paste(fg, ((cw - fg.width) // 2, (ch - fg.height) // 2))
        tiles.append((tile, gap + c * (cw + gap), gap + r * (ch + gap)))
    f_title, f_sub = font(96), font(44)
    frames_dir = out.parent / "intro_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    total = int(dur * FPS)
    ease = lambda x: 1 - (1 - min(max(x, 0), 1)) ** 3
    for k in range(total):
        t = k / FPS
        board = Image.new("RGB", (W, H), "black")
        for i, (tile, x, y) in enumerate(tiles):
            leave = ease((t - 2.4 - i * 0.16) / 0.55)          # 2.4초부터 하나씩 오른쪽으로
            board.paste(tile, (int(x + leave * (W + 200)), y))
        a = ease(t / 1.6)                                       # 0~1.6초: 회전·축소하며 들어옴
        ang, sc = -9 * (1 - a), 1.3 - 0.3 * a
        frame = board.rotate(ang, resample=Image.BICUBIC).resize((int(W * sc), int(H * sc)), Image.BICUBIC)
        fx, fy = (frame.width - W) // 2, (frame.height - H) // 2
        frame = frame.crop((fx, fy, fx + W, fy + H)) if sc >= 1 else frame
        d = ImageDraw.Draw(frame, "RGBA")
        ta = ease((t - 1.0) / 0.5) * (1 - ease((t - 3.6) / 0.5))   # 제목 1.0~4.1초
        if ta > 0:
            d.rectangle((0, H // 2 - 120, W, H // 2 + 110), fill=(0, 0, 0, int(150 * ta)))
            for txt, f, y in ((title, f_title, H // 2 - 70), (sub, f_sub, H // 2 + 45)):
                w = d.textlength(txt, font=f)
                d.text(((W - w) / 2, y - f.size / 2), txt, font=f, fill=(255, 255, 255, int(255 * ta)))
        frame.save(frames_dir / f"{k:04d}.jpg", quality=92)
    run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(frames_dir / "%04d.jpg"),
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a",
         "-t", f"{dur:.2f}", *ENC, str(out)])
    for f in frames_dir.glob("*.jpg"):
        f.unlink()


def write_ass(out: Path, lowers: list, story: list, says: list, lyrics: list | None = None, topright: bool = False):
    """lyrics: [(a, b, 스페인어, 한국어)] → 화면 아래 두 줄. topright=True 면 이야기 자막을 우측 상단 상자로."""
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Lower,Noto Sans CJK KR,40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H8C000000,1,0,0,0,100,100,1,0,3,12,0,7,60,60,50,1
Style: Story,Noto Sans CJK KR,46,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,0,0,0,0,100,100,0,0,1,3,1,2,150,150,56,1
Style: TopRight,Noto Sans CJK KR,36,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,100,100,0,0,3,14,0,9,1060,50,44,1
Style: Say,Noto Sans CJK KR,44,&H0096F0FF,&H0096F0FF,&H00101010,&H80000000,1,0,0,0,100,100,0,0,1,3,1,2,150,150,{190 if lyrics else 56},1
Style: Lyric,Noto Sans CJK KR,42,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,1,0,0,0,100,100,0,0,1,3,1,2,120,120,34,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    c = lambda s: s.replace("{", "(").replace("}", ")").replace("\n", "\\N")
    ev = [f"Dialogue: 1,{ass_time(a)},{ass_time(b)},Lower,,0,0,0,,{{\\fad(400,400)}}{c(t)}" for a, b, t in lowers]
    st = "TopRight" if topright else "Story"
    for a, b, t in story:
        if topright:                                     # 첫 줄(장 이름)은 노란 굵은 글씨
            head_line, _, rest = t.partition("\n")
            t2 = f"{{\\b1\\c&H9BE7FF&}}{c(head_line)}{{\\b0\\c&HFFFFFF&}}\\N{c(rest)}"
        else:
            t2 = c(t)
        ev.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},{st},,0,0,0,,{{\\fad(300,300)}}{t2}")
    ev += [f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Say,,0,0,0,,{{\\fad(150,150)}}{c(t)}" for a, b, t in says]
    for a, b, es, ko in (lyrics or []):
        ev.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Lyric,,0,0,0,,{{\\fad(200,200)}}{c(es)}"
                  f"\\N{{\\fs34\\b0\\c&H9BE7FF&}}{c(ko)}")
    out.write_text(head + "\n".join(ev) + "\n", encoding="utf-8")


_WHISPER = []


def find_voice(src: Path, start: float, dur: float) -> list:
    """영상 구간에서 사람 말소리가 나는 곳을 자동으로 찾는다 (영상 기준 시각). 자막용이 아니라 음악 줄이기용."""
    from faster_whisper import WhisperModel
    from vlog_edit import HALLUCINATIONS
    if not _WHISPER:
        _WHISPER.append(WhisperModel("small", device="cpu", compute_type="int8"))
    wav = WORK / "voice_probe.wav"
    if not any(x["codec_type"] == "audio" for x in probe(src)["streams"]):   # 소리 없는 영상
        return []
    try:
        run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-i", str(src),
             "-vn", "-ac", "1", "-ar", "16000", str(wav)])
        segs, _ = _WHISPER[0].transcribe(str(wav), language=None, vad_filter=True, beam_size=1,
                                         vad_parameters={"threshold": 0.5, "min_silence_duration_ms": 400},
                                         condition_on_previous_text=False)
        spans = [(start + g.start, start + g.end) for g in segs
                 if g.no_speech_prob < 0.6 and g.avg_logprob > -1.0 and len(g.text.strip()) >= 2
                 and not any(h in g.text for h in HALLUCINATIONS)]
    except Exception as e:                      # 소리가 없는 영상 등
        print(f"    (말소리 찾기 실패: {str(e)[:80]})")
        spans = []
    wav.unlink(missing_ok=True)
    return spans


def duck_expr(spans: list, base: float, low: float, ramp: float = 0.6) -> str:
    """말소리 구간에서 base → low 로 부드럽게 (앞뒤 ramp초 동안 서서히)."""
    if not spans:
        return f"{base}"
    terms = [f"max(0,min(1,min((t-{a - ramp:.2f})/{ramp},({b + ramp:.2f}-t)/{ramp})))" for a, b in spans]
    s = terms[0]
    for x in terms[1:]:
        s = f"max({s},{x})"
    return f"{base}-({base - low})*{s}"


def place_lines(lines: list, s0: float, s1: float, busy: list, dur: float = 4.2) -> list:
    """이야기 자막을 장 안에 고르게 놓되, 화면에 내 말 자막이 뜨는 동안은 피한다."""
    out, n = [], len(lines)
    if not n:
        return out
    step = (s1 - s0) / n
    for i, text in enumerate(lines):
        a = s0 + 0.6 + i * step
        for x, y in sorted(busy):
            if a < y and a + dur > x:
                a = y + 0.2
        b = min(a + dur, s1 - 0.1)
        if b - a > 1.5:
            out.append((a, b, text))
    return out


def check_sheets(video: Path, total: float, out: Path, every: float = 4.0):
    """완성본을 every초마다 캡처해 한 장에 12컷씩 — 자막 잘림·배치 검수용."""
    from PIL import Image, ImageDraw
    out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.jpg"):
        f.unlink()
    shots, t = [], 1.0
    while t < total:
        fp = out / f"_{t:07.1f}.jpg"
        run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
             "-vf", "scale=640:360", str(fp)])
        shots.append((t, fp))
        t += every
    for n in range(0, len(shots), 12):
        sheet = Image.new("RGB", (3 * 640, 4 * 384), "black")
        d = ImageDraw.Draw(sheet)
        for i, (tt, fp) in enumerate(shots[n:n + 12]):
            x, y = (i % 3) * 640, (i // 3) * 384
            with Image.open(fp) as im:
                sheet.paste(im, (x, y))
            d.text((x + 6, y + 362), f"{int(tt // 60)}:{tt % 60:04.1f}", fill="yellow")
        sheet.save(out / f"check_{n // 12 + 1:02d}.jpg", quality=80)
    for _, fp in shots:
        fp.unlink()


def check_music(final: Path, music: Path, total: float, vol: float, cuts: list, skip: list = (), tol: float = 0.02):
    """완성본의 음악이 원곡과 같은 시각으로 끝까지 이어지는지 확인. 어긋나거나 비면 올리지 않고 멈춘다."""
    import subprocess
    import numpy as np
    sr = 8000

    def pcm(p):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(p), "-af", "aresample=async=1:first_pts=0",
                              "-ac", "1", "-ar", str(sr), "-t", f"{total:.2f}", "-f", "f32le", "-"],
                             capture_output=True, check=True).stdout
        return np.frombuffer(raw, np.float32)
    a, b = pcm(final), pcm(music) * vol
    w, pad = sr // 4, sr // 10                # 0.25초씩, 앞뒤 0.1초 안에서 맞춰 봄
    n = min(len(a), len(b)) // w
    rows, gaps = [], []
    for i in range(8, n - 16):
        x, seg = a[i * w:(i + 1) * w], b[i * w - pad:(i + 1) * w + pad]
        if np.sqrt((b[i * w:(i + 1) * w] ** 2).mean()) < 0.01:   # 원곡 자체가 조용한 곳 (완성본이 조용하면 끊김이므로 검사함)
            continue
        if np.sqrt((x ** 2).mean()) < 0.1 * np.sqrt((b[i * w:(i + 1) * w] ** 2).mean()):   # 소리가 뚝 빔 = 끊김
            gaps.append(i / 4)
        if any(s0 - 1.5 < i / 4 + 0.25 and i / 4 < s1 + 1.5 for s0, s1 in skip):   # 음악을 줄인 곳(목소리·자연 소리가 큼)은 비교 제외
            continue
        e = np.sqrt(np.convolve(seg ** 2, np.ones(w), "valid") * (x ** 2).sum()) + 1e-9
        rows.append((i / 4, np.correlate(seg, x, "valid") / e))
    lag = int(np.median([c.argmax() for _, c in rows]))     # 전체에 똑같은 지연(변환 과정)은 정상
    bad = [(t, round(float(c[lag - 8:lag + 9].max()), 2)) for t, c in rows if c[lag - 8:lag + 9].max() < 0.6]
    print(f"음악 이어짐 검사: {len(rows)}칸 중 어긋난 칸 {len(bad)}개 (일정한 지연 {(lag - pad) / sr * 1000:.0f}ms, "
          f"장면 전환 {len(cuts)}번)")
    ok = len(bad) <= len(rows) * tol and not gaps
    if gaps:
        print(f"⚠️ 소리가 비는 곳(끊김): {gaps[:10]}")
    if not ok:
        print(f"⚠️ 음악이 끊기는 곳 발견: {bad[:10]}")
    return ok, len(bad), len(rows)


def build(name: str, plan_path: Path, privacy: str, upload: bool):
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    folder, files = list_media(name)
    by_name = {f["name"]: f for f in files}
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "parts").mkdir(exist_ok=True)
    import unicodedata
    nfc = lambda x: unicodedata.normalize("NFC", x)
    fid = drive_fetch.find_folder(name)["id"]
    audio = {nfc(f["name"]): f for f in drive_fetch.list_tree(fid) if f["name"].lower().endswith((".mp3", ".m4a", ".wav"))}
    if nfc(plan["music"]) not in audio:
        raise RuntimeError(f"배경음악 없음: {plan['music']} (폴더 안 음악: {list(audio)})")
    music = drive_fetch.download(audio[nfc(plan["music"])]["id"], WORK / "music.mp3")
    # 계획에 적힌 사진·영상이 폴더에 다 있는지 먼저 본다(목소리·편집을 한참 한 뒤에 멈추지 않게).
    # 이름 뒤 (1)은 컴퓨터가 붙여 보여 주는 것이라 드라이브에는 없을 수 있다 → 원래 이름으로 찾는다.
    def names(x):
        if isinstance(x, dict):
            return [n for k, v in x.items() if k != "music" for n in names(v)]
        if isinstance(x, list):
            return [n for v in x for n in names(v)]
        return [x] if isinstance(x, str) and re.search(r"\.(mov|mp4|m4v|jpe?g|png|heic|webp)$", x, re.I) else []

    lost = []
    for f in sorted(set(names(plan))):
        base = re.sub(r" \(\d+\)(?=\.\w+$)", "", f)
        if f not in by_name and base in by_name:
            by_name[f] = by_name[base]
        elif f not in by_name:
            lost.append(f)
    if lost:
        raise RuntimeError(f"폴더에 없는 파일: {lost}")
    cache = {}

    def get(fname: str) -> Path:
        if fname not in cache:
            cache[fname] = drive_fetch.download(by_name[fname]["id"], WORK / "src" / fname)
        return cache[fname]

    def drop(fname: str):
        p = cache.pop(fname, None)
        if p:
            p.unlink(missing_ok=True)

    parts, t, n = [], 0.0, 0
    parts_at = []                      # 장면이 바뀌는 시각
    speech, says, lowers, story, chapters = [], [], [], [], []
    nature = []                                     # 폭포·파도·새소리 같은 멋진 자연의 소리 구간
    narr = []                                       # 나레이션: (시작, 끝, wav) — 그 장면에 맞춰 읽고 자막도 같이

    def add(path: Path, dur: float):
        nonlocal t, n
        parts.append(path)
        t += dur
        n += 1
        parts_at.append(t)

    # 1) 인트로: 하이라이트 컷 → 콜라주
    intro = plan["intro"]
    tones = plan.get("tone", {})                # {"파일": 0.15} 빛·색 보정
    for h in intro["cuts"]:
        out = WORK / "parts" / f"{n:04d}.mp4"
        if "clips" in h:
            clips_part([(get(f), s) for f, s in h["clips"]], out, h["dur"], punch=True)
        elif kind(h["file"]) == "video":
            video_part(get(h["file"]), out, h["start"], h["dur"], punch=True, fade=0.0,
                       rotate=h.get("rotate", ""))
        else:
            from PIL import Image
            still_part(collage([get(h["file"])], tones=tones), out, h["dur"], punch=True)
        add(out, h["dur"])
    for h in intro["cuts"]:
        for f in [h["file"]] if "file" in h else [c[0] for c in h["clips"]]:
            drop(f)
    out = WORK / "parts" / f"{n:04d}.mp4"
    intro_collage([get(p) for p in intro["collage"]], out, intro["title"], intro["subtitle"], intro.get("collage_sec", 4.6))
    for p in intro["collage"]:
        drop(p)
    add(out, intro.get("collage_sec", 4.6))
    intro_end = t

    # 화면 나누기 규칙 (사용자 지침): 같은 영상을 한 화면에 두 번 넣지 않는다. 나눈 화면은 본편 장면의 25% 이하.
    body = [it for sec in plan["sections"] for it in sec["items"]]
    for it in body:                                   # 같은 영상 두 번이면 전반부 하나 + 후반부 하나여야 함 (길이는 받은 뒤 확인)
        if "clips" in it and len({f for f, _ in it["clips"]}) < len(it["clips"]) - 1:
            raise RuntimeError(f"같은 영상을 세 번 이상 한 화면에: {it['clips']}")
    splits = sum(1 for it in body if "clips" in it or len(it.get("photos", [])) > 1)
    if body and splits / len(body) > float(plan.get("max_split_ratio", 0.25)):
        raise RuntimeError(f"나눈 화면이 너무 많음: {splits}/{len(body)} — 대부분은 한 화면에 하나만")

    # 나레이션을 먼저 모두 읽어 길이를 알고, 장면 길이를 노래 길이에 맞춘다 (fit_to_music = 노래보다 몇 초 먼저 끝낼지)
    voices = {}
    for k, it in enumerate(body):
        if it.get("narration"):
            from vlog_edit import tts
            (WORK / "narr").mkdir(exist_ok=True)
            nw = WORK / "narr" / f"{k:03d}.wav"
            nd = tts(it["narration"], nw, float(plan.get("narration_speed", 1.0)), plan.get("narration_voice", ""))
            voices[id(it)] = (nw, nd)
            print(f"  나레이션 {nd:4.1f}초: {it['narration'][:40]}")
    if plan.get("fit_to_music") is not None:
        needs = [voices[id(it)][1] + float(it.get("narration_at", 0.4)) + 0.6 if id(it) in voices else 0 for it in body]
        goal = float(probe(music)["format"]["duration"]) - float(plan["fit_to_music"]) - intro_end
        for it, x in zip(body, fit_items(body, needs, goal)):
            it["dur"] = x

    # 2) 장별 장면
    for sec in plan["sections"]:
        s0 = t
        chapters.append((s0, sec["chapter"]))
        busy = []
        for it in sec["items"]:
            out = WORK / "parts" / f"{n:04d}.mp4"
            dur = float(it["dur"])
            if it.get("narration"):                   # 이 장면에서 읽을 나레이션 → 목소리 길이에 맞춰 장면을 늘림
                nw, nd = voices[id(it)]
                lead = float(it.get("narration_at", 0.4))
                if nd + lead + 0.6 > dur + 0.02:
                    print(f"    장면 늘림 {dur:.1f} → {nd + lead + 0.6:.1f}초 (나레이션 {nd:.1f}초)")
                    dur = nd + lead + 0.6
                pending_narr = (t + lead, t + lead + nd, nw)       # 영상 속 실제 말소리를 확인한 뒤에 넣는다(아래)
            else:
                pending_narr = None
            if it.get("caption"):                     # 이 장면의 장소·시간 자막 (오른쪽 위)
                story.append((t + 0.4, t + min(dur - 0.3, float(plan.get("story_sec", 6.5))), f"{sec['chapter']}\n{it['caption']}"))
            try:
                if "side" in it:                      # 왼쪽 사진(3초마다 바뀜) + 오른쪽 세로 영상
                    split_part([get(p) for p in it["side"]], get(it["file"]), out, float(it.get("start", 0)), dur,
                               tones, float(plan.get("side_sec", 3.0)))
                    for p in [*it["side"], it["file"]]:
                        drop(p)
                elif "photos" in it:
                    still_part(collage([get(p) for p in it["photos"]], tones=tones), out, dur)
                    for p in it["photos"]:
                        drop(p)
                elif "clips" in it:
                    same = [f for f, _ in it["clips"] if [g for g, _ in it["clips"]].count(f) > 1]
                    if same:
                        length = float(probe(get(same[0]))["format"]["duration"])
                        st = sorted(s for f, s in it["clips"] if f == same[0])
                        if not (st[0] < length / 2 <= st[1]):
                            raise RuntimeError(f"같은 영상 {same[0]}({length:.0f}초)을 나란히 쓸 때는 전반부·후반부로 나눠야 함: {st}")
                    clips_part([(get(f), s) for f, s in it["clips"]], out, dur)
                    for f, _ in it["clips"]:
                        drop(f)
                else:
                    video_part(get(it["file"]), out, float(it.get("start", 0)), dur, rotate=it.get("rotate", ""))
                    if plan.get("auto_voice", True):     # 말소리 자동 찾기 → 그 구간 음악 줄이기 (계획의 say 자막과 함께 씀)
                        try:
                            found = find_voice(get(it["file"]), float(it.get("start", 0)), dur)
                        except Exception as e:                  # 찾기 실패해도 장면은 절대 빼지 않는다
                            print(f"    (말소리 찾기 실패 {it['file']}: {str(e)[:80]})")
                            found = []
                        if found:
                            it["say"] = [x for x in it.get("say", []) if x[2]] + [[a, b, ""] for a, b in found]
                            print(f"    말소리 자동 발견 {it['file']}: " + ", ".join(f"{a:.1f}~{b:.1f}" for a, b in found))
                    drop(it["file"])
                    nat = it.get("nature")                    # true = 이 장면 전체, 또는 [[시작, 끝], ...] (영상 기준 시각)
                    for a, b in ([[it.get("start", 0), it.get("start", 0) + dur]] if nat is True else nat or []):
                        ga, gb = t + a - it.get("start", 0), t + b - it.get("start", 0)
                        if gb > t and ga < t + dur:
                            nature.append((max(ga, t), min(gb, t + dur)))
                    for a, b, text in it.get("say", []):      # 영상 속 내 말 (영상 기준 시각)
                        ga, gb = t + a - it.get("start", 0), t + b - it.get("start", 0)
                        if gb > t and ga < t + dur:
                            ga, gb = max(ga, t), min(gb, t + dur)
                            speech.append((ga, gb))
                            if text:
                                says.append((ga, gb, text))
                                busy.append((ga, gb))
            except RuntimeError as e:
                print(f"⚠️ 건너뜀 {it}: {str(e)[:200]}")
                continue
            if pending_narr:                          # 실제 말소리(시장 상인 외침, 내 말 등)와 겹치면 나레이션을 빼서 현장 소리가 들리게
                a, b, nw = pending_narr
                mine = sorted((x, y) for x, y in speech if y > t and x < t + dur)
                clash = [(x, y) for x, y in mine if x < b + 0.3 and y > a - 0.3]
                if clash:                             # 말소리 사이 빈틈(앞뒤 0.3초 여유)에 옮겨 읽는다
                    edges = [t + 0.2] + [y + 0.3 for _, y in mine]
                    ends = [x - 0.3 for x, _ in mine] + [t + dur - 0.3]
                    gap = next((g for g, e in zip(edges, ends) if e - g >= b - a), None)
                    if gap is not None:
                        print(f"    나레이션을 말소리 사이로 옮김 {a - t:.1f} → {gap - t:.1f}초: {it['narration'][:30]}")
                        a, b = gap, gap + (b - a)
                        pending_narr = (a, b, nw)
                        clash = []
                if clash:
                    print(f"    ⚠️ 나레이션 뺌(말소리 사이에 빈틈이 없음 {', '.join(f'{x:.1f}~{y:.1f}' for x, y in clash)}): {it['narration'][:30]}")
                else:
                    narr.append(pending_narr)
                    says += say_chunks(it["narration"], a, b)
                    busy.append((a, b))
            label = it.get("file") or "+".join(it.get("photos") or [f for f, _ in it["clips"]])
            print(f"  [{sec['chapter'][:8]}] {dur:5.1f}s {label}")
            add(out, dur)
        if plan.get("topright"):
            timed = [x for x in sec.get("lines", []) if isinstance(x, list)]      # [장 시작 뒤 몇 초, 길이, 글]
            story += [(s0 + a, min(s0 + a + d, t - 0.1), f"{sec['chapter']}\n{x}") for a, d, x in timed]
            lines = [f"{sec['chapter']}\n{x}" for x in sec.get("lines", []) if isinstance(x, str)]
            story += place_lines(lines, s0, t, [], dur=float(plan.get("story_sec", 6.5)))
        else:
            if sec.get("caption"):
                lowers.append((s0 + 0.4, min(t, s0 + 5.5), sec["caption"]))
            story += place_lines(sec.get("lines", []), s0, t, busy)
    total = t
    print(f"총 {total:.1f}초 ({total / 60:.2f}분), 조각 {len(parts)}개, 인트로 {intro_end:.1f}초")

    listing = WORK / "parts.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    joined = WORK / "joined.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined)])
    for p in parts:
        p.unlink(missing_ok=True)
    music_len = float(probe(music)["format"]["duration"])
    print(f"음악 길이 {music_len:.1f}초, 영상 {total:.1f}초 → 영상이 음악보다 {music_len - total:.1f}초 먼저 끝남")
    if plan.get("music_full") and not (0 <= music_len - total <= 10):
        raise RuntimeError(f"영상 길이({total:.1f})가 음악 길이({music_len:.1f})보다 0~10초 짧아야 함")
    ass = WORK / "subs.ass"
    lyr = [tuple(x) for x in plan.get("lyrics", [])]
    if narr:                                          # 나레이션 자막이 뜰 때는 가사 자막을 쉬게 해서 글이 겹치지 않게
        lyr = [x for x in lyr if not any(x[0] < b + 0.2 and x[1] > a - 0.2 for a, b, _ in narr)]
    write_ass(ass, lowers, story, says, lyr, bool(plan.get("topright")))

    # 3) 소리: 음악은 쭉 잔잔하게, 내 말이 나올 때만 부드럽게 조금 낮춤. 현장 소리는 말할 때만 크게
    mv, ml = float(plan.get("music_volume", 0.45)), float(plan.get("music_under_speech", 0.22))
    # 목소리·자연의 소리 때 음악은 확실히 작게(평소의 15~45%), 그래도 0은 아니게 → 줄어든 게 들리고 노래는 안 끊김
    if not (mv * 0.15 <= ml <= mv * 0.45):
        raise RuntimeError(f"목소리 때 음악({ml})은 평소({mv})의 15~45% 사이여야 함 (차이가 들리게, 끊기지 않게)")
    mn = float(plan.get("music_under_nature", round(mv * 0.35, 3)))
    if not (mv * 0.15 <= mn <= mv * 0.45):
        raise RuntimeError(f"자연의 소리 때 음악({mn})은 평소({mv})의 15~45% 사이여야 함")
    nr_spans = [(a, b) for a, b, _ in narr]
    nr_on = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in nr_spans) or "0"
    sp_on = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in speech) or "0"
    na_on = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in nature) or "0"
    if nature:
        print(f"자연의 소리 구간 {len(nature)}개: 음악 {mv} → {mn}, 현장 소리 {plan.get('nature_gain', 1.0)}")
    end_fade = float(plan.get("end_fade", 7))
    fs = max(total - end_fade, 0)
    mf = float(plan.get("music_fade", end_fade))
    # 소리는 영상과 따로 만든다. 이어 붙인 영상에서 바로 섞으면 조각 이음매마다 음악이 24ms씩 끊긴다.
    # 노래 끊김 검수: 끊기면 소리를 처음부터 다시 만들어 최대 3번 시도. 3번 다 끊겨도 올리고 결과를 기록한다.
    music_check = []
    for attempt in range(1, 4):
        for f in WORK.glob("*.wav"):                  # (나레이션은 narr 폴더에 있어 지워지지 않음)
            f.unlink()
        ambient, song, mixed = WORK / "ambient.wav", WORK / "song.wav", WORK / "mixed.wav"
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(joined), "-vn", "-af",      # ① 현장 소리를 한 줄로
             f"aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,apad,atrim=0:{total:.2f},"
             f"volume='if({nr_on},{float(plan.get('ambient_gain', 0.45)) * 0.5},if({sp_on},{plan.get('voice_gain', 1.7)},if({na_on},{plan.get('nature_gain', 1.0)},{plan.get('ambient_gain', 0.45)})))':eval=frame", str(ambient)])
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(music), "-vn", "-af",       # ② 음악은 처음부터 끝까지 통째로
             f"aresample=48000,aformat=channel_layouts=stereo,atrim=0:{total:.2f},"
             f"volume='min({duck_expr(speech + nr_spans, mv, ml)},{duck_expr(nature, mv, mn, 1.2)})':eval=frame,afade=in:d=1.5,afade=out:st={max(total - mf, 0):.2f}:d={mf}", str(song)])
        n_in, extra_in, chain = 2, [], ""
        for k, (a, _, w) in enumerate(narr):          # 나레이션 목소리를 제 장면 시각에 놓기
            extra_in += ["-i", str(w)]
            chain += f"[{k + 2}:a]volume={plan.get('narration_gain', 1.0)},adelay={int(a * 1000)}:all=1[n{k}];"
        labels = "".join(f"[n{k}]" for k in range(len(narr)))
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(song), "-i", str(ambient), *extra_in,
             "-filter_complex", chain +                                                     # ③ 섞기
             f"[0:a][1:a]{labels}amix=inputs={n_in + len(narr)}:normalize=0:duration=first:dropout_transition=0,"
             "alimiter=limit=0.95:level=false[a]", "-map", "[a]", str(mixed)])
        final = WORK / "final.mp4"
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(joined), "-i", str(mixed), "-filter_complex",
             f"[0:v]subtitles='{ass}',fade=out:st={fs:.2f}:d={end_fade}[v]",
             "-map", "[v]", "-map", "1:a", "-t", f"{total:.2f}", "-movflags", "+faststart",
             "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "192k", str(final)])
        tail = [(max(total - mf, 0), total)]                 # 끝 페이드아웃은 일부러 작아지는 곳
        ok, nbad, nrows = check_music(final, music, total, mv, parts_at, speech + nature + nr_spans + tail)
        if not check_music(song, music, total, mv, [], tail, tol=0)[0]:   # 줄인 구간 포함, 음악 줄 자체가 한 칸도 안 끊기는지
            ok = False
        music_check.append({"시도": attempt, "통과": ok, "어긋난 칸": nbad, "전체 칸": nrows})
        print(f"음악 검수 {attempt}번째: {'통과' if ok else '끊김 있음'} ({nbad}/{nrows})")
        if ok:
            break
    else:
        print("⚠️ 3번 다시 만들어도 음악 끊김이 남음 — 그래도 올린다(사용자 지시)")
    for a, b in nature:                       # 자연의 소리 구간이 정말 물소리 같은지(바람 같은 낮은 소리만인지) 기록
        import subprocess
        import numpy as np
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{a:.2f}", "-t", f"{b - a:.2f}", "-i", str(ambient),
                              "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True, check=True).stdout
        x = np.frombuffer(raw, np.float32)
        if len(x):
            f = np.abs(np.fft.rfft(x)) ** 2
            hz = np.fft.rfftfreq(len(x), 1 / 16000)
            hi = f[(hz >= 1000) & (hz <= 8000)].sum() / max(f.sum(), 1e-12)
            rms = 20 * np.log10(np.sqrt((x ** 2).mean()) + 1e-9)
            print(f"자연의 소리 {a:.1f}~{b:.1f}초: 크기 {rms:.1f}dB, 1~8kHz 비율 {hi:.0%} (물소리는 높고, 바람만이면 낮음)")
    (ROOT / "vlog_sheets" / folder).mkdir(parents=True, exist_ok=True)
    (ROOT / "vlog_sheets" / folder / "music_check.json").write_text(
        json.dumps(music_check, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"완성: {final} ({final.stat().st_size / 1e6:.0f}MB, {total:.1f}초)")
    check_sheets(final, total, ROOT / "vlog_sheets" / folder / "final_check")
    if not upload:
        return None

    chap = "\n".join(["00:00 인트로"] + [f"{int(x // 60):02d}:{int(x % 60):02d} {c}" for x, c in chapters])
    meta = {"title": plan["youtube_title"][:100],
            "description": (plan["youtube_description"].strip() + "\n\n" + chap + "\n\n"
                            "🎧 배경음악: Suno AI로 만든 곡\n\n" + plan.get("hashtags", ""))[:5000],
            "tags": plan.get("tags", []), "categoryId": "19"}
    vid = youtube_upload.upload(final, meta, privacy)
    if privacy == "public":
        print(f"공개 범위 확인: {youtube_upload.set_privacy(vid, 'public')}")
    res = youtube_upload.verify(vid, privacy, timeout=1800)
    url = f"https://youtu.be/{vid}"
    print(f"업로드 완료: {meta['title']} → {url}")
    print(f"검수 통과: {res['privacy']}, 길이 {res['duration']}")
    rec = ROOT / "travel_uploaded.json"
    data = json.loads(rec.read_text(encoding="utf-8")) if rec.exists() else {}
    data[f"{folder} (story {time.strftime('%Y-%m-%d %H:%M')})"] = url
    rec.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return url


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--plan", type=Path, required=True)
    ap.add_argument("--privacy", default="public", choices=["private", "unlisted", "public"])
    ap.add_argument("--no-upload", action="store_true")
    a = ap.parse_args()
    build(a.folder, a.plan, a.privacy, not a.no_upload)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print(f"❌ {e}", file=sys.stderr)
        sys.exit(1)
