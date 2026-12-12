# 여행 영상 배경음악 — Suno AI 프롬프트 지침

사용자가 "어디부터 어디까지 여행", "이 지역을 배경으로 음악" 같은 요청을 하면 이 지침대로 Suno 프롬프트를 만든다.

## 반드시 지킬 것
1. **가사를 넣는다.** 사용자가 "연주곡"이라고 직접 말하지 않는 한 가사를 빼지 않는다. Instrumental 로 바꾸지 않는다.
2. **길이 5~6분.** 구조 태그(Intro / Verse / Pre-Chorus / Chorus / Instrumental / Bridge / Outro)와 가사 분량을 5~6분에 맞춘다.
3. **라틴풍.** 잔잔하지만 귀에 남는 후렴(훅)과 임팩트가 있는 곡. 후렴은 같은 문장을 반복해 기억에 남게 한다.
4. **AI 느낌 금지.** 사람이 실제로 연주·녹음한 느낌(어쿠스틱 악기, 자연스러운 보컬, 스튜디오 룸 사운드)을 Style 에 적고, 전자음·오토튠·로봇 목소리는 Exclude 에 넣는다.
5. **관중 소리 금지.** 박수, 환호, 관중 소리, 라이브 공연 느낌은 Exclude 에 넣는다.
6. **가사 속 지명·사실은 확인된 것만.** 장소 이름, 도로, 거리 같은 사실은 검색으로 확인한 것만 쓰고, 확인 못 한 것은 쓰지 않는다.
7. **가사 언어는 스페인어(라틴)** 기본. 사용자가 다른 언어를 원하면 따른다.

## 사용자에게 보여주는 형식 (복사해 붙여넣기 쉽게, 각각 코드 블록)
1. **Style of Music** — 긍정 표현만 (넣을 것만 적는다)
2. **Exclude Styles** — Custom 모드 → Advanced Options → Exclude 칸에 넣을 항목
3. **Lyrics** — 구조 태그 + 가사 (마지막에 `[End]`)
4. 가사 한국어 뜻 (짧게)

## 기본 Style (지역에 맞게 악기·분위기만 바꿔 쓴다)
```
acoustic Latin folk ballad, nylon-string guitar, charango, quena flute, cajón, soft bombo legüero, upright bass, warm natural male vocal in Spanish, calm intimate verses, catchy emotional chorus hook, cinematic road trip feeling, 88 bpm, organic live studio recording, real musicians, warm analog sound
```

## 기본 Exclude (항상 넣는다)
```
applause, crowd noise, audience cheering, live concert, synthesizer, autotune, vocoder, robotic vocals, electronic beat, EDM, trap, 808, reggaeton beat, drum machine, distorted guitar, choir chanting
```

## 참고
- Suno 가 실제로 몇 분짜리를 만들지는 보장할 수 없다. 짧게 나오면 Extend 로 이어 붙이라고 안내한다.
- Exclude 는 완전한 차단이 아니라 줄여 주는 기능이다(Suno 도움말 기준). 그래서 Style 에 원하는 소리를 구체적으로 적는 것을 같이 한다.
- 영상 편집 때는 사용자 목소리 구간에서 음악을 줄이므로(vlog_story.py), 가사가 있어도 문제없다.
