#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 origin/main 拉取并变基本地改动（不自动提交）。

用法：python pull.py
凭据：从 .env 读取 GITHUB_TOKEN，未配置时沿用系统 Git 凭据。
本地有未提交改动时会先停止，请先用 push.py 提交或自行处理。
"""
import base64
import io
import os
import subprocess
import sys
import time
import traceback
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


def main():
    global AUTH
    AUTH = build_auth()
    print("[i] 凭据：使用 .env 中的 GITHUB_TOKEN" if AUTH else "[i] 凭据：使用系统 Git 凭据")

    if git(["rev-parse", "--is-inside-work-tree"], check=False, quiet=True).returncode != 0:
        sys.exit("[x] 当前目录不是 git 仓库")
    if git(["remote", "get-url", "origin"], check=False, quiet=True).returncode != 0:
        url = load_env().get("GITHUB_REPO_URL", "").rstrip("/")
        if not url:
            sys.exit("[x] 未配置 origin，且 .env 中缺少 GITHUB_REPO_URL")
        git(["remote", "add", "origin", url])

    dirty = git(["status", "--porcelain"], check=False, quiet=True).stdout.strip()
    if dirty:
        print("[x] 本地有未提交改动，pull --rebase 无法执行。请先用 push.py 提交，手动处理。")
        print(dirty)
        sys.exit(1)

    if git(["ls-remote", "--exit-code", "--heads", "origin", BRANCH],
           auth=True, check=False, quiet=True).returncode != 0:
        print(f"[i] 远程还没有 {BRANCH} 分支，无需拉取")
        return

    git(["pull", "--rebase", "origin", BRANCH], auth=True)
    git(["status", "--short", "--branch"])
    print(f"[ok] 已拉取并变基到 origin/{BRANCH} 最新")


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
