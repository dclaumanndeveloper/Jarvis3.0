"""Reviewed openings, screen capture and screen lock through one Windows worker."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from .capabilities import CapabilityState
from .desktop_more import BROWSERS, CLOSABLE_PACKAGED, url_argument, valid_app_id
from .receipts import EffectState, ExecutionReceipt

# Fits the worker's 4 KiB request even when every character is escaped as \\uXXXX.
CLIPBOARD_MAX = 500

UNSUPPORTED = "Abrir pastas, sites e aplicativos disponível somente no Windows nesta entrega."

# Spoken name -> (folder under the profile, "User Shell Folders" registry value).
FOLDERS = {
    "documentos": ("Documents", "Personal"),
    "downloads": ("Downloads", "{374DE290-123F-4565-9164-39C4925E467B}"),
    "imagens": ("Pictures", "My Pictures"),
    "músicas": ("Music", "My Music"),
    "musicas": ("Music", "My Music"),
    "vídeos": ("Videos", "My Video"),
    "videos": ("Videos", "My Video"),
    "área de trabalho": ("Desktop", "Desktop"),
    "area de trabalho": ("Desktop", "Desktop"),
    "desktop": ("Desktop", "Desktop"),
}

# Documents and media only: executables, scripts, shortcuts and installers never open.
SAFE_EXTENSIONS = frozenset(
    ".pdf .txt .md .csv .json .xml .png .jpg .jpeg .gif .bmp .svg .webp .mp3 .wav .ogg .flac "
    ".aac .mp4 .avi .mkv .mov .webm .zip .tar .gz .bz2 .7z .rar .doc .docx .xls .xlsx .ppt "
    ".pptx .odt .ods .epub .mobi".split()
)

# Spoken name -> fixed target. "system" is a file under %SystemRoot%\System32, "uri" a
# registered protocol and "registered" an executable name Windows resolves via App Paths.
APPS = {
    "calculadora": ("system", "calc.exe"),
    "bloco de notas": ("system", "notepad.exe"),
    "explorador de arquivos": ("system", "explorer.exe"),
    "arquivos": ("system", "explorer.exe"),
    "câmera": ("uri", "microsoft.windows.camera:"),
    "camera": ("uri", "microsoft.windows.camera:"),
    "configurações": ("uri", "ms-settings:"),
    "configuracoes": ("uri", "ms-settings:"),
    "chrome": ("registered", "chrome.exe"),
    "edge": ("registered", "msedge.exe"),
}

# Graceful close only (WM_CLOSE to the visible top-level windows of one executable).
# Packaged apps (Calculator, Camera, Settings) live inside ApplicationFrameHost and the
# shell (explorer.exe) hosts the desktop and taskbar, so none of them can be closed here.
CLOSABLE = {
    "bloco de notas": "notepad.exe",
    "chrome": "chrome.exe",
    "edge": "msedge.exe",
}

# Windows shows its own warning during the delay and ``shutdown /a`` can still abort it.
POWER_DELAYS = {"shutdown": 60, "restart": 60, "cancel_shutdown": 0}

# Sleep and hibernate cannot be aborted. A detached helper waits a few seconds so the receipt and the
# audit are written before the computer goes down.
SLEEP_ACTIONS = ("hibernate", "suspend")
SLEEP_DELAY = 3

SITES = {
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "facebook": "https://www.facebook.com",
    "whatsapp": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com",
    "twitter": "https://www.twitter.com",
    "x": "https://www.x.com",
    "linkedin": "https://www.linkedin.com",
    "reddit": "https://www.reddit.com",
    "pinterest": "https://www.pinterest.com",
    "tiktok": "https://www.tiktok.com",
    "discord": "https://www.discord.com/app",
    "telegram": "https://web.telegram.org",
    "spotify": "https://www.spotify.com",
    "netflix": "https://www.netflix.com",
    "twitch": "https://www.twitch.tv",
    "prime video": "https://www.primevideo.com",
    "disney plus": "https://www.disneyplus.com",
    "amazon": "https://www.amazon.com",
    "mercado livre": "https://www.mercadolivre.com.br",
    "ebay": "https://www.ebay.com",
    "aliexpress": "https://www.aliexpress.com",
    "github": "https://www.github.com",
    "chatgpt": "https://chat.openai.com",
    "notion": "https://www.notion.so",
    "gmail": "https://mail.google.com",
    "outlook": "https://outlook.live.com",
    "google drive": "https://drive.google.com",
    "canva": "https://www.canva.com",
    "g1": "https://g1.globo.com/",
    "uol": "https://www.uol.com.br/",
    "cnn": "https://www.cnnbrasil.com.br/",
    "folha": "https://www.folha.uol.com.br/",
    "estadão": "https://www.estadao.com.br/",
    "estadao": "https://www.estadao.com.br/",
    "wikipedia": "https://www.wikipedia.org",
    "stack overflow": "https://stackoverflow.com",
}

CAPTURE_NAME = re.compile(r"captura_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:_\d{1,2})?\.png")
_HOST = re.compile(r"(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}")


class DesktopError(ValueError):
    """Worker failed; ``applied`` tells whether something may have opened."""

    def __init__(self, applied):
        super().__init__("Abertura indisponível.")
        self.applied = applied


def _trash_counts(items, size):
    return (
        type(items) is int
        and type(size) is int
        and 0 <= items <= 10**8
        and 0 <= size <= 2**50
    )


def site_url(target):
    """Return the exact HTTPS address for a known name, domain or URL."""
    if not isinstance(target, str) or not 1 <= len(target) <= 500:
        raise ValueError("Informe um site conhecido ou um endereço HTTPS de até 500 caracteres.")
    known = SITES.get(target.casefold().strip())
    if known:
        return known
    if any(ord(character) <= 32 or ord(character) == 127 for character in target):
        raise ValueError("Endereço inválido: sem espaços ou caracteres de controle.")
    url = target if "://" in target else "https://" + target
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ValueError("Endereço inválido.") from None
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
        or not _HOST.fullmatch((parts.hostname or "").casefold())
        or "\\" in url
    ):
        raise ValueError(
            "Somente endereços https:// de domínios públicos, sem usuário, senha ou porta."
        )
    return url


def user_folder(key, *, home=None, registry=None):
    """Resolve one known profile folder; redirected folders come from the registry."""
    name, value = FOLDERS[key]
    home = Path.home() if home is None else Path(home)
    path = None
    if registry is None and sys.platform == "win32":
        registry = _shell_folder
    if registry is not None:
        try:
            path = registry(value)
        except OSError:
            path = None
    path = Path(path) if path else home / name
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Pasta não encontrada neste computador.")
    return path


def _shell_folder(value):
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
        return os.path.expandvars(winreg.QueryValueEx(key, value)[0])


def safe_download(directory, name):
    """One regular file directly inside the folder, with an allowed extension."""
    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= 255
        or name in {".", ".."}
        or any(character in name for character in '/\\:\0')
        or any(ord(character) < 32 for character in name)
    ):
        raise ValueError("Nome de arquivo inválido.")
    path = Path(directory) / name
    if path.suffix.lower() not in SAFE_EXTENSIONS or path.is_symlink() or not path.is_file():
        raise ValueError("Arquivo ausente ou de tipo não permitido.")
    return path


def latest_download(directory):
    """Newest allowed file; the folder is listed, file contents are never read."""
    latest, moment, seen = None, -1.0, 0
    with os.scandir(directory) as entries:
        for entry in entries:
            seen += 1
            if seen > 20000:
                raise ValueError("Pasta de downloads grande demais para escolher com segurança.")
            if (
                entry.is_symlink()
                or not entry.is_file()
                or Path(entry.name).suffix.lower() not in SAFE_EXTENSIONS
            ):
                continue
            modified = entry.stat().st_mtime
            if modified > moment:
                latest, moment = entry.name, modified
    if latest is None:
        raise ValueError("Nenhum arquivo de tipo permitido na pasta de downloads.")
    return latest


def run_desktop_worker(value):
    """Run one operation with a short deadline; never retried here.

    A capture reads every monitor and compresses a PNG, so it gets thirty
    seconds instead of ten.
    """
    deadline = 30 if value.get("action") == "screenshot" else 10
    child = subprocess.Popen(
        [sys.executable, "-m", "jarvis_core.desktop_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    try:
        output, _ = child.communicate(input=json.dumps(value).encode(), timeout=deadline)
        result = json.loads(output) if len(output) <= 4096 else None
    except (subprocess.TimeoutExpired, ValueError, OSError):
        # Silence, garbage or deadline may hide a window that did open.
        raise DesktopError(True) from None
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=2)
    if not isinstance(result, dict) or result.get("ok") is not True or child.returncode:
        applied = result.get("applied") if isinstance(result, dict) else None
        raise DesktopError(applied if isinstance(applied, bool) else True)
    return result


class DesktopControl:
    """Executor for capability ``desktop``; each opening is one confirmed proposal.

    The request names a folder key, a file name, an app key or an HTTPS
    address; the worker resolves the fixed target again. Windows only reports
    that it accepted an opening or a lock, so those receipts are ``dispatched``.
    A capture is ``confirmed`` only after the new PNG is found in Pictures.
    """

    def __init__(
        self,
        capabilities,
        *,
        worker=run_desktop_worker,
        platform=sys.platform,
        home=None,
        registry=None,
    ):
        self.capabilities, self._worker = capabilities, worker
        self.supported = platform == "win32"
        self._home, self._registry = home, registry

    def _ready(self):
        return (
            self.supported and self.capabilities.status("desktop").state is CapabilityState.READY
        )

    def require(self):
        if not self._ready():
            raise ValueError(UNSUPPORTED if not self.supported else "Abertura indisponível.")

    def folder(self, key):
        """Read-only: where a known folder is on this computer."""
        self.require()
        return user_folder(key, home=self._home, registry=self._registry)

    def find_start_app(self, name):
        """Read-only (phase 15.6): Start menu entries named ``name``; shells and consoles left out."""
        self.require()
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
            raise ValueError("Informe o nome do aplicativo do menu Iniciar (até 120 caracteres).")
        try:
            result = self._worker({"action": "find_start_app", "name": name.strip()})
        except DesktopError:
            raise ValueError("Não foi possível ler o menu Iniciar; nada foi aberto.") from None
        matches = result.get("matches")
        if not isinstance(matches, list) or len(matches) > 5 or not all(
            isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and valid_app_id(item.get("app_id"))
            for item in matches
        ):
            raise ValueError("Leitura do menu Iniciar inválida; nada foi aberto.")
        return matches, result.get("exact") is True

    def latest(self):
        """Read-only: Downloads folder and its newest allowed file name."""
        directory = self.folder("downloads")
        return directory, latest_download(directory)

    @staticmethod
    def _request(action, parameters):
        parameters = dict(parameters)
        if action in {"screenshot", "lock_screen", *POWER_DELAYS, *SLEEP_ACTIONS} and not parameters:
            return {"action": action}
        if action == "clipboard_clear" and not parameters:
            return {"action": action}
        if action == "set_brightness" and set(parameters) == {"level"}:
            level = parameters["level"]
            if type(level) is int and 0 <= level <= 100:
                return {"action": action, "level": level}
        if action == "clipboard_set" and set(parameters) == {"text"}:
            text = parameters["text"]
            if isinstance(text, str) and 1 <= len(text) <= CLIPBOARD_MAX and "\x00" not in text:
                return {"action": action, "text": text}
        if action == "open_folder" and set(parameters) == {"folder"}:
            if parameters["folder"] in FOLDERS:
                return {"action": action, "folder": parameters["folder"]}
        if action == "open_app" and set(parameters) == {"app"} and parameters["app"] in APPS:
            return {"action": action, "app": parameters["app"]}
        if action == "close_app" and set(parameters) == {"app"} and parameters["app"] in CLOSABLE:
            return {"action": action, "app": parameters["app"]}
        if (
            action == "close_packaged"
            and set(parameters) == {"app"}
            and parameters["app"] in CLOSABLE_PACKAGED
        ):
            return {"action": action, "app": parameters["app"]}
        if action == "open_start_app" and set(parameters) == {"app_id", "name"}:
            name = parameters["name"]
            if valid_app_id(parameters["app_id"]) and isinstance(name, str) and 1 <= len(name) <= 200:
                return {"action": action, "app_id": parameters["app_id"], "name": name}
        if action == "open_site_in" and set(parameters) == {"url", "browser"}:
            url = parameters["url"]
            if (
                parameters["browser"] in BROWSERS
                and isinstance(url, str)
                and "://" in url
                and site_url(url) == url
                and url_argument(url) == url
            ):
                return {"action": action, "url": url, "browser": parameters["browser"]}
        if action == "empty_trash" and set(parameters) == {"items", "bytes"}:
            if _trash_counts(parameters["items"], parameters["bytes"]) and parameters["items"] > 0:
                return {"action": action, "items": parameters["items"], "bytes": parameters["bytes"]}
        if action == "open_download" and set(parameters) == {"name"}:
            name = parameters["name"]
            if (
                isinstance(name, str)
                and 1 <= len(name) <= 255
                and Path(name).suffix.lower() in SAFE_EXTENSIONS
                and not any(character in name for character in '/\\:\0')
            ):
                return {"action": action, "name": name}
        if action == "open_site" and set(parameters) == {"url"}:
            url = parameters["url"]
            if isinstance(url, str) and "://" in url and site_url(url) == url:
                return {"action": action, "url": url}
        raise ValueError("Pedido de abertura inválido.")

    def _capture_receipt(self, result):
        name, size = result.get("file"), result.get("bytes")
        try:
            if not isinstance(name, str) or not CAPTURE_NAME.fullmatch(name):
                raise ValueError("nome")
            path = self.folder("imagens") / name
            verified = (
                type(size) is int
                and size > 0
                and not path.is_symlink()
                and path.is_file()
                and path.stat().st_size == size
            )
        except (ValueError, OSError):
            verified = False
        if not verified:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Captura executada, mas o arquivo não foi encontrado como esperado. "
                "Confira a pasta Imagens antes de repetir.",
                {"state_verified": False, "kind": "screenshot"},
            )
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            f"Captura de tela salva na pasta Imagens como {name}.",
            {"state_verified": True, "kind": "screenshot", "bytes": size},
        )

    @staticmethod
    def _power_receipt(action):
        if action == "cancel_shutdown":
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                "O Windows confirmou o cancelamento: nenhum desligamento ou reinício pendente.",
                {"state_verified": True, "kind": action},
            )
        delay = POWER_DELAYS[action]
        what = "desligar" if action == "shutdown" else "reiniciar"
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            f"Pedido aceito pelo Windows: o computador vai {what} em {delay} segundos. "
            "Diga 'cancelar desligamento' e confirme antes do prazo para interromper. "
            "O Jarvis não verifica o resultado.",
            {"state_verified": False, "kind": action, "delay_seconds": delay},
        )

    @staticmethod
    def _sleep_receipt(action):
        what = "hibernar" if action == "hibernate" else "suspender"
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            f"Pedido entregue ao Windows: o computador vai {what} em cerca de {SLEEP_DELAY} segundos, sem aviso e "
            "sem como cancelar. O Jarvis não verifica o resultado; se a hibernação estiver desativada no Windows, "
            "nada acontece.",
            {"state_verified": False, "kind": action, "delay_seconds": SLEEP_DELAY},
        )

    def trash(self):
        """Read-only: how many items and bytes the Recycle Bin holds right now."""
        self.require()
        try:
            result = self._worker({"action": "trash_status"})
        except DesktopError as exc:
            raise ValueError("Não foi possível ler a lixeira; nada foi feito.") from exc
        items, size = result.get("items"), result.get("bytes")
        if not _trash_counts(items, size):
            raise ValueError("Não foi possível ler a lixeira; nada foi feito.")
        return items, size

    @staticmethod
    def _trash_receipt(request, result):
        before, after = result.get("before"), result.get("after")
        ok = (
            isinstance(before, dict)
            and isinstance(after, dict)
            and _trash_counts(before.get("items"), before.get("bytes"))
            and _trash_counts(after.get("items"), after.get("bytes"))
        )
        if not ok:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Esvaziamento executado, mas a lixeira não foi lida como esperado. "
                "Confira antes de repetir.",
                {"state_verified": False, "kind": "empty_trash"},
            )
        if after["items"] == 0:
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                f"Lixeira esvaziada: {before['items']} item(ns) apagado(s) em definitivo.",
                {
                    "state_verified": True,
                    "kind": "empty_trash",
                    "items": before["items"],
                    "bytes": before["bytes"],
                },
            )
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            f"Pedido aceito pelo Windows, mas ainda há {after['items']} item(ns) na lixeira "
            "(novos itens ou arquivos em uso). Nada foi repetido.",
            {"state_verified": False, "kind": "empty_trash", "remaining": after["items"]},
        )

    @staticmethod
    def _close_receipt(app, result):
        sent, left = result.get("windows"), result.get("remaining")
        if type(sent) is not int or type(left) is not int or not 0 <= left <= sent <= 512:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Fechamento executado, mas o resultado não foi lido como esperado. "
                "Confira o aplicativo antes de repetir.",
                {"state_verified": False, "kind": "close_app"},
            )
        if sent == 0:
            return ExecutionReceipt(
                EffectState.FAILED,
                f"Não há janela aberta de {app}; nada foi fechado.",
                {"execution_skipped": True},
            )
        if left == 0:
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                f"{sent} janela(s) de {app} fechada(s); nenhuma restou.",
                {"state_verified": True, "kind": "close_app", "windows": sent},
            )
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            f"Pedido de fechamento enviado a {sent} janela(s) de {app}; {left} ainda aberta(s), "
            "talvez aguardando você salvar ou decidir. Nada foi forçado.",
            {"state_verified": False, "kind": "close_app", "windows": sent, "remaining": left},
        )

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "desktop":
                raise ValueError("Pedido de abertura inválido.")
            request = self._request(proposal.action, proposal.parameters)
        except ValueError:
            return ExecutionReceipt(EffectState.FAILED, "Pedido de abertura inválido.", skipped)
        if not self._ready():
            return ExecutionReceipt(
                EffectState.FAILED,
                UNSUPPORTED if not self.supported else "Abertura indisponível.",
                skipped,
            )
        try:
            result = self._worker(request)
            if request["action"] == "screenshot":
                return self._capture_receipt(result)
        except DesktopError as exc:
            if not exc.applied:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "Alvo ausente, alterado, não permitido ou recusado pelo Windows; nada foi feito.",
                    skipped,
                )
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Operação interrompida; o efeito pode ter ocorrido. Confira antes de "
                "repetir. Sem nova tentativa automática.",
            )
        if request["action"] in POWER_DELAYS:
            return self._power_receipt(request["action"])
        if request["action"] in SLEEP_ACTIONS:
            return self._sleep_receipt(request["action"])
        if request["action"] == "close_app":
            return self._close_receipt(request["app"], result)
        if request["action"] == "close_packaged":
            return self._close_receipt(request["app"], result)
        if request["action"] == "empty_trash":
            return self._trash_receipt(request, result)
        if request["action"] in {"set_brightness", "clipboard_set", "clipboard_clear"}:
            return ExecutionReceipt(
                EffectState.DISPATCHED,
                {
                    "set_brightness": "Pedido de brilho aceito pelo Windows. O nível final não é verificado.",
                    "clipboard_set": "Texto enviado à área de transferência. O conteúdo não é verificado e o recibo não o repete.",
                    "clipboard_clear": "Pedido para limpar a área de transferência aceito. Não é verificado.",
                }[request["action"]],
                {"state_verified": False, "kind": request["action"]},
            )
        if request["action"] == "lock_screen":
            return ExecutionReceipt(
                EffectState.DISPATCHED,
                "Pedido de bloqueio aceito pelo Windows. O bloqueio não é verificado.",
                {"state_verified": False, "kind": "lock_screen"},
            )
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            "Pedido de abertura entregue ao Windows. A janela e o conteúdo não são verificados.",
            {"state_verified": False, "kind": request["action"]},
        )
