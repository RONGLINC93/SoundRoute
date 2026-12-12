#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""推送本地改动到 origin/main。

用法：python push.py [提交说明]（说明省略时默认 "update 日期"）
凭据：从 .env 读取 GITHUB_TOKEN，未配置时沿用系统 Git 凭据。
"""
import base64
import io
import os
import subprocess
import sys
import time
import traceback
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BRANCH = "main"
GIT_BASE = ["git", "-c", "safe.directory=" + ROOT.as_posix()]
AUTH = []


def load_env() -> dict:
    data = {}
    p = ROOT / ".env"
    if p.exists():
        with io.open(p, encoding="utf-8-sig", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    data[k.strip()] = v.strip().strip("'").strip('"')
    return data


def build_auth() -> list:
    token = load_env().get("GITHUB_TOKEN", "")
    if not token:
        return []
    b64 = base64.b64encode(("x-access-token:" + token).encode("utf-8")).decode("ascii")
    return ["-c", "http.https://github.com/.extraheader=AUTHORIZATION: basic " + b64]


def git(args, *, auth=False, check=True, quiet=False):
    cmd = GIT_BASE + (AUTH if auth else []) + list(args)
    if not quiet:
        print("$ git " + " ".join(args))
    r = subprocess.run(cmd, cwd=ROOT, text=True, encoding="utf-8", errors="replace",
                       capture_output=quiet)
    if check and r.returncode != 0:
        if quiet and (r.stdout or r.stderr):
            print((r.stdout or "") + (r.stderr or ""))
        sys.exit(f"[x] git 命令失败：git {' '.join(args)}（退出码 {r.returncode}）")
    return r


def ensure_repo():
    if git(["rev-parse", "--is-inside-work-tree"], check=False, quiet=True).returncode != 0:
        git(["init", "-b", BRANCH])
        url = load_env().get("GITHUB_REPO_URL", "").rstrip("/")
        if not url:
            sys.exit("[x] 新仓库需要 .env 中配置 GITHUB_REPO_URL")
        git(["remote", "add", "origin", url])


def remote_has_branch() -> bool:
    r = git(["ls-remote", "--exit-code", "--heads", "origin", BRANCH],
            auth=True, check=False, quiet=True)
    return r.returncode == 0


def main():
    global AUTH
    AUTH = build_auth()
    print("[i] 凭据：使用 .env 中的 GITHUB_TOKEN" if AUTH else "[i] 凭据：使用系统 Git 凭据")
    ensure_repo()

    message = " ".join(sys.argv[1:]).strip() or "update " + date.today().isoformat()
    git(["add", "-A"])
    if git(["diff", "--cached", "--quiet"], check=False, quiet=True).returncode != 0:
        git(["commit", "-m", message])
        print(f"[i] 已提交：{message}")
    else:
        print("[i] 没有需要提交的改动")

    first_push = not remote_has_branch()
    if first_push:
        print("[i] 远程尚无 main 分支，跳过变基（首次推送）")
    else:
        git(["pull", "--rebase", "origin", BRANCH], auth=True)
    git(["push", "-u", "origin", BRANCH], auth=True)
    print(f"[ok] 已推送到 origin/{BRANCH}" + ("（首次推送）" if first_push else ""))


def countdown(seconds: int = 5):
    if os.environ.get("SOUNDROUTE_NO_WAIT") == "1":
        return
    try:
        for i in range(seconds, 0, -1):
            print(f"\r{i} 秒后退出...", end="", flush=True)
            time.sleep(1)
        print("\r" + " " * 20, end="\r", flush=True)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    rc = 0
    try:
        main()
    except KeyboardInterrupt:
        pass
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else 1
    except Exception:
        traceback.print_exc()
        rc = 1
    countdown()
    sys.exit(rc)
