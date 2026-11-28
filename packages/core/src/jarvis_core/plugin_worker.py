"""Runs ONE approved plugin command in its own process. Never imported by the core.

The core sends the plugin *source text* (already hash-checked) on stdin, so no file is read again.
Before the plugin runs, a Python audit hook denies what the manifest did not declare (network,
writes outside the work folder, reading outside the work folder and the Python installation,
starting programs, native code), refuses the modules that would get around it (``ctypes``,
``_posixsubprocess``, ``_winapi``, ``multiprocessing``...), code loaded from the work folder, frame and
garbage-collector inspection and new audit hooks. The runner adds the operating system's limits
(resource limits and, on Linux, a separate network namespace when available; a Job Object on
Windows). It is a real, layered boundary for a plugin you approved, not a virtual machine: see
docs/PLUGINS.md for what it does not cover.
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


# module -> permission that allows importing it (None: never inside a plugin)
GUARDED_MODULES = {
    "ctypes": "native_code", "_ctypes": "native_code", "cffi": "native_code", "_cffi_backend": "native_code",
    "_posixsubprocess": "run_programs", "_winapi": "run_programs", "multiprocessing": "run_programs",
    "_multiprocessing": "run_programs", "pty": "run_programs",
}
INSPECTION_EVENTS = frozenset(
    {"sys._getframe", "sys._current_frames", "sys._current_exceptions", "gc.get_objects", "gc.get_referrers",
     "gc.get_referents", "sys.setprofile", "sys.settrace", "cpython.PyInterpreterState_New",
     "cpython.run_command", "cpython.run_file", "cpython.run_module", "cpython.run_startup"}
)
READ_EVENTS = frozenset({"os.listdir", "os.scandir", "glob.glob", "os.walk"})


def _readable_roots(workdir):
    """The work folder and the Python installation (stdlib); everything else needs read_files."""
    roots = {os.path.realpath(workdir)}
    for value in {sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix}:
        if value:
            roots.add(os.path.realpath(value))
    roots.add(os.path.realpath(os.path.dirname(os.__file__)))
    return tuple(roots)


def _inside_any(roots, value):
    if isinstance(value, int) or value is None:
        return True
    try:
        path = os.path.realpath(os.fsdecode(value))
    except (TypeError, ValueError, OSError):
        return False
    return path == os.devnull or any(path == root or path.startswith(root + os.sep) for root in roots)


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
    readable = _readable_roots(workdir)

    def hook(event, arguments):
        if event == "import":
            module = str(arguments[0]).split(".")[0] if arguments else ""
            needed = GUARDED_MODULES.get(module, "")
            if needed and needed not in allowed:
                raise PermissionError(f"O módulo {module} exige uma permissão que o plugin não declarou.")
            filename = arguments[1] if len(arguments) > 1 else None
            if filename and _inside(root, filename):
                # Native extensions written to the work folder would run outside every check.
                raise PermissionError("Carregar módulos da pasta de trabalho do plugin não é permitido.")
            return
        if event == "sys.addaudithook":
            # Only a RuntimeError stops a new hook (and is swallowed): the existing hooks always stay.
            raise RuntimeError("Novos ganchos de auditoria não são permitidos dentro de um plugin.")
        if event in INSPECTION_EVENTS:
            raise PermissionError("Inspecionar o interpretador não é permitido dentro de um plugin.")
        if "read_files" not in allowed:
            if event == "open":
                path, mode, flags = (tuple(arguments) + (None, None, None))[:3]
                # A write is decided by the write rules below; this only confines reads.
                if not _writes(mode, flags) and not _inside_any(readable, path):
                    raise PermissionError("Ler arquivos fora da pasta de trabalho não foi declarado nas permissões do plugin.")
            elif event in READ_EVENTS:
                path = arguments[0] if arguments else "."
                if not _inside_any(readable, path):
                    raise PermissionError("Listar pastas fora da pasta de trabalho não foi declarado nas permissões do plugin.")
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
    for module in [name for name in sys.modules if GUARDED_MODULES.get(name.split(".")[0], "") not in ("", *request["permissions"])]:
        del sys.modules[module]  # nothing guarded stays importable from the module cache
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
