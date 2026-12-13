#!/usr/bin/env python3
"""skills-sync: skills-list.json에 적힌 스킬을 이 PC에 맞춰 설치한다.

  sync.py hook    Claude Code 시작 때 훅이 부른다. 지난 결과를 짧게 알리고, 설치는 뒤에서 돌린다.
  sync.py worker  실제 설치. 빠진 것만 설치하고, 이미 있는 남의 스킬은 건드리지 않는다.
  sync.py run     worker를 앞에서 돌리고 결과를 출력한다(수동 실행용).
  sync.py status  지난 결과만 출력한다.

목록은 GitHub의 skills-list.json을 먼저 읽고, 실패하면 이 플러그인과 함께 받은 사본을 쓴다.

1.5.0부터는 플러그인이 쓰는 프로그램도 pc-setup 스킬이 정한 것에 한해 자동으로 설치한다.
  - 전체 동기화 때 ~/.claude/skills/pc-setup/scripts/setup.py 를 부른다. 이미 있는 것은 건드리지 않는다.
  - claude-mem은 통계 전송을 먼저 끄고 깔아야 하므로 공개 목록에 올리지 않고 pc-setup에만 맡긴다.

1.4.0부터는 만든 즉시 올리고, 지식 위키도 함께 맞춘다.
  sync.py turn    클로드가 답을 마칠 때 훅이 부른다. 스킬이나 위키가 바뀌었을 때만 quick을 뒤에서 돌린다.
  sync.py quick   직접 만든 스킬과 위키만 맞춘다(플러그인 설치·점검은 하지 않아 빠르다).
  - MCP: 모든 폴더에서 쓰도록 등록한 연결을 맞춘다. 비밀값(env, header, 키)이 있으면 이름만 올리고 값은 올리지 않는다.
  - 프로그램: 클로드와 함께 쓰는 프로그램 목록을 맞추고, 이 PC에 없는 것을 알린다. 설치는 허락받은 뒤 programs install.
  - 위키: knowledge-wiki 스킬이 있으면 그 안의 wiki_sync.py를 부른다.
  - 두 PC가 같은 스킬을 고쳤으면 이 PC 것을 쓰되, 다른 PC 것을 ~/.claude/skills-sync/conflicts 에 남기고 알린다.

1.3.0부터는 PC별로 뺄 스킬을 정할 수 있다.
  - ~/.claude/skills-sync/exclude.json 의 {"skills": ["이름"]}에 적은 직접 만든 스킬은 이 PC에서 받지도 올리지도 않는다.
  - 이 파일은 각 PC에만 있고 어느 저장소에도 올라가지 않는다. 다른 PC와 비공개 저장소의 사본은 그대로 둔다.

1.2.0부터는 두 PC에서 스킬이 똑같이 동작하도록 맞춘다.
  - 공통 규칙: ~/.claude/CLAUDE.md가 skill-portability 스킬의 RULES.md를 불러오게 한다(다른 내용은 건드리지 않음).
  - 패키지: 직접 만든 스킬의 requirements.txt가 바뀌면 이 PC의 파이썬에 설치한다.
  - 점검: skill-portability 검사기로 다른 PC에서 깨질 스킬과 이 PC에 없는 준비물을 찾아 시작할 때 알린다.

1.1.0부터는 이 PC에 새로 생긴 것도 거꾸로 올린다.
  - 플러그인: 이 PC에 깔렸는데 목록에 없으면 공개 목록(skills-list.json)에 추가한다.
  - 직접 만든 스킬(~/.claude/skills 안의 일반 폴더 중 목록에 없는 것): 비공개 저장소
    (claude-private-skills)의 skills/<이름>에 올리고, 다른 PC가 올린 것은 내려받는다.
    바로가기(npx 설치분)는 건드리지 않고, 지운 것은 다른 PC에서 지우지 않는다.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.dirname(HERE)
HOME = os.path.expanduser("~")
CLAUDE_DIR = os.path.join(HOME, ".claude")
STATE_DIR = os.path.join(CLAUDE_DIR, "skills-sync")
STATUS = os.path.join(STATE_DIR, "status.json")
LOCK = os.path.join(STATE_DIR, "worker.lock")
LOG = os.path.join(STATE_DIR, "sync.log")
SKILLS_DIR = os.path.join(CLAUDE_DIR, "skills")
OWN_MARKETPLACE = "claude-skills-sync"
VERSION = "1.5.0"
MIN_INTERVAL = 20 * 60  # 20분 안에는 다시 돌지 않는다
DEFAULT_REPO = "ont678-oss/claude-skills-sync"
SETUP_MARKETPLACES = {"thedotmack"}  # pc-setup이 까는 플러그인의 마켓플레이스
PRIVATE_REPO = "ont678-oss/claude-private-skills"
PUB_WORK = os.path.join(HOME, "claude-skills-sync")          # 공개 목록 작업 사본 (add-skill과 같은 위치)
PRIV_WORK = os.path.join(STATE_DIR, "private")               # 비공개 스킬 작업 사본
PRIV_STATE = os.path.join(STATE_DIR, "private_state.json")   # 스킬별 마지막으로 맞춘 내용 지문
DEPS_STATE = os.path.join(STATE_DIR, "deps_state.json")      # 스킬별 마지막으로 설치한 requirements.txt 지문
EXCLUDE = os.path.join(STATE_DIR, "exclude.json")            # 이 PC에서만 뺄 스킬 (저장소에 올리지 않음)
RULES_REL = os.path.join("skills", "skill-portability", "RULES.md")
RULES_IMPORT = "@~/.claude/skills/skill-portability/RULES.md"
CHECKER = os.path.join(SKILLS_DIR, "skill-portability", "scripts", "check.py")
WIKI_SYNC = os.path.join(SKILLS_DIR, "knowledge-wiki", "scripts", "wiki_sync.py")
PC_SETUP = os.path.join(SKILLS_DIR, "pc-setup", "scripts", "setup.py")
WIKI_CONF = os.path.join(STATE_DIR, "wiki.json")             # 이 PC의 위키 폴더 위치
NOTES = os.path.join(STATE_DIR, "notes.json")                # quick이 남긴, 아직 알리지 않은 소식
QUICK_STAMP = os.path.join(STATE_DIR, "quick.stamp")         # 마지막으로 quick을 시작한 때
PRIV_LOCK = os.path.join(STATE_DIR, "private.lock")
PROG_SKIP = os.path.join(STATE_DIR, "programs_skip.json")    # 이 PC에는 깔지 않을 프로그램
PROG_TOLD = os.path.join(STATE_DIR, "programs_told.json")    # 없는 프로그램을 마지막으로 알린 때
MCP_TOLD = os.path.join(STATE_DIR, "mcp_told.json")
MCP_STATE = os.path.join(STATE_DIR, "mcp_state.json")         # MCP 연결별 마지막으로 맞춘 내용 지문
CONFLICTS = os.path.join(STATE_DIR, "conflicts")
GIT_ID = ["-c", "user.name=ont678-oss", "-c", "user.email=ont678-oss@users.noreply.github.com"]
# 한글 윈도우(cp949)에서도 명령 출력을 깨지지 않게 읽는다
TEXT = {"text": True, "encoding": "utf-8", "errors": "replace"}


def log(msg):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def bundled_list():
    # 1) Claude Code가 받아 둔 내 마켓플레이스 사본  2) 플러그인 기준 두 단계 위(로컬 폴더 마켓플레이스)
    cands = []
    km = load_json(os.path.join(CLAUDE_DIR, "plugins", "known_marketplaces.json"), {}) or {}
    loc = (km.get(OWN_MARKETPLACE) or {}).get("installLocation")
    if loc:
        cands.append(os.path.join(loc, "skills-list.json"))
    cands.append(os.path.join(CLAUDE_DIR, "plugins", "marketplaces", OWN_MARKETPLACE, "skills-list.json"))
    cands.append(os.path.join(PLUGIN_ROOT, "..", "..", "skills-list.json"))
    for p in cands:
        d = load_json(os.path.normpath(p))
        if d:
            return d
    return None


def fetch_list():
    local = bundled_list() or {}
    repo = local.get("repo") or DEFAULT_REPO
    branch = local.get("branch") or "main"
    url = "https://raw.githubusercontent.com/%s/%s/skills-list.json" % (repo, branch)
    try:
        with urllib.request.urlopen(url + "?t=%d" % time.time(), timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
            if isinstance(data.get("skills"), list):
                return data, "github"
    except Exception as e:
        log("목록 내려받기 실패, 사본 사용: %s" % e)
    if local.get("skills"):
        return local, "bundled"
    return None, "none"


def claude(*args, timeout=600):
    exe = shutil.which("claude") or shutil.which("claude.cmd") or shutil.which("claude.exe")
    if not exe:
        raise RuntimeError("claude 명령을 찾지 못함")
    p = subprocess.run([exe] + list(args), capture_output=True, timeout=timeout, **TEXT)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def installed_plugins():
    code, out = claude("plugin", "list", "--json", timeout=120)
    if code != 0:
        raise RuntimeError("plugin list 실패: " + out[-300:])
    data = json.loads(out[out.find("["):] if "[" in out else "[]")
    ids = set()
    for p in data if isinstance(data, list) else data.get("plugins", []):
        pid = p.get("id") or ("%s@%s" % (p.get("name"), p.get("marketplace")))
        ids.add(pid)
    return ids


def known_marketplaces():
    code, out = claude("plugin", "marketplace", "list", "--json", timeout=120)
    names = set()
    try:
        data = json.loads(out[out.find("["):]) if "[" in out else []
        for m in data:
            if m.get("name"):
                names.add(m["name"])
    except Exception:
        pass
    return names


def expand(p):
    return os.path.normpath(os.path.expanduser(p))


def install_skill_dir(item):
    name = item["name"]
    dest = os.path.join(SKILLS_DIR, name)
    if os.path.exists(dest):
        return None
    git = shutil.which("git")
    if not git:
        raise RuntimeError("git이 없음")
    tmp = tempfile.mkdtemp(prefix="skills-sync-")
    try:
        cmd = [git, "clone", "-q", "--depth", "1"]
        if item.get("ref"):
            cmd += ["--branch", item["ref"]]
        cmd += ["https://github.com/%s.git" % item["repo"], os.path.join(tmp, "src")]
        p = subprocess.run(cmd, capture_output=True, timeout=600, **TEXT)
        if p.returncode != 0:
            raise RuntimeError("clone 실패: " + p.stderr[-300:])
        src = os.path.normpath(os.path.join(tmp, "src", item.get("path") or "."))
        if not os.path.isfile(os.path.join(src, "SKILL.md")):
            raise RuntimeError("SKILL.md가 없음: " + item.get("path", "."))
        os.makedirs(SKILLS_DIR, exist_ok=True)
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".git"))
        return "설치"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def install_npx(item):
    if os.path.exists(expand(item["check"])):
        return None
    exe = shutil.which(item["command"][0]) or shutil.which(item["command"][0] + ".cmd")
    if not exe:
        raise RuntimeError("%s 명령이 없음 (Node.js 필요)" % item["command"][0])
    p = subprocess.run([exe] + item["command"][1:], capture_output=True, timeout=900, **TEXT)
    if p.returncode != 0 or not os.path.exists(expand(item["check"])):
        raise RuntimeError("실패: " + ((p.stdout or "") + (p.stderr or ""))[-300:])
    return "설치"


# ---------- 거꾸로 올리기 (1.1.0) ----------

def git(*args, cwd=None, timeout=300):
    exe = shutil.which("git")
    if not exe:
        raise RuntimeError("git이 없음")
    # 뒤에서 도는 작업이라 로그인 창을 띄우지 않는다. 로그인이 없으면 실패로 남긴다
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    p = subprocess.run([exe, "-c", "core.autocrlf=false"] + list(args), cwd=cwd, capture_output=True,
                       timeout=timeout, env=env, **TEXT)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def ensure_clone(repo, path):
    if os.path.isdir(os.path.join(path, ".git")):
        code, out = git("pull", "-q", "--ff-only", cwd=path)
        if code != 0:
            git("fetch", "-q", "origin", cwd=path)
            code, out = git("reset", "-q", "--hard", "origin/HEAD", cwd=path)
            if code != 0:
                raise RuntimeError("최신으로 맞추기 실패: " + out[-200:])
        return
    code, out = git("clone", "-q", "https://github.com/%s.git" % repo, path, timeout=600)
    if code != 0:
        raise RuntimeError("저장소를 받지 못함(깃허브 로그인 또는 저장소 확인): " + out[-200:])


def commit_push(path, msg):
    git("add", "-A", cwd=path)
    code, _ = git("diff", "--cached", "--quiet", cwd=path)
    if code == 0:
        return False
    code, out = git(*(GIT_ID + ["commit", "-q", "-m", msg]), cwd=path)
    if code != 0:
        raise RuntimeError("commit 실패: " + out[-200:])
    code, out = git("push", "-q", cwd=path)
    if code != 0:
        git(*(GIT_ID + ["pull", "-q", "--rebase"]), cwd=path)
        code, out = git("push", "-q", cwd=path)
        if code != 0:
            raise RuntimeError("push 실패(깃허브 로그인 확인): " + out[-200:])
    return True


def dir_hash(path):
    h = hashlib.sha256()
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d not in (".git", "__pycache__"))
        for f in sorted(files):
            fp = os.path.join(root, f)
            h.update(os.path.relpath(fp, path).replace("\\", "/").encode("utf-8") + b"\0")
            with open(fp, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


def replace_dir(src, dest):
    if os.path.lexists(dest):
        shutil.rmtree(dest)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".git", "__pycache__"))


def covered_names(data):
    # 공개 목록이 이미 맡고 있는 스킬 폴더 이름
    names = set()
    for item in data.get("skills", []):
        if item.get("type") == "skill-dir" and item.get("name"):
            names.add(item["name"])
        elif item.get("type") == "npx" and item.get("check"):
            names.add(os.path.basename(expand(item["check"])))
    return names


def is_linked(p):
    # npx 등이 만든 바로가기(심볼릭 링크·정션)는 다른 설치 도구 몫이라 건드리지 않는다
    if os.path.islink(p) or getattr(os.path, "isjunction", lambda x: False)(p):
        return True
    return os.path.normcase(os.path.realpath(p)) != os.path.normcase(os.path.abspath(p))


def excluded_skills():
    """이 PC에서만 뺄 스킬 이름. 파일이 없으면 빈 집합."""
    if not os.path.isfile(EXCLUDE):
        return set()
    data = load_json(EXCLUDE)
    names = data.get("skills") if isinstance(data, dict) else None
    if not isinstance(names, list):
        raise RuntimeError("exclude.json을 읽을 수 없음")
    return {n for n in names if isinstance(n, str)}


def own_skills(data):
    if not os.path.isdir(SKILLS_DIR):
        return set()
    skip = covered_names(data) | excluded_skills()
    out = set()
    for n in os.listdir(SKILLS_DIR):
        p = os.path.join(SKILLS_DIR, n)
        if n.startswith(".") or n in skip or is_linked(p) or not os.path.isdir(p):
            continue
        if os.path.isfile(os.path.join(p, "SKILL.md")):
            out.add(n)
    return out


class FileLock:
    """worker와 quick이 같은 저장소 사본을 동시에 만지지 않게 한다."""

    def __init__(self, path, wait=120, stale=900):
        self.path, self.wait, self.stale = path, wait, stale

    def __enter__(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        end = time.time() + self.wait
        while True:
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL))
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > self.stale:
                        os.remove(self.path)
                        continue
                except OSError:
                    continue
                if time.time() > end:
                    raise RuntimeError("다른 동기화가 아직 끝나지 않음")
                time.sleep(1)

    def __exit__(self, *a):
        try:
            os.remove(self.path)
        except OSError:
            pass


def sync_private(data, status):
    with FileLock(PRIV_LOCK):
        _sync_private(data, status)


def _sync_private(data, status):
    ensure_clone(PRIVATE_REPO, PRIV_WORK)
    repo_dir = os.path.join(PRIV_WORK, "skills")
    os.makedirs(repo_dir, exist_ok=True)
    base = load_json(PRIV_STATE, {}) or {}
    # 이 PC에서 뺀 스킬은 받지도 올리지도 않는다. 저장소의 사본은 건드리지 않는다
    remote = {n for n in os.listdir(repo_dir) if os.path.isfile(os.path.join(repo_dir, n, "SKILL.md"))} - excluded_skills()
    local = own_skills(data)
    up = []
    for n in sorted(local | remote):
        lp, rp = os.path.join(SKILLS_DIR, n), os.path.join(repo_dir, n)
        lh = dir_hash(lp) if n in local else None
        rh = dir_hash(rp) if n in remote else None
        if lh == rh:
            base[n] = lh
            continue
        if n in local and (n not in remote or lh != base.get(n)):
            # 이 PC에서 새로 만들었거나 고쳤다 -> 올린다 (양쪽이 다 고쳤으면 이 PC 쪽을 쓰고 다른 PC 쪽은 따로 남긴다)
            if n in remote and rh != base.get(n):
                keep = os.path.join(CONFLICTS, "%s %s" % (n, time.strftime("%Y-%m-%d %H%M%S")))
                os.makedirs(CONFLICTS, exist_ok=True)
                replace_dir(rp, keep)
                status.setdefault("conflicts", []).append({"skill": n, "copy": keep})
                log("%s: 두 PC가 모두 고침. 다른 PC 것을 %s 에 남김" % (n, keep))
            replace_dir(lp, rp)
            up.append(n)
            base[n] = lh
        elif n in remote and not os.path.lexists(lp):
            replace_dir(rp, lp)
            status["installed"].append(n)
            base[n] = rh
        elif n in remote and n in local:
            # 이 PC는 그대로인데 다른 PC가 고쳤다 -> 내려받는다
            replace_dir(rp, lp)
            status.setdefault("updated", []).append(n)
            base[n] = rh
    if up and commit_push(PRIV_WORK, "스킬 올림: " + ", ".join(up)):
        status.setdefault("uploaded", []).extend(up)
    save_json(PRIV_STATE, base)


# ---------- MCP 연결 맞추기 (1.4.0) ----------

SECRET_FLAG = re.compile(r"(?i)(key|token|secret|passw|auth|credential|bearer)")
LONG_TOKEN = re.compile(r"(?=[A-Za-z0-9_\-]*[0-9])(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{24,}")


def user_mcp():
    """모든 폴더에서 쓰도록 등록한(user 범위) MCP 서버. 특정 폴더 전용은 다른 PC에 그 폴더가 없을 수 있어 뺀다."""
    path = os.path.join(HOME, ".claude.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("mcpServers") or {}


def swap_home(v, out):
    """PC마다 다른 사용자 폴더를 {HOME}으로 바꾸거나(out) 되돌린다."""
    if isinstance(v, str):
        if not out:
            return v.replace("{HOME}", HOME)
        for h in (HOME, HOME.replace("\\", "/")):
            v = re.sub(re.escape(h), "{HOME}", v, flags=re.I)
        return v
    if isinstance(v, list):
        return [swap_home(x, out) for x in v]
    if isinstance(v, dict):
        return {k: swap_home(x, out) for k, x in v.items()}
    return v


def mcp_secrets(cfg):
    """비밀값이 들어 있을 만한 곳의 이름. 하나라도 있으면 설정값을 올리지 않고 이름만 올린다."""
    found = ["env:" + k for k in (cfg.get("env") or {})] + ["header:" + k for k in (cfg.get("headers") or {})]
    prev = ""
    for a in cfg.get("args") or []:
        a = str(a)
        if LONG_TOKEN.search(a) or (a.startswith("-") and "=" in a and SECRET_FLAG.search(a.split("=")[0])) \
                or (prev.startswith("-") and SECRET_FLAG.search(prev) and not a.startswith("-")):
            found.append("args")
        prev = a
    url = cfg.get("url") or ""
    if "?" in url or "@" in url or LONG_TOKEN.search(url):
        found.append("url")
    known = {"type", "command", "args", "url", "env", "headers", "timeout", "alwaysLoad"}
    return sorted(set(found + ["설정:" + k for k in cfg if k not in known]))


def mcp_print(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def sync_mcp(status):
    with FileLock(PRIV_LOCK):
        _sync_mcp(status)


def _sync_mcp(status):
    ensure_clone(PRIVATE_REPO, PRIV_WORK)
    path = os.path.join(PRIV_WORK, "mcp", "servers.json")
    remote = load_json(path, {}) or {}
    local = user_mcp()
    base = load_json(MCP_STATE, {}) or {}
    up, need = [], []
    for n in sorted(set(local) | set(remote)):
        if n in local:
            sec = mcp_secrets(local[n])
            entry = {"needs": sec} if sec else {"config": swap_home(local[n], True)}
            lh = mcp_print(entry)
        rh = mcp_print(remote[n]) if n in remote else None
        if n in local and (lh == rh or n in remote and "needs" in remote[n]):
            base[n] = rh                                   # 같거나, 비밀값이 있어 PC마다 따로 두는 연결
        elif n in local and (n not in remote or lh != base.get(n)):
            remote[n] = entry
            base[n] = lh
            up.append(n)
        elif n not in local and n in base:
            continue                                       # 이 PC에서 일부러 뺀 연결은 되살리지 않는다
        elif "needs" in remote[n]:
            need.append("%s(비밀 키를 이 PC에서 따로 넣어야 함)" % n)
        else:
            cfg = swap_home(remote[n]["config"], False)
            cmd = cfg.get("command")
            if cmd and not shutil.which(cmd):
                need.append("%s(프로그램 %s 설치 필요)" % (n, os.path.basename(cmd)))
                continue
            if n in local:
                claude("mcp", "remove", "--scope", "user", n, timeout=60)
            code, out = claude("mcp", "add-json", "--scope", "user", n, json.dumps(cfg, ensure_ascii=False), timeout=60)
            if code != 0:                                  # 하나가 안 돼도 나머지는 계속 맞춘다
                log("MCP %s 추가 실패: %s" % (n, out[-200:].strip()))
                need.append("%s(자동 추가 실패)" % n)
                continue
            base[n] = rh
            status.setdefault("mcp", []).append(n)
    if up:
        save_json(path, remote)
        if commit_push(PRIV_WORK, "MCP 연결: " + ", ".join(up)):
            status.setdefault("uploaded", []).extend("MCP " + n for n in up)
    save_json(MCP_STATE, base)
    status["mcp_need"] = need


# ---------- 클로드와 함께 쓰는 프로그램 맞추기 (1.4.0) ----------
# 목록만 자동으로 맞춘다. 설치는 관리자 승인 창이 뜨거나 회사 PC 규정에 걸릴 수 있어 사용자가 허락한 뒤에만 한다.

NOT_PROGRAMS = {"Anthropic.ClaudeCode", "Anthropic.Claude", "npm", "corepack", "@anthropic-ai/claude-code"}


def run_quiet(cmd, timeout):
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
    return subprocess.run(cmd, capture_output=True, timeout=timeout, **TEXT, **kw)


def npm_globals():
    exe = shutil.which("npm") or shutil.which("npm.cmd")
    if not exe:
        return set()
    try:
        out = run_quiet([exe, "ls", "-g", "--depth=0", "--json"], 60).stdout
        return set(json.loads(out or "{}").get("dependencies") or {}) - NOT_PROGRAMS
    except Exception as e:
        log("npm 목록 읽기 실패: %s" % e)
        return set()


def winget_tools():
    """winget으로 깐 명령 도구(ffmpeg, yt-dlp 등)만 찾는다. 메신저나 게임 같은 일반 앱은 여기에 들어오지 않는다."""
    root = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
    out = {}
    if not os.path.isdir(root):
        return out
    for d in os.listdir(root):
        pid = d.split("_Microsoft.Winget.Source")[0]
        if pid == d or pid in NOT_PROGRAMS:
            continue
        exes = {os.path.splitext(f)[0] for _, _, fs in os.walk(os.path.join(root, d)) for f in fs if f.lower().endswith(".exe")}
        if exes:
            out[pid] = sorted(exes)
    return out


def has_program(p, npm, tools):
    if p.get("npm"):
        return p["npm"] in npm
    if p.get("winget") in tools:
        return True
    for c in p.get("check") or []:
        path = os.path.expandvars(os.path.expanduser(c))
        if os.path.isfile(path) if ("/" in path or "\\" in path) else shutil.which(path):
            return True
    return False


def prog_path():
    return os.path.join(PRIV_WORK, "programs", "list.json")


def missing_programs():
    skip = set(load_json(PROG_SKIP, []) or [])
    npm, tools = npm_globals(), winget_tools()
    return [p for p in load_json(prog_path(), []) or [] if p["name"] not in skip and not has_program(p, npm, tools)]


def save_programs(items, msg):
    save_json(prog_path(), sorted(items, key=lambda p: p["name"].lower()))
    return commit_push(PRIV_WORK, msg)


def sync_programs(status):
    with FileLock(PRIV_LOCK):
        ensure_clone(PRIVATE_REPO, PRIV_WORK)
        items = load_json(prog_path(), []) or []
        known = {p.get("winget") for p in items} | {p.get("npm") for p in items}
        new = [{"name": pid.split(".")[-1], "winget": pid, "check": ex} for pid, ex in winget_tools().items() if pid not in known]
        new += [{"name": n, "npm": n} for n in npm_globals() if n not in known]
        if new and save_programs(items + new, "프로그램 목록: " + ", ".join(p["name"] for p in new)):
            status.setdefault("uploaded", []).extend("프로그램 " + p["name"] for p in new)
        status["programs_missing"] = [p["name"] for p in missing_programs()]


def programs_cmd(args):
    """programs [list] | add <이름> <winget:ID|npm:이름|manual> [확인할 명령] [설명] | install [이름...] | skip <이름...>"""
    act = args[0] if args else "list"
    if act == "skip":
        save_json(PROG_SKIP, sorted(set(load_json(PROG_SKIP, []) or []) | set(args[1:])))
        return {"skip": load_json(PROG_SKIP)}
    with FileLock(PRIV_LOCK):
        ensure_clone(PRIVATE_REPO, PRIV_WORK)
        items = load_json(prog_path(), []) or []
        if act == "add":
            kind, _, pid = args[2].partition(":")
            if kind not in ("winget", "npm", "manual") or (kind != "manual" and not pid):
                return {"error": "winget:ID, npm:이름, manual 중 하나로 적을 것"}
            p = {"name": args[1]}
            if kind != "manual":
                p[kind] = pid
            if len(args) > 3 and args[3]:
                p["check"] = args[3].split(",")
            if len(args) > 4:
                p["note"] = args[4]
            save_programs([x for x in items if x["name"] != p["name"]] + [p], "프로그램 목록: " + p["name"])
            return {"added": p}
        miss = missing_programs()
    if act != "install":
        return {"all": items, "missing": miss}
    res = {"installed": [], "failed": [], "manual": []}
    for p in miss:
        if len(args) > 1 and p["name"] not in args[1:]:
            continue
        if p.get("winget"):
            cmd = [shutil.which("winget") or "winget", "install", "--id", p["winget"], "-e", "--source", "winget", "--silent",
                   "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"]
        elif p.get("npm"):
            cmd = [shutil.which("npm") or shutil.which("npm.cmd") or "npm", "install", "-g", p["npm"]]
        else:
            res["manual"].append({"name": p["name"], "note": p.get("note", "공식 사이트에서 설치")})
            continue
        try:
            r = run_quiet(cmd, 1800)
            if r.returncode == 0:
                res["installed"].append(p["name"])
            else:
                res["failed"].append({"name": p["name"], "error": ((r.stdout or "") + (r.stderr or ""))[-300:]})
        except Exception as e:
            res["failed"].append({"name": p["name"], "error": str(e)[:300]})
    log("프로그램 설치: %s, 실패 %s" % (res["installed"], [f["name"] for f in res["failed"]]))
    return res


def sync_wiki(status):
    """지식 위키를 맞춘다. knowledge-wiki 스킬이 없는 PC에서는 아무 일도 하지 않는다."""
    if not os.path.isfile(WIKI_SYNC):
        return
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
    r = subprocess.run([sys.executable, WIKI_SYNC, "run"], capture_output=True, timeout=1200, **TEXT, **kw)
    res = json.loads(r.stdout)
    status["wiki"] = res
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or "알 수 없는 오류")


def add_notes(status):
    """사용자에게 알릴 것만 모아 둔다. 다음 시작 때 한 번 알리고 지운다."""
    n = load_json(NOTES, {}) or {}
    wiki = status.get("wiki") or {}
    got = [os.path.splitext(os.path.basename(f))[0] for f in wiki.get("received", [])
           if f.endswith(".md") and not os.path.basename(f).startswith(("0. ", "CLAUDE"))]
    for key, new in (("skills", status.get("installed", []) + status.get("updated", [])), ("wiki", got),
                     ("mcp", status.get("mcp", [])),
                     ("wiki_conflicts", wiki.get("conflicts", [])), ("skill_conflicts", status.get("conflicts", [])),
                     ("too_big", wiki.get("too_big", []))):
        old = n.get(key, [])
        n[key] = old + [x for x in new if x not in old]
    told = load_json(MCP_TOLD, []) or []                   # 준비가 필요하다는 안내는 연결마다 한 번만 한다
    n["mcp_need"] = n.get("mcp_need", []) + [x for x in status.get("mcp_need", []) if x not in told]
    save_json(MCP_TOLD, sorted(set(told) | set(status.get("mcp_need", []))))
    if status.get("programs_missing"):                     # 없는 프로그램은 일주일에 한 번만 알린다
        seen = load_json(PROG_TOLD, {}) or {}
        due = [x for x in status["programs_missing"] if time.time() - seen.get(x, 0) > 7 * 86400]
        n["programs"] = n.get("programs", []) + [x for x in due if x not in n.get("programs", [])]
        save_json(PROG_TOLD, dict(seen, **{x: time.time() for x in due}))
    n["failed"] = status.get("failed", [])
    save_json(NOTES, n)


def quick():
    """직접 만든 스킬과 위키만 빠르게 맞춘다."""
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(QUICK_STAMP, "w") as f:
        f.write(str(time.time()))
    status = {"installed": [], "failed": []}
    for label, fn in (("비공개 스킬 보관소", lambda: sync_private(bundled_list() or {}, status)),
                      ("지식 위키", lambda: sync_wiki(status)),
                      ("MCP 연결", lambda: sync_mcp(status))):
        try:
            fn()
        except Exception as e:
            status["failed"].append({"name": label, "error": str(e)[:300]})
            log("%s 실패: %s" % (label, e))
    add_notes(status)
    log("빠른 맞춤: 스킬 받음 %s, 스킬 올림 %s, 위키 받음 %d, 위키 올림 %d, 실패 %d" % (
        status["installed"] + status.get("updated", []), status.get("uploaded", []),
        len((status.get("wiki") or {}).get("received", [])), len((status.get("wiki") or {}).get("sent", [])),
        len(status["failed"])))
    return status


def changed_since(ts):
    """마지막 quick 뒤에 직접 만든 스킬이나 위키가 바뀌었는지 파일 시각만 보고 빠르게 판단한다."""
    roots = [os.path.join(SKILLS_DIR, n) for n in own_skills(bundled_list() or {})]
    wiki = (load_json(WIKI_CONF, {}) or {}).get("path")
    if wiki:
        roots.append(wiki)
    for root in roots:
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if x not in (".git", "__pycache__", "node_modules", ".trash")]
            # 폴더 시각도 본다: 지우거나 이름만 바꾼 경우는 파일 시각에 드러나지 않는다
            for p in [d] + [os.path.join(d, f) for f in files if not f.startswith("workspace")]:
                try:
                    if os.path.getmtime(p) > ts and os.path.basename(p) != ".obsidian":
                        return True
                except OSError:
                    pass
    return False


def turn():
    try:
        with open(QUICK_STAMP) as f:
            ts = float(f.read())
    except Exception:
        ts = 0
    if changed_since(ts):
        spawn("quick")


def ensure_global_rules(status):
    """~/.claude/CLAUDE.md에 공통 규칙 불러오기 줄을 넣는다. 이미 있으면 그대로 둔다."""
    if not os.path.isfile(os.path.join(CLAUDE_DIR, RULES_REL)):
        return
    path = os.path.join(CLAUDE_DIR, "CLAUDE.md")
    text = ""
    if os.path.isfile(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    if RULES_IMPORT in text:
        return
    block = ("\n" if text and not text.endswith("\n") else "") + \
        "\n<!-- skills-sync: 두 PC 공용 스킬 규칙 (지우면 다음 동기화 때 다시 생김) -->\n" + RULES_IMPORT + "\n"
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(block)
    status.setdefault("configured", []).append("CLAUDE.md 공통 규칙")
    log("CLAUDE.md에 공통 규칙 불러오기 추가")


def install_requirements(data, status):
    """직접 만든 스킬의 requirements.txt가 바뀌었으면 이 PC에 설치한다."""
    state = load_json(DEPS_STATE, {}) or {}
    for n in sorted(own_skills(data)):
        req = os.path.join(SKILLS_DIR, n, "requirements.txt")
        if not os.path.isfile(req):
            continue
        with open(req, "rb") as f:
            h = hashlib.sha256(f.read()).hexdigest()
        if state.get(n) == h:
            continue
        try:
            r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", req],
                               capture_output=True, timeout=1800, **TEXT)
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout)[-300:])
            state[n] = h
            status.setdefault("deps", []).append(n)
            log("%s: requirements.txt 설치" % n)
        except Exception as e:
            status["failed"].append({"name": "%s 패키지" % n, "error": str(e)[:300]})
            log("%s 패키지 설치 실패: %s" % (n, e))
    save_json(DEPS_STATE, state)


def pc_setup(status):
    """pc-setup 스킬이 정한 프로그램 중 이 PC에 빠진 것을 설치한다."""
    if not os.path.isfile(PC_SETUP) or "pc-setup" in excluded_skills():
        return
    r = run_quiet([sys.executable, PC_SETUP, "--json"], 1500)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout)[-300:])
    res = json.loads(r.stdout)
    status["installed"].extend("프로그램 " + n for n in res.get("installed", []))
    status["failed"].extend({"name": "프로그램 " + f["name"], "error": f["error"]} for f in res.get("failed", []))
    if res.get("installed") or res.get("failed"):
        log("프로그램 자동 설치: %s, 실패 %s" % (res.get("installed"), res.get("failed")))


def portability_check(status):
    """다른 PC에서 깨질 스킬(error)과 이 PC에 없는 준비물(local)을 찾는다."""
    if not os.path.isfile(CHECKER):
        return
    try:
        r = subprocess.run([sys.executable, CHECKER, "--json"], capture_output=True, timeout=300, **TEXT)
        issues = json.loads(r.stdout or "[]")
    except Exception as e:
        log("이식성 검사 실패: %s" % e)
        return
    skip = excluded_skills()
    keep = [{"skill": i["skill"], "level": i["level"], "msg": i["msg"]} for i in issues
            if i.get("level") in ("error", "local") and i["skill"] not in skip]
    status["portability"] = keep


def collect_plugins(data, have, status):
    listed = {(i.get("plugin"), i.get("marketplace")) for i in data.get("skills", []) if i.get("type") == "plugin"}
    km = load_json(os.path.join(CLAUDE_DIR, "plugins", "known_marketplaces.json"), {}) or {}
    new = []
    for pid in sorted(have):
        if "@" not in pid:
            continue
        name, mk = pid.split("@", 1)
        if mk == OWN_MARKETPLACE or mk in SETUP_MARKETPLACES or (name, mk) in listed:
            continue
        src = (km.get(mk) or {}).get("source") or {}
        if src.get("source") != "github" or not src.get("repo"):
            log("%s: 깃허브 마켓플레이스가 아니라 목록에 올리지 않음" % pid)
            continue
        new.append({"type": "plugin", "plugin": name, "marketplace": mk, "repo": src["repo"], "note": "자동 추가"})
    if not new:
        return
    ensure_clone(DEFAULT_REPO, PUB_WORK)
    path = os.path.join(PUB_WORK, "skills-list.json")
    lst = load_json(path, {}) or {}
    have_ids = {(i.get("plugin"), i.get("marketplace")) for i in lst.get("skills", [])}
    added = [x for x in new if (x["plugin"], x["marketplace"]) not in have_ids]
    if not added:
        return
    lst.setdefault("skills", []).extend(added)
    # 사람이 고치기 쉽게 항목 하나를 한 줄로 쓴다(기존 모양 유지)
    head = {k: v for k, v in lst.items() if k != "skills"}
    lines = ["{"] + ['  %s: %s,' % (json.dumps(k), json.dumps(v, ensure_ascii=False)) for k, v in head.items()]
    items = [json.dumps(x, ensure_ascii=False) for x in lst["skills"]]
    lines += ['  "skills": ['] + ["    " + x + ("," if i < len(items) - 1 else "") for i, x in enumerate(items)] + ["  ]", "}"]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    if commit_push(PUB_WORK, "플러그인 자동 추가: " + ", ".join(x["plugin"] for x in added)):
        status.setdefault("uploaded", []).extend(x["plugin"] for x in added)


def worker():
    os.makedirs(STATE_DIR, exist_ok=True)
    if os.path.exists(LOCK) and time.time() - os.path.getmtime(LOCK) < 1800:
        return load_json(STATUS, {})
    open(LOCK, "w").close()
    status = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "ts": time.time(), "version": VERSION, "installed": [], "failed": [], "skipped": [], "shown": False}
    try:
        # 1) 내 마켓플레이스와 이 플러그인을 최신으로 (남의 플러그인은 자동 업데이트하지 않는다)
        claude("plugin", "marketplace", "update", OWN_MARKETPLACE, timeout=300)
        claude("plugin", "update", "skills-sync@" + OWN_MARKETPLACE, timeout=300)

        data, source = fetch_list()
        status["list_source"] = source
        if not data:
            status["failed"].append({"name": "skills-list.json", "error": "목록을 읽지 못함"})
            return status
        have = installed_plugins()
        markets = known_marketplaces()
        for item in data["skills"]:
            t = item.get("type")
            label = item.get("plugin") or item.get("name") or "?"
            if item.get("disabled"):
                continue
            try:
                if t == "plugin":
                    pid = "%s@%s" % (item["plugin"], item["marketplace"])
                    if pid in have:
                        continue
                    if item["marketplace"] not in markets:
                        code, out = claude("plugin", "marketplace", "add", item["repo"], timeout=600)
                        if code != 0:
                            raise RuntimeError("마켓플레이스 추가 실패: " + out[-300:])
                        markets.add(item["marketplace"])
                    code, out = claude("plugin", "install", pid, "--scope", "user", timeout=900)
                    if code != 0:
                        raise RuntimeError(out[-300:])
                    status["installed"].append(label)
                elif t == "skill-dir":
                    if install_skill_dir(item):
                        status["installed"].append(label)
                elif t == "npx":
                    if install_npx(item):
                        status["installed"].append(label)
                else:
                    status["skipped"].append(label)
            except Exception as e:
                status["failed"].append({"name": label, "error": str(e)[:300]})
                log("%s 실패: %s" % (label, e))
        # 2) 이 PC에 새로 생긴 것을 올리고, 다른 PC가 만든 스킬을 받는다
        with open(QUICK_STAMP, "w") as f:
            f.write(str(time.time()))
        for label, fn in (("비공개 스킬 보관소", lambda: sync_private(data, status)),
                          ("지식 위키", lambda: sync_wiki(status)),
                          ("MCP 연결", lambda: sync_mcp(status)),
                          ("프로그램 자동 설치", lambda: pc_setup(status)),
                          ("프로그램 목록", lambda: sync_programs(status)),
                          ("플러그인 목록 올리기", lambda: collect_plugins(data, have, status)),
                          ("공통 규칙", lambda: ensure_global_rules(status)),
                          ("스킬 패키지 설치", lambda: install_requirements(data, status)),
                          ("이식성 검사", lambda: portability_check(status))):
            try:
                fn()
            except Exception as e:
                status["failed"].append({"name": label, "error": str(e)[:300]})
                log("%s 실패: %s" % (label, e))
        add_notes({"wiki": status.get("wiki"), "mcp": status.get("mcp", []), "mcp_need": status.get("mcp_need", []),
                   "programs_missing": status.get("programs_missing", []), "conflicts": status.get("conflicts", [])})
        log("완료: 설치 %s, 갱신 %s, 올림 %s, 실패 %d" % (status["installed"], status.get("updated", []),
                                                    status.get("uploaded", []), len(status["failed"])))
        return status
    finally:
        prev = load_json(STATUS, {}) or {}
        # 아직 알리지 않은 지난 설치 내역은 이어 붙인다
        if not prev.get("shown"):
            status["installed"] = prev.get("installed", []) + [x for x in status["installed"] if x not in prev.get("installed", [])]
        save_json(STATUS, status)
        try:
            os.remove(LOCK)
        except OSError:
            pass


def brief(items, limit=5):
    return ", ".join(items[:limit]) + (" 외 %d개" % (len(items) - limit) if len(items) > limit else "")


def report_notes():
    n = load_json(NOTES, {}) or {}
    lines = []
    if n.get("skills"):
        lines.append("[skills-sync] 다른 PC에서 만들거나 고친 스킬을 받아 왔습니다: %s." % brief(n["skills"]))
    if n.get("wiki"):
        lines.append("[skills-sync] 다른 PC에서 위키에 넣은 글 %d개를 받아 왔습니다: %s." % (len(n["wiki"]), brief(n["wiki"])))
    if n.get("mcp"):
        lines.append("[skills-sync] 다른 PC에서 쓰는 MCP 연결을 이 PC에도 추가했습니다: %s. 새 대화부터 쓸 수 있고, 로그인이 필요한 것은 이 PC에서 한 번 로그인해야 합니다." % brief(n["mcp"]))
    if n.get("mcp_need"):
        lines.append("[skills-sync] 다른 PC에는 있지만 이 PC에서 준비가 필요한 MCP 연결: %s. 사용자에게 알리고 원하면 도울 것." % brief(n["mcp_need"]))
    if n.get("programs"):
        lines.append("[skills-sync] 다른 PC에서 클로드와 함께 쓰지만 이 PC에는 없는 프로그램: %s. 사용자에게 알리고 설치할지 물을 것. "
                     "허락하면 python \"%s\" programs install 로 한 번에 설치하고, 이 PC에 필요 없다고 하면 programs skip <이름>."
                     % (brief(n["programs"], 10), os.path.abspath(__file__).replace("\\", "/")))
    if n.get("wiki_conflicts"):
        lines.append("[skills-sync] 두 PC가 같은 위키 글을 고쳐 둘 다 남겼습니다: %s. 사용자에게 알리고, 원하면 두 글을 하나로 합친 뒤 사본을 지울 것."
                     % brief([c["copy"] for c in n["wiki_conflicts"]]))
    if n.get("skill_conflicts"):
        lines.append("[skills-sync] 두 PC가 같은 스킬을 고쳤습니다. 이 PC 것을 쓰고 다른 PC 것은 따로 남겼습니다: %s. 사용자에게 알리고, 원하면 합칠 것."
                     % brief(["%s(%s)" % (c["skill"], c["copy"]) for c in n["skill_conflicts"]]))
    if n.get("too_big"):
        lines.append("[skills-sync] 50MB가 넘어 이 PC에만 있는 위키 파일: %s." % brief(n["too_big"]))
    if n.get("failed"):
        lines.append("[skills-sync] 자동 맞춤 실패: %s. 사용자에게 알릴 것. 자세한 내용은 ~/.claude/skills-sync/sync.log"
                     % "; ".join("%s(%s)" % (f["name"], f["error"][:120]) for f in n["failed"]))
    return "\n".join(lines)


def report(st, force=False):
    if not st:
        return ""
    if st.get("shown") and not force:
        return ""
    lines = []
    if st.get("installed"):
        lines.append("[skills-sync] 다른 PC 목록에 맞춰 새로 설치한 스킬: %s. Claude Code를 다시 시작하면 쓸 수 있습니다." % ", ".join(st["installed"]))
    if st.get("updated"):
        lines.append("[skills-sync] 다른 PC에서 고친 스킬을 받아 왔습니다: %s." % ", ".join(st["updated"]))
    if st.get("uploaded"):
        lines.append("[skills-sync] 이 PC에서 새로 생긴 것을 다른 PC용으로 올렸습니다: %s." % ", ".join(st["uploaded"]))
    if st.get("deps"):
        lines.append("[skills-sync] 스킬이 쓰는 파이썬 패키지를 이 PC에 설치했습니다: %s." % ", ".join(st["deps"]))
    port = st.get("portability") or []
    errs = [i for i in port if i["level"] == "error"]
    locs = [i for i in port if i["level"] == "local"]
    if errs:
        names = sorted({i["skill"] for i in errs})
        lines.append("[skills-sync] 다른 PC에서 똑같이 동작하지 않을 수 있는 스킬 %d개: %s. 예: %s — %s. "
                     "skill-portability 규칙대로 고칠 것(검사: python ~/.claude/skills/skill-portability/scripts/check.py)."
                     % (len(names), ", ".join(names), errs[0]["skill"], errs[0]["msg"][:120]))
    if locs:
        lines.append("[skills-sync] 이 PC에 없는 스킬 준비물: %s." % "; ".join("%s(%s)" % (i["skill"], i["msg"][:80]) for i in locs[:4]))
    if st.get("failed"):
        lines.append("[skills-sync] 설치 실패: %s. 자세한 내용은 ~/.claude/skills-sync/sync.log" % ", ".join(f["name"] for f in st["failed"]))
    return "\n".join(lines)


def spawn(mode):
    # 시작이나 답변을 막지 않도록 뒤에서 돌린다
    kw = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | NEW_PROCESS_GROUP (자식 프로그램의 빈 창이 뜨지 않게)
    else:
        kw["start_new_session"] = True
    subprocess.Popen([sys.executable, os.path.abspath(__file__), mode], **kw)


def hook():
    st = load_json(STATUS, {}) or {}
    msg = "\n".join(x for x in (report(st), report_notes()) if x)
    if msg:
        # Claude Code는 훅 출력을 UTF-8로 읽는다. 한글 윈도우 기본값(cp949)으로 쓰면 글자가 깨진다
        sys.stdout.buffer.write((msg + "\n").encode("utf-8"))
        sys.stdout.flush()
        st["shown"] = True
        save_json(STATUS, st)
        save_json(NOTES, {})
    # 20분 안이면 스킬과 위키만 맞춘다. 새 버전으로 바뀐 직후에는 기다리지 않고 전체를 돌린다
    fresh = time.time() - float(st.get("ts") or 0) < MIN_INTERVAL and st.get("version") == VERSION
    spawn("quick" if fresh else "worker")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "hook"
    if mode == "hook":
        try:
            hook()
        except Exception as e:
            log("hook 오류: %s" % e)
    elif mode == "worker":
        worker()
    elif mode == "programs":
        try:
            out = programs_cmd(sys.argv[2:])
        except Exception as e:
            out = {"error": str(e)[:300]}
        sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    elif mode == "quick":
        quick()
    elif mode == "turn":
        try:
            turn()
        except Exception as e:
            log("turn 오류: %s" % e)
    elif mode == "run":
        if os.path.exists(LOCK):
            os.remove(LOCK)
        st = worker()
        sys.stdout.buffer.write((json.dumps(st, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    elif mode == "status":
        sys.stdout.buffer.write((json.dumps(load_json(STATUS, {}), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
