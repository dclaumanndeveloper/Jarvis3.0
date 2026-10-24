"""Backups locais versionados, sem rede e sem restauração implícita."""
from __future__ import annotations
from datetime import datetime, timezone
import json
from pathlib import Path
import zipfile

class BackupError(ValueError): pass

class LocalBackupService:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute(): raise BackupError("Diretório de dados deve ser absoluto.")

    def create(self, destination: Path) -> Path:
        destination = Path(destination)
        if not destination.is_absolute() or destination.suffix != ".zip": raise BackupError("Backup deve ser um arquivo .zip absoluto.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        manifest = {"format": "jarvis3-backup", "version": 1, "created_at": datetime.now(timezone.utc).isoformat()}
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, separators=(",", ":")))
            for relative in ("runtime.sqlite3", "notes", "tasks"):
                source = self.data_dir / relative
                if source.is_file(): archive.write(source, relative)
                elif source.is_dir():
                    for item in source.rglob("*"):
                        if item.is_file() and not item.is_symlink(): archive.write(item, item.relative_to(self.data_dir).as_posix())
        return destination

    def preview(self, source: Path) -> dict[str, object]:
        with zipfile.ZipFile(source) as archive:
            try: manifest = json.loads(archive.read("manifest.json"))
            except (KeyError, json.JSONDecodeError) as exc: raise BackupError("Backup inválido.") from exc
            if manifest.get("format") != "jarvis3-backup" or manifest.get("version") != 1: raise BackupError("Formato de backup incompatível.")
            files = [name for name in archive.namelist() if not name.endswith("/")]
        return {"created_at": manifest.get("created_at"), "files": files}
