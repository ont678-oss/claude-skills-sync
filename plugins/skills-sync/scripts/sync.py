#!/usr/bin/env python3
"""skills-sync: skills-list.json에 적힌 스킬을 이 PC에 맞춰 설치한다.

  sync.py hook    Claude Code 시작 때 훅이 부른다. 지난 결과를 짧게 알리고, 설치는 뒤에서 돌린다.
  sync.py worker  실제 설치. 빠진 것만 설치하고, 이미 있는 남의 스킬은 건드리지 않는다.
  sync.py run     worker를 앞에서 돌리고 결과를 출력한다(수동 실행용).
  sync.py status  지난 결과만 출력한다.

목록은 GitHub의 skills-list.json을 먼저 읽고, 실패하면 이 플러그인과 함께 받은 사본을 쓴다.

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
MIN_INTERVAL = 20 * 60  # 20분 안에는 다시 돌지 않는다
DEFAULT_REPO = "ont678-oss/claude-skills-sync"
PRIVATE_REPO = "ont678-oss/claude-private-skills"
PUB_WORK = os.path.join(HOME, "claude-skills-sync")          # 공개 목록 작업 사본 (add-skill과 같은 위치)
PRIV_WORK = os.path.join(STATE_DIR, "private")               # 비공개 스킬 작업 사본
PRIV_STATE = os.path.join(STATE_DIR, "private_state.json")   # 스킬별 마지막으로 맞춘 내용 지문
DEPS_STATE = os.path.join(STATE_DIR, "deps_state.json")      # 스킬별 마지막으로 설치한 requirements.txt 지문
EXCLUDE = os.path.join(STATE_DIR, "exclude.json")            # 이 PC에서만 뺄 스킬 (저장소에 올리지 않음)
RULES_REL = os.path.join("skills", "skill-portability", "RULES.md")
RULES_IMPORT = "@~/.claude/skills/skill-portability/RULES.md"
CHECKER = os.path.join(SKILLS_DIR, "skill-portability", "scripts", "check.py")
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


def sync_private(data, status):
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
            # 이 PC에서 새로 만들었거나 고쳤다 -> 올린다 (양쪽이 다 고쳤으면 이 PC 쪽이 이긴다)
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
        if mk == OWN_MARKETPLACE or (name, mk) in listed:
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
    status = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "ts": time.time(), "installed": [], "failed": [], "skipped": [], "shown": False}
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
        for label, fn in (("비공개 스킬 보관소", lambda: sync_private(data, status)),
                          ("플러그인 목록 올리기", lambda: collect_plugins(data, have, status)),
                          ("공통 규칙", lambda: ensure_global_rules(status)),
                          ("스킬 패키지 설치", lambda: install_requirements(data, status)),
                          ("이식성 검사", lambda: portability_check(status))):
            try:
                fn()
            except Exception as e:
                status["failed"].append({"name": label, "error": str(e)[:300]})
                log("%s 실패: %s" % (label, e))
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


def hook():
    st = load_json(STATUS, {})
    msg = report(st)
    if msg:
        # Claude Code는 훅 출력을 UTF-8로 읽는다. 한글 윈도우 기본값(cp949)으로 쓰면 글자가 깨진다
        sys.stdout.buffer.write((msg + "\n").encode("utf-8"))
        sys.stdout.flush()
        st["shown"] = True
        save_json(STATUS, st)
    if time.time() - float((st or {}).get("ts") or 0) < MIN_INTERVAL:
        return
    # 시작을 막지 않도록 설치는 뒤에서 돌린다
    kw = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "worker"], **kw)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "hook"
    if mode == "hook":
        try:
            hook()
        except Exception as e:
            log("hook 오류: %s" % e)
    elif mode == "worker":
        worker()
    elif mode == "run":
        if os.path.exists(LOCK):
            os.remove(LOCK)
        st = worker()
        sys.stdout.buffer.write((json.dumps(st, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    elif mode == "status":
        sys.stdout.buffer.write((json.dumps(load_json(STATUS, {}), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
