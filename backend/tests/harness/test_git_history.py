"""通过真实 GitManager 入口回放 stdout，不访问实际 Git 或记录库。"""

import subprocess
from unittest.mock import AsyncMock

import pytest

from git_manager import GitManager, _is_noise_git


def replay(tmp_path, monkeypatch, outputs):
    calls = []
    replies = iter(outputs)
    manager = GitManager()
    manager._custom_paths["sample"] = str(tmp_path)
    monkeypatch.setattr(manager, "_record_git_command", AsyncMock())

    def run(cmd, **opts):
        assert opts["cwd"] == str(tmp_path)
        assert _is_noise_git(cmd)
        calls.append(cmd)
        rc, data = next(replies)
        return subprocess.CompletedProcess(
            cmd, rc, data if opts.get("encoding") else data.encode(), ""
        )

    monkeypatch.setattr(subprocess, "run", run)
    return manager, calls


@pytest.mark.asyncio
@pytest.mark.parametrize("quoted", [True, False])
async def test_details_keeps_paths_counts_and_patch_on_one_commit(
    tmp_path, monkeypatch, quoted
):
    sha = "f" * 40
    old = "旧\tname"
    new = "new b/final\nname "
    binary = "原图"
    status = "\0".join(["R098", old, new, "M", binary, ""])
    stats = "\0".join(["4\t2\t", old, new, "-\t-\t" + binary, ""])
    src = r'"a/\346\227\247\tname"' if quoted else r'"a/旧\tname"'
    image_hdr = (
        r'diff --git "a/\345\216\237\345\233\276" "b/\345\216\237\345\233\276"'
        if quoted
        else "diff --git a/原图 b/原图"
    )
    renamed_patch = (
        "diff --git " + src + r' "b/new b/final\nname "' + "\n+ends in space "
    )
    image_patch = image_hdr + "\nBinary files differ\n"
    manager, calls = replay(
        tmp_path,
        monkeypatch,
        [
            (
                0,
                sha
                + "\nf123\nAlice | Bob\nalice@example.test\n2026-11-27\nA | B\nbody",
            ),
            (0, status),
            (0, stats),
            (0, renamed_patch + "\n" + image_patch),
        ],
    )
    result = await manager.get_commit_detail("sample", "HEAD")
    assert (
        result["sha"] == sha
        and result["subject"] == "A | B"
        and result["body"] == "body"
    )
    first, second = result["files"]
    assert first == dict(
        status="R",
        path=new,
        old_path=old,
        additions=4,
        deletions=2,
        binary=False,
        patch=renamed_patch,
    )
    assert second == dict(
        status="M",
        path=binary,
        additions=0,
        deletions=0,
        binary=True,
        patch=image_patch,
    )
    for i, cmd in enumerate(calls):
        assert cmd[1] == "show" and cmd[-3:] == [
            "--end-of-options",
            sha if i else "HEAD",
            "--",
        ]
    assert "--no-textconv" in calls[-1] and "--no-ext-diff" in calls[-1]


@pytest.mark.asyncio
async def test_missing_revision_does_not_query_diffs(tmp_path, monkeypatch):
    manager, calls = replay(tmp_path, monkeypatch, [(128, "")])
    assert await manager.get_commit_detail("sample", "--missing") is None
    assert len(calls) == 1 and calls[0][-3:] == ["--end-of-options", "--missing", "--"]


@pytest.mark.asyncio
async def test_history_keeps_pipe_in_author_and_subject(tmp_path, monkeypatch):
    manager, _ = replay(
        tmp_path,
        monkeypatch,
        [(0, "\0".join(["abc", "a", "A|B", "x@y", "today", "C|D"]) + "\n"), (1, "")],
    )
    assert await manager.get_log("sample") == [
        dict(
            hash="abc",
            short_hash="a",
            author="A|B",
            email="x@y",
            date="today",
            message="C|D",
        )
    ]
    assert await manager.get_log("sample") == []
