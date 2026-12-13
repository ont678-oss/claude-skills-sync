---
name: sync-status
description: 사용자가 "스킬 동기화 됐어?", "집에도 설치됐어?", "스킬 목록 보여줘", "동기화 다시 해줘"처럼 두 PC 스킬 동기화 상태를 물을 때 쓴다.
---

# sync-status

1. 지난 결과: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/sync.py" status` (없으면 `python`). `installed`, `failed`, `at`, `list_source`(github이면 최신 목록, bundled면 깃허브를 못 읽어 사본 사용)를 쉬운 말로 전한다.
   위키와 방금 만든 스킬의 결과는 `~/.claude/skills-sync/sync.log`의 마지막 "빠른 맞춤" 줄에 있다.
2. 다시 맞추기를 원하면: `sync.py run` 을 실행하고 결과를 전한다.
3. 실패가 있으면 `~/.claude/skills-sync/sync.log` 끝부분을 읽고, 원인(인터넷, git/Node 없음, 로그인 등)과 고치는 방법을 설명한다.
4. 목록 자체를 보여 달라면 `skills-list.json`의 항목을 이름 · 종류 · 용도(note)로 표로 정리한다. `disabled: true`는 뺀 스킬로 표시한다.
5. 프로그램 자동 설치 상태는 `python ~/.claude/skills/pc-setup/scripts/setup.py --check`로 본다. 빠진 것이 있으면 `--force`로 바로 설치한다.
