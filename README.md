# claude-skills-sync

회사 PC와 집 PC의 Claude Code 스킬을 같은 목록(`skills-list.json`)으로 맞춥니다.
한쪽 PC에서 스킬을 추가하면 다른 PC는 다음에 Claude Code를 켤 때 자동으로 설치합니다.

## 각 PC에서 딱 한 번 할 일

Claude Code 입력창에 차례로 입력합니다.

```
/plugin marketplace add ont678-oss/claude-skills-sync
/plugin install skills-sync@claude-skills-sync
```

그다음 Claude Code를 다시 시작하면, 목록에 있는 스킬을 뒤에서 설치하기 시작합니다.
설치가 끝난 뒤 한 번 더 다시 시작하면 모든 스킬을 쓸 수 있습니다.

## 스킬 추가하기

어느 PC에서든 Claude에게 "이 스킬 추가해줘 <깃허브 링크>"라고 말하면 `add-skill` 스킬이
목록에 올리고 깃허브에 저장합니다(그 PC에 깃허브 로그인이 되어 있어야 합니다).
직접 `skills-list.json`을 고쳐서 올려도 됩니다.

## 자동으로 따라가는 것 (1.1.0부터)

어느 PC에서든 아래 둘은 Claude Code를 켤 때 다른 PC용으로 자동으로 올라갑니다.

- `/plugin install`로 깐 플러그인 → 이 목록에 자동 추가
- `~/.claude/skills`에 직접 만든 스킬 → 비공개 저장소 `claude-private-skills`에 보관하고 다른 PC에 설치 (고친 내용도 반영)

비공개 저장소는 각 PC에 깃허브 로그인이 되어 있어야 받을 수 있습니다. 지운 스킬은 다른 PC에서 지우지 않습니다.

## 두 PC에서 같은 품질로 (1.2.0부터)

어느 PC에서 만든 스킬이든 다른 PC에서 똑같이 동작하도록 Claude Code를 켤 때마다 맞춥니다.

- **공통 규칙**: `~/.claude/CLAUDE.md`가 `skill-portability` 스킬의 `RULES.md`를 불러오게 합니다. 스킬을 만들 때 필요한 파일은 스킬 폴더 안에, 경로는 `~`로, 패키지는 `requirements.txt`로, 외부 프로그램·환경변수는 `portability.json`으로, 비밀값은 파일에 쓰지 않기.
- **패키지 자동 설치**: 직접 만든 스킬의 `requirements.txt`가 바뀌면 각 PC의 파이썬에 설치합니다.
- **이식성 점검**: 다른 PC에서 깨질 스킬(절대경로, 빠진 패키지 선언, 비밀값 등)과 이 PC에 없는 준비물을 시작할 때 알립니다. 직접 검사: `python ~/.claude/skills/skill-portability/scripts/check.py`

플러그인은 동기화 때마다 스스로 최신 버전으로 업데이트합니다.

## 한 PC에서만 스킬 빼기 (1.3.0부터)

직접 만든 스킬 중 이 PC에서 쓰지 않을 것은 `~/.claude/skills-sync/exclude.json`에 적습니다.

```json
{"skills": ["스킬-이름"]}
```

적은 스킬은 이 PC에서 받지도 올리지도 않고 알림도 뜨지 않습니다. 이미 있는 폴더는 자동으로 지우지 않으니 목록에 적은 뒤 직접 지웁니다.
이 파일은 그 PC에만 있고 저장소에 올라가지 않으며, 다른 PC와 비공개 저장소의 사본은 그대로 남습니다.

## 동기화 상태 확인

"스킬 동기화 됐어?"라고 물으면 `sync-status`가 지난 결과를 알려 줍니다.
기록 파일: `~/.claude/skills-sync/status.json`, `~/.claude/skills-sync/sync.log`

## 두 PC에 따로 깔아야 하는 것

스킬이 쓰는 프로그램은 동기화되지 않습니다. 두 PC 모두에 설치하세요.

- git, Python 3 (동기화 프로그램 자체에 필요)
- ffmpeg, yt-dlp (영상 보기 스킬)
- Node.js 22 이상 (Remotion 공식 스킬)

## 목록 항목 종류

| type | 뜻 | 필수 값 |
|---|---|---|
| `plugin` | 깃허브 마켓플레이스의 플러그인 | `plugin`, `marketplace`, `repo` |
| `skill-dir` | SKILL.md가 든 폴더를 `~/.claude/skills/<name>`에 복사 | `name`, `repo`, `path` |
| `npx` | npx 명령으로 설치 | `name`, `command`, `check` |

`"disabled": true`를 붙이면 더 이상 설치하지 않습니다(이미 설치된 PC에서 지우지는 않습니다).
이미 설치된 남의 스킬은 자동으로 업데이트하지 않습니다. 이 동기화 플러그인과 목록만 최신으로 받습니다.
