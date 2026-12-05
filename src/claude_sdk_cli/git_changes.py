"""Local Git commit and revert commands."""

import asyncio
from pathlib import Path


async def git(cwd, *args, optional=False):
    proc = await asyncio.create_subprocess_exec(
        "git",
        "--no-pager",
        "-C",
        str(cwd),
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=-1,
        stderr=-1,
    )
    try:
        out, err = await proc.communicate()
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.terminate()
            await proc.wait()
        raise
    if proc.returncode:
        if optional and proc.returncode == 1:
            return ""
        raise ValueError(
            err.decode(errors="replace").strip()
            or out.decode(errors="replace").strip()
            or f"Git exited with status {proc.returncode}."
        )
    return out.decode(errors="replace").rstrip("\n")


async def resolve_ref(root, name):
    return await git(root, "rev-parse", "--verify", "-q", name, optional=True)


async def ensure_idle(root):
    for name in (
        "MERGE_HEAD",
        "REVERT_HEAD",
        "CHERRY_PICK_HEAD",
        "rebase-apply",
        "rebase-merge",
        "sequencer",
    ):
        path = Path(
            await git(root, "rev-parse", "--path-format=absolute", "--git-path", name)
        )
        if path.exists():
            raise ValueError("Finish the existing Git operation first.")


async def change(agent, terminal, action, target):
    if agent.config.permissions == "read":
        raise ValueError("Git changes require a writable permission mode.")
    root = Path(await git(agent.root, "rev-parse", "--show-toplevel"))
    await ensure_idle(root)

    head = await resolve_ref(root, "HEAD")
    agent.render.line(f"Repository: {root}")
    if action == "/commit":
        # The tree ID covers the complete index, including binary files.
        before = await git(root, "write-tree")
        diff = await git(
            root,
            "diff",
            "--cached",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--",
        )
        if not diff:
            raise ValueError(
                "Nothing staged. Stage the intended changes with git add first."
            )
        agent.render.line(diff)
        verb = f"Commit the staged changes with message {target!r}?"
    else:
        commit = await git(
            root, "rev-parse", "--verify", "--end-of-options", target + "^{commit}"
        )
        parents = await git(root, "rev-list", "--parents", "-n", "1", commit)
        if len(parents.split()) > 2:
            raise ValueError(
                "A merge commit requires an explicit mainline. Use native git revert -m."
            )
        if await git(root, "status", "--porcelain", "--untracked-files=no"):
            raise ValueError(
                "Rollback requires a clean index and tracked working tree."
            )
        agent.render.line(
            await git(
                root,
                "show",
                "--no-ext-diff",
                "--no-textconv",
                "--stat",
                "--format=oneline",
                commit,
            )
        )
        verb = "Create a new reverse commit?"
    if await terminal.approve("Local Git", {}, verb, False) != "y":
        agent.render.line("Canceled.")
        return
    await ensure_idle(root)
    if await resolve_ref(root, "HEAD") != head:
        raise ValueError("HEAD changed during review. Run the command again.")
    if action == "/commit":
        if await git(root, "write-tree") != before:
            raise ValueError(
                "Staged changes changed during review. Run the command again."
            )
        result = await git(root, "commit", "-m", target)
    else:
        if await git(root, "status", "--porcelain", "--untracked-files=no"):
            raise ValueError("The working tree changed during review.")
        try:
            result = await git(root, "revert", "--no-edit", commit)
        except ValueError as error:
            if await resolve_ref(root, "REVERT_HEAD") == commit:
                raise ValueError(
                    f"{error}\nResolve the conflicts with git revert --continue, or use git revert --abort."
                ) from None
            raise
    agent.render.line(result)
