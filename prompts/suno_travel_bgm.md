# 여행 영상 배경음악 — Suno AI 프롬프트 지침

사용자가 "어디부터 어디까지 여행", "이 지역을 배경으로 음악" 같은 요청을 하면 이 지침대로 Suno 프롬프트를 만든다.

## 반드시 지킬 것
1. **가사를 넣는다.** 사용자가 "연주곡"이라고 직접 말하지 않는 한 가사를 빼지 않는다. Instrumental 로 바꾸지 않는다.
2. **길이 5~6분.** 구조 태그(Intro / Verse / Pre-Chorus / Chorus / Instrumental / Bridge / Outro)와 가사 분량을 5~6분에 맞춘다.
3. **중남미 여행은 라틴풍.** 다른 지역은 그 장소에 맞는 스타일로 바꾼다(예: 이집트 → 아랍풍). 아래 기본 Style·Exclude 도 그에 맞게 고친다. 잔잔하지만 귀에 남는 후렴(훅)과 임팩트가 있는 곡. 후렴은 같은 문장을 반복해 기억에 남게 한다.
4. **AI 느낌 금지.** 사람이 실제로 연주·녹음한 느낌(어쿠스틱 악기, 자연스러운 보컬, 스튜디오 룸 사운드)을 Style 에 적고, 전자음·오토튠·로봇 목소리는 Exclude 에 넣는다.
5. **관중 소리 금지.** 박수, 환호, 관중 소리, 라이브 공연 느낌은 Exclude 에 넣는다.
6. **가사 속 지명·사실은 확인된 것만.** 장소 이름, 도로, 거리 같은 사실은 검색으로 확인한 것만 쓰고, 확인 못 한 것은 쓰지 않는다.
7. **가사 언어는 중남미면 스페인어** 기본, 다른 지역은 그 곡에 맞게. 사용자가 다른 언어를 원하면 따른다.
8. **보컬:** 사용자가 정한 대로. 최근 선택은 **여성 보컬 솔로**(Style `solo female vocal`, Exclude `male vocals, duet`). 혼성을 원하면 `[Male]`/`[Female]`/`[Both]` 표시.
9. **칠레 여행에 페루/안데스 전통악기 금지.** quena(케나), charango(차랑고), zampoña·pan flute(삼포냐·팬플루트), bombo legüero 를 Style 에 쓰지 않고 Exclude 에 넣는다.
   **아코디언도 쓰지 않는다**(사용자 요청). Exclude 에 accordion. 악기는 나일론 기타 + 라틴 일렉 베이스(툼바오) + 브러시 드럼 + 콩가.
   '엘 콘도르 파사' 같은 안데스 느낌 금지: Style 에 Chilean/Andean/folk 같은 단어를 쓰지 않고(지명은 가사에만),
   `Latin acoustic pop ballad`, `major key` 로 쓴다. Exclude 에 Andean folk, Peruvian, huayno, nueva canción, flute, panpipes, whistle 추가.
10. **AI 냄새 줄이기:** Style 은 5~8개의 구체적인 태그만(과한 수식어 cinematic·epic·emotional 금지), `raw`, `intimate`, `breathy` 같은 보컬 질감을 적는다.
11. **5분 이상 만들기:** 실제 결과 — 2절+브리지+1절 분량은 3.3분, 3절 분량은 약 4분.
    그래서 가사는 **4절 + 프리코러스 3번 + 후렴 4번 + 간주 3~4번 + 아웃트로** 이상으로 쓴다.
    그래도 5분 전에 끝나면 끝난 곡에서 Extend → 아직 안 부른 부분부터 붙여 넣기.
12. **지역 이름을 가사에 넣을지는 사용자에게 맞춘다.** (파타고니아 곡에서 "Patagonia" 단어 제거 요청 있었음)

## 사용자에게 보여주는 형식 (복사해 붙여넣기 쉽게, 각각 코드 블록)
1. **Style of Music** — 긍정 표현만 (넣을 것만 적는다)
2. **Exclude Styles** — Custom 모드 → Advanced Options → Exclude 칸에 넣을 항목
3. **Lyrics** — 구조 태그 + 가사 (마지막에 `[End]`)
4. 가사 한국어 뜻 (짧게)

## 기본 Style (지역에 맞게 악기·분위기만 바꿔 쓴다)
```
Latin acoustic pop ballad, nylon-string guitar, Latin electric bass guitar with warm tumbao groove, soft brushed drums, light congas, solo female vocal in Spanish, raw intimate breathy vocals, warm singable chorus, major key, 90 bpm
```

## 기본 Exclude (항상 넣는다)
```
accordion, male vocals, duet, applause, crowd noise, audience cheering, live concert, synthesizer, autotune, vocoder, robotic vocals, electronic beat, EDM, trap, 808, reggaeton beat, drum machine, distorted guitar, choir, quena, pan flute, zampoña, charango, bombo legüero, Andean, Andean folk, Peruvian, huayno, nueva canción, flute, wooden flute, panpipes, whistle
```

## 참고
- Suno 가 실제로 몇 분짜리를 만들지는 보장할 수 없다. 짧게 나오면 Extend 로 이어 붙이라고 안내한다.
- Exclude 는 완전한 차단이 아니라 줄여 주는 기능이다(Suno 도움말 기준). 그래서 Style 에 원하는 소리를 구체적으로 적는 것을 같이 한다.
- 영상 편집 때는 사용자 목소리 구간에서 음악을 줄이므로(vlog_story.py), 가사가 있어도 문제없다.
