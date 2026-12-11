#!/usr/bin/env python3
"""skills-sync: skills-list.json에 적힌 스킬을 이 PC에 맞춰 설치한다.

  sync.py hook    Claude Code 시작 때 훅이 부른다. 지난 결과를 짧게 알리고, 설치는 뒤에서 돌린다.
  sync.py worker  실제 설치. 빠진 것만 설치하고, 이미 있는 남의 스킬은 건드리지 않는다.
  sync.py run     worker를 앞에서 돌리고 결과를 출력한다(수동 실행용).
  sync.py status  지난 결과만 출력한다.

목록은 GitHub의 skills-list.json을 먼저 읽고, 실패하면 이 플러그인과 함께 받은 사본을 쓴다.
"""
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
        log("완료: 설치 %s, 실패 %d" % (status["installed"], len(status["failed"])))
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
        print(json.dumps(st, ensure_ascii=False, indent=2))
    elif mode == "status":
        print(json.dumps(load_json(STATUS, {}), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
