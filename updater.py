""""Check for updates" on the Settings page: pull new commits from the main branch into this folder."""
import os
import subprocess
import sys
import threading

import db

BRANCH = "main"
_lock = threading.Lock()


class UpdateError(Exception):
    """Why the update was not done, in words for the person."""


def _run(args, cwd, timeout=120):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")  # fail, never wait for a password
    try:
        return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise UpdateError("Git is not installed on this computer.")
    except subprocess.TimeoutExpired:
        raise UpdateError("It took too long and was stopped. Check the internet connection and try again.")


def _git(folder, *args):
    done = _run(["git", *args], folder)
    if done.returncode:
        raise UpdateError(done.stderr.strip() or done.stdout.strip() or f"git {args[0]} failed.")
    return done.stdout.strip()


def version(folder=db.BASE_DIR):
    """'4f28c85 message of the last commit', or '' if it cannot be told."""
    try:
        return _git(folder, "log", "-1", "--format=%h  %s")
    except UpdateError:
        return ""


def update(folder=db.BASE_DIR):
    """Bring the folder up to date with origin/main. Returns the message to show; raises UpdateError."""
    if not _lock.acquire(blocking=False):
        raise UpdateError("An update is already going. Wait for it to finish.")
    try:
        if not os.path.exists(os.path.join(folder, ".git")):
            raise UpdateError("This folder was not installed with git, so it cannot update itself.")
        branch = _git(folder, "rev-parse", "--abbrev-ref", "HEAD")
        if branch != BRANCH:
            raise UpdateError(f'This folder is on the branch "{branch}". Updates only work on {BRANCH}.')
        try:
            _git(folder, "fetch", "origin", BRANCH)
        except UpdateError as exc:
            raise UpdateError(f"Could not reach the repository. Check the internet connection and your git login. ({exc})")

        ahead, behind = map(int, _git(folder, "rev-list", "--left-right", "--count", f"HEAD...origin/{BRANCH}").split())
        if not behind:
            return "Already up to date."
        if ahead:
            raise UpdateError(f"There are {behind} new commit(s), but this computer also has {ahead} commit(s) that are "
                              "not on main. Push or merge them with git first. Nothing was changed.")

        changed = _git(folder, "diff", "--name-only", f"HEAD...origin/{BRANCH}").splitlines()
        edited = set(_git(folder, "diff", "--name-only", "HEAD").splitlines())
        clash = sorted(edited & set(changed))
        if clash:
            raise UpdateError("You have changes on this computer in files that the update also changes: "
                              + ", ".join(clash) + ". Commit or undo them first. Nothing was changed.")

        _git(folder, "merge", "--ff-only", f"origin/{BRANCH}")
        message = f"Updated ({behind} new commit{'s' if behind > 1 else ''}). Close the app and start it again to use the new version."
        if "requirements.txt" in changed:
            pip = _run([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"], folder, timeout=600)
            if pip.returncode:
                message += (" The list of Python packages changed and installing them failed: run "
                            "pip install -r requirements.txt before you start the app.")
        return message
    finally:
        _lock.release()
