"""Run from a checkout. Git 2.38+ and Python 3.11."""
from pathlib import Path
import argparse
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def git(*args, read=False):
    result = subprocess.run(["git", *args], cwd=ROOT, check=True,
                            stdout=subprocess.PIPE if read else None)
    if read:
        return result.stdout.decode("utf-8", errors="replace").strip()


def clean():
    if git("status", "--porcelain", read=True):
        sys.exit("工作区有改动。请先检查并提交自己的文件，再同步。")
    for ref in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        if (ROOT / git("rev-parse", "--git-path", ref, read=True)).exists():
            sys.exit("请先完成正在进行的 Git 操作。")


def check():
    for name in git("ls-files", "-z", "--", "*.py", read=True).split("\0"):
        if name:
            compile((ROOT / name).read_bytes(), name, "exec")
    git("diff", "--check", "origin/main...HEAD")
    print("Python 语法和提交差异检查通过。")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "sync", "publish", "check"])
    parser.add_argument("task", nargs="?")
    args = parser.parse_args()
    if args.action == "check":
        check()
        return
    clean()
    branch = git("symbolic-ref", "--short", "HEAD", read=True)
    git("fetch", "origin", "--prune")
    if args.action == "start":
        if not args.task or not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", args.task):
            sys.exit("分支格式为 脚本/成员/任务，例如 anhun/alice/vision")
        if git("branch", "-r", "--list", "origin/" + args.task, read=True):
            sys.exit("远端已有同名分支，请换个任务名。")
        git("switch", "--no-track", "-c", args.task, "origin/main")
        return
    if branch == "main":
        if args.action == "publish":
            sys.exit("不能通过此工具直接发布 main，请在任务分支提交。")
        git("merge", "--ff-only", "origin/main")
        return
    base = git("rev-parse", "origin/main", read=True)
    preview = subprocess.run(["git", "-c", "core.quotepath=false", "merge-tree",
                              "--write-tree", "HEAD", base], cwd=ROOT, stdout=subprocess.PIPE)
    if preview.returncode:
        print(preview.stdout.decode("utf-8", errors="replace"))
        sys.exit("无法安全合并，已停止。请与维护者核对冲突，在任务分支手动合并。")
    git("merge", "--no-edit", base)
    check()
    if args.action == "publish":
        git("push", "-u", "origin", "HEAD")
        print("请在 GitHub 上向 main 发起 Pull Request。")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
