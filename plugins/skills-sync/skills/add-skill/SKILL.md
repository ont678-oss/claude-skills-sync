---
name: add-skill
description: 사용자가 새 스킬이나 플러그인, 클로드와 함께 쓸 프로그램(앱·CLI)을 "설치해줘", "추가해줘", "깔아줘"라고 하거나 깃허브 스킬 링크를 주면 쓴다. 이 PC에만 설치하지 않고 회사 PC·집 PC가 함께 쓰는 skills-list.json에 올려서 두 PC 모두에 설치되게 한다. 목록에서 빼달라는 요청에도 쓴다.
---

# add-skill: 두 PC 공용 스킬 목록에 추가하기

사용자는 회사 PC와 집 PC 두 곳에서 Claude Code를 쓴다. 스킬은 **반드시 공용 목록**(`skills-list.json`, 깃허브 `claude-skills-sync` 저장소)에 올린다. `/plugin install`만 하면 이 PC에만 깔리고 다른 PC에는 생기지 않는다.

## 0. 자동으로 되는 것 (1.1.0부터)
Claude Code를 켤 때마다, 그리고 1.4.0부터는 직접 만든 스킬이 바뀐 답변이 끝날 때마다 아래는 저절로 처리된다(플러그인은 20분 간격). 이 경우 이 스킬로 따로 할 일이 없다.
- `/plugin install`로 깐 플러그인: 깃허브 마켓플레이스 것이면 공개 목록에 자동 추가.
- 직접 만든 스킬(`~/.claude/skills/<이름>/SKILL.md`, 목록에 없는 일반 폴더): 비공개 저장소 `ont678-oss/claude-private-skills`에 자동 업로드, 다른 PC는 자동 설치. 고친 내용도 따라간다.
- 바로 보내고 싶으면 `sync.py run`을 실행한다(5번 참고).
깃허브에서 남이 만든 스킬을 새로 추가할 때만 아래 1~6을 따른다.

## 1. 저장소 준비
- 로컬 사본 위치: `~/claude-skills-sync`. 없으면 `git clone https://github.com/<repo>.git ~/claude-skills-sync` (`<repo>`는 `skills-list.json`의 `repo` 값, 기본 `ont678-oss/claude-skills-sync`).
- 있으면 먼저 `git -C ~/claude-skills-sync pull --ff-only`.

## 2. 스킬 종류 판단 (설치 전에 저장소를 직접 확인)
`git clone --depth 1`로 임시 폴더에 받아서 본다. 설명만 보고 판단하지 않는다.
- 저장소에 `.claude-plugin/marketplace.json`이 있으면 → `type: "plugin"`. `plugin`은 그 안의 플러그인 이름, `marketplace`는 marketplace.json의 `name`, `repo`는 `owner/name`.
- `SKILL.md`가 들어 있는 폴더뿐이면 → `type: "skill-dir"`. `name`은 설치될 폴더 이름(기존 `~/.claude/skills`와 겹치지 않게), `path`는 저장소 안 SKILL.md 폴더 경로.
- 설치 방법이 `npx ...`뿐이면 → `type: "npx"`, `command`는 배열, `check`는 설치 후 생기는 경로.
- 모두 `note`에 한국어로 한 줄 용도를 적는다.

## 3. 추가 전에 사용자에게 알릴 것
- 라이선스, 스타 수, 들어 있는 스크립트(.py/.sh)가 하는 일을 한두 줄로 요약한다.
- 스타가 적거나 라이선스가 없거나 스크립트가 외부로 데이터를 보내면 분명히 말하고, 그래도 추가할지 묻는다.
- 회사 PC에도 설치된다는 점을 알린다.

## 4. 목록에 쓰고 올리기
1. `~/claude-skills-sync/skills-list.json`의 `skills` 배열에 항목을 추가한다(이미 있으면 추가하지 않는다). 빼달라는 요청이면 항목을 지우지 말고 `"disabled": true`를 붙인다.
2. `git -C ~/claude-skills-sync add skills-list.json && git -C ~/claude-skills-sync commit -m "스킬 추가: <이름>" && git -C ~/claude-skills-sync push`
3. push가 로그인 문제로 실패하면 `gh auth login` 또는 깃허브 로그인 방법을 안내한다. 올라가지 않으면 다른 PC에는 생기지 않는다고 분명히 말한다.

## 5. 이 PC에 바로 설치
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/sync.py" run` (Windows에서 python3가 없으면 `python`). 결과의 `installed`/`failed`를 사용자에게 전한다.

## 6. 마무리 안내
- 이 PC: Claude Code를 다시 시작하면 새 스킬이 켜진다.
- 다른 PC: 다음에 Claude Code를 켜면 뒤에서 설치되고, 그다음 실행부터 쓸 수 있다.
- 스킬이 ffmpeg, yt-dlp, Node 같은 프로그램을 요구하면 두 PC 모두에 따로 설치해야 한다고 알린다.
- 목록에서 뺀(`disabled`) 스킬은 이미 설치된 PC에서 자동으로 지워지지 않는다. 지우려면 각 PC에서 `/plugin uninstall <이름>` 또는 `~/.claude/skills/<이름>` 폴더 삭제.

## 프로그램(앱, CLI)을 설치했을 때
클로드와 함께 쓰려고 프로그램을 설치했으면 두 PC 공용 목록에 남긴다. winget 명령 도구와 npm 전역 도구는 자동으로 적힌다. 그 밖의 앱은 직접 적는다.
`python "${CLAUDE_PLUGIN_ROOT}/scripts/sync.py" programs add <이름> <winget:ID | npm:이름 | manual> <확인할 명령 또는 실행 파일 경로> "<설명>"`
- 실행 파일 경로는 `%LOCALAPPDATA%`처럼 PC마다 통하는 표기로 쓴다. 키나 비밀번호는 적지 않는다.
- 이 PC에 없는 것 보기: `programs list`, 설치(사용자 허락 뒤): `programs install [이름]`, 이 PC에서는 빼기: `programs skip <이름>`.
- 메신저, 게임처럼 클로드와 상관없는 앱은 적지 않는다.
