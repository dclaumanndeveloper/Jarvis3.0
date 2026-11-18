"""Runs ONE approved plugin command in its own process. Never imported by the core.

The core sends the plugin *source text* (already hash-checked) on stdin, so no file is read again.
Before the plugin runs, a Python audit hook denies what the manifest did not declare (network,
writes outside the work folder, starting programs, native code). This is a best-effort boundary
against mistakes and naive misuse, **not a security boundary against malicious code**: reading
files is not restricted, and native code or interpreter tricks can get around an audit hook.
"""

import json
import os
import sys
from threading import Timer

MAX_INPUT = 400_000
MAX_RESULT = 8_000
WATCHDOG_SECONDS = 20

NETWORK_EVENTS = frozenset(
    {
        "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
        "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo",
    }
)
PROGRAM_EVENTS = frozenset(
    {
        "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
        "os.startfile", "pty.spawn",
    }
)
# event -> how many leading arguments are filesystem paths that would be modified
WRITE_EVENTS = {
    "os.remove": 1, "os.rmdir": 1, "os.mkdir": 1, "os.chmod": 1, "os.chown": 1, "os.truncate": 1,
    "os.utime": 1, "os.mkfifo": 1, "os.mknod": 1, "os.rename": 2, "os.link": 2, "os.symlink": 2,
    "os.setxattr": 1, "os.removexattr": 1, "os.chflags": 1, "os.lchmod": 1,
}


def _inside(root, value):
    if isinstance(value, int) or value is None:
        return True  # file descriptors were checked when opened
    try:
        path = os.path.realpath(os.fsdecode(value))
    except (TypeError, ValueError, OSError):
        return False
    return path == root or path.startswith(root + os.sep)


def _writes(mode, flags):
    if isinstance(mode, str) and any(c in mode for c in "wax+"):
        return True
    flag_bits = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
    return isinstance(flags, int) and bool(flags & flag_bits)


def make_hook(permissions, workdir):
    allowed = set(permissions)
    root = os.path.realpath(workdir)

    def hook(event, arguments):
        if event in NETWORK_EVENTS and "network" not in allowed:
            raise PermissionError("Rede não declarada nas permissões do plugin.")
        if event in PROGRAM_EVENTS and "run_programs" not in allowed:
            raise PermissionError("Iniciar programas não foi declarado nas permissões do plugin.")
        if event.startswith("ctypes.") and "native_code" not in allowed:
            raise PermissionError("Código nativo não foi declarado nas permissões do plugin.")
        if "write_files" in allowed:
            return
        if event == "open":
            path, mode, flags = (tuple(arguments) + (None, None, None))[:3]
            if _writes(mode, flags) and not _inside(root, path):
                raise PermissionError("Escrita fora da pasta de trabalho não foi declarada nas permissões do plugin.")
        elif event in WRITE_EVENTS:
            if not all(_inside(root, item) for item in tuple(arguments)[: WRITE_EVENTS[event]]):
                raise PermissionError("Alterar arquivos fora da pasta de trabalho não foi declarado nas permissões do plugin.")

    return hook


def _limits():
    try:
        import resource
    except ImportError:  # Windows: only the wall-clock deadline and the tree kill apply
        return
    for name, value in (
        ("RLIMIT_CORE", 0),
        ("RLIMIT_CPU", 20),
        ("RLIMIT_FSIZE", 10 * 1024 * 1024),
        ("RLIMIT_NOFILE", 256),
        ("RLIMIT_AS", 2 * 1024 * 1024 * 1024),
    ):
        limit = getattr(resource, name, None)
        if limit is None:
            continue
        try:
            soft, hard = resource.getrlimit(limit)
            cap = value if hard == resource.RLIM_INFINITY else min(value, hard)
            resource.setrlimit(limit, (cap, hard))
        except (ValueError, OSError):
            pass


def _text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (bool, int, float)):
        return str(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    raise TypeError("resultado não é texto, número, lista ou dicionário")


def run(request):
    name, command = request["name"], request["command"]
    source, arguments = request["source"], request["arguments"]
    os.chdir(request["workdir"])
    _limits()
    sys.addaudithook(make_hook(request["permissions"], request["workdir"]))
    namespace = {"__name__": "jarvis_plugin_" + name, "__builtins__": __builtins__}
    exec(compile(source, f"<plugin {name}>", "exec"), namespace)
    function = namespace.get(command)
    if not callable(function):
        raise LookupError("o comando não existe no código do plugin")
    value = function(**arguments)
    text = _text(value)
    if len(text) > MAX_RESULT:
        raise ValueError("resultado acima de 8.000 caracteres")
    return text


def main():
    watchdog = Timer(WATCHDOG_SECONDS, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    marker, outcome = "", {"ok": False, "error": "WorkerError", "message": "entrada inválida"}
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            raise ValueError("entrada excede o limite")
        request = json.loads(raw.decode("utf-8"))
        marker = request["marker"]
        devnull = open(os.devnull, "w", encoding="utf-8")
        sys.stdout = sys.stderr = devnull
        outcome = {"ok": True, "result": run(request)}
    except BaseException as error:  # the plugin may raise anything, including SystemExit
        outcome = {"ok": False, "error": type(error).__name__, "message": str(error)[:200]}
    finally:
        try:
            out.write("\n" + marker + json.dumps(outcome, ensure_ascii=False) + "\n")
            out.flush()
        finally:
            os._exit(0)


if __name__ == "__main__":
    main()
