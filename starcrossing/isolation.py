"""Fail-closed, per-process mount boundaries using installed bubblewrap.

The real filesystem is read-only. Only private in-memory CLI runtime directories
and /run are writable by default. Controlled edits add one validated workspace
bind, with existing Git metadata read-only. No auth files are opened/copied.
This is a write boundary, not a promise of complete read confidentiality.
"""
from pathlib import Path
import shutil
import os
import stat
from .adapters import DispatchError
from .compat import protected_dirs

# Ephemeral Antigravity runtime directories. Never overlay settings or auth.
RUNTIME_DIRS = ('log','crashes','brain','conversations','cache','annotations',
                'implicit','persistent_terminals','presence','daemon')


def validate_write_workspace(workspace, protected=()):
    """Accept a dedicated Git scratch directory, never a broad host directory.

    No concurrent host mutation is supported. Reject pre-existing hard links and
    nested mounts, which could otherwise expose outside inodes through a RW bind.
    Symlinks are not followed: their outside targets remain on read-only mounts.
    """
    workspace = Path(workspace).resolve()
    home = Path.home().resolve()
    cli_home = Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser().resolve()
    forbidden = [home, Path(__file__).resolve().parent, Path('/run'),
                 Path('/proc'), Path('/dev'), cli_home, (home / ".gemini").resolve(),
                 *(p.resolve() for p in protected_dirs()),
                 *(Path(p).expanduser().resolve() for p in protected)]
    if (workspace == Path('/tmp') or not workspace.is_dir() or not (workspace/'.git').exists() or
            any(workspace == p or workspace in p.parents for p in forbidden) or
            any(p == workspace or p in workspace.parents for p in forbidden[1:])):
        raise DispatchError('UNSAFE_WRITE_WORKSPACE')
    # mountinfo escapes whitespace/backslashes using octal sequences.
    import re
    mounts = {Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), line.split()[4]))
              for line in Path('/proc/self/mountinfo').read_text().splitlines()}
    def walk_error(exc):
        raise DispatchError('UNSAFE_WRITE_WORKSPACE') from exc
    for root, dirs, files in os.walk(workspace, followlinks=False, onerror=walk_error):
        for name in dirs + files:
            path = Path(root)/name
            info = path.lstat()
            if path in mounts:
                raise DispatchError('NESTED_MOUNT_BLOCKED')
            if stat.S_ISLNK(info.st_mode):
                if name == '.git':
                    raise DispatchError('UNSAFE_WRITE_WORKSPACE')
                continue
            if stat.S_ISREG(info.st_mode):
                if info.st_nlink != 1:
                    raise DispatchError('HARDLINK_WRITE_BLOCKED')
            elif not stat.S_ISDIR(info.st_mode):
                raise DispatchError('SPECIAL_FILE_WRITE_BLOCKED')
    return workspace


def writable_mounts(workspace):
    """Keep existing Git directories and worktree pointer files read-only."""
    def fail(exc):
        raise DispatchError("UNSAFE_WRITE_WORKSPACE") from exc

    mounts = ["--bind", str(workspace), str(workspace)]
    for root, dirs, files in os.walk(workspace, followlinks=False, onerror=fail):
        if ".git" in dirs or ".git" in files:
            target = str(Path(root) / ".git")
            mounts.extend(["--ro-bind", target, target])
        if ".git" in dirs:
            dirs.remove(".git")
    return mounts


def readonly_command(command, workspace):
    return sandbox_command(command, workspace)


def write_command(command, workspace, protected=()):
    validate_write_workspace(workspace, protected)
    return sandbox_command(command, workspace, write=True)


def sandbox_command(command, workspace, write=False):
    bwrap = shutil.which('bwrap')
    if not bwrap:
        raise DispatchError('SANDBOX_UNAVAILABLE')
    state = (Path.home()/'.gemini/antigravity-cli').resolve()
    workspace=Path(workspace).resolve()
    private_roots=[Path('/run'),Path('/proc'),Path('/dev'),*(state/name for name in RUNTIME_DIRS)]
    if any(workspace==p or p in workspace.parents for p in private_roots):
        raise DispatchError('UNSAFE_ISOLATION_WORKSPACE')
    result = [bwrap, '--die-with-parent', '--new-session', '--unshare-user',
              '--unshare-pid', '--cap-drop', 'ALL', '--ro-bind', '/', '/',
              '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/run',
              '--dir', '/run/starcrossing', '--setenv', 'TMPDIR', '/run/starcrossing']
    for name in RUNTIME_DIRS:
        target=state/name
        if target.is_dir():
            if target.is_symlink():
                raise DispatchError('UNSAFE_RUNTIME_PATH')
            result += ['--tmpfs',str(target)]
    if write:
        result += writable_mounts(workspace)
    return result + ['--chdir',str(workspace),'--',*command]


def codex_sandbox_command(command, workspace, profile, write=False, protected=()):
    """Wrap Codex CLI in bwrap with read-only root and private ephemeral CODEX_HOME.

    Only selected config filenames are bound into the temporary CLI home.
    Controlled writes bind only the validated Git workspace while keeping .git read-only.
    """
    bwrap = shutil.which('bwrap')
    if not bwrap:
        raise DispatchError('SANDBOX_UNAVAILABLE')
    if write:
        validate_write_workspace(workspace, protected)
    workspace = Path(workspace).resolve()
    private_roots = [Path('/run'), Path('/proc'), Path('/dev')]
    if workspace == Path('/tmp').resolve() or any(workspace == p or p in workspace.parents for p in private_roots):
        raise DispatchError('UNSAFE_ISOLATION_WORKSPACE')
    codex_home = Path(os.environ.get('CODEX_HOME') or (Path.home() / '.codex')).expanduser().resolve()
    result = [bwrap, '--die-with-parent', '--new-session', '--unshare-user',
              '--unshare-pid', '--cap-drop', 'ALL', '--ro-bind', '/', '/',
              '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run',
              '--dir', '/run/starcrossing', '--setenv', 'TMPDIR', '/run/starcrossing',
              '--dir', '/run/codex-home', '--setenv', 'CODEX_HOME', '/run/codex-home']
    for filename in ('config.toml', f'{profile}.config.toml', 'models.json'):
        src = codex_home / filename
        if src.is_file() and not src.is_symlink():
            result += ['--ro-bind', str(src), f'/run/codex-home/{filename}']
    if write:
        result += writable_mounts(workspace)
    else:
        result += ['--ro-bind', str(workspace), str(workspace)]
    return result + ['--chdir', str(workspace), '--', *command]
