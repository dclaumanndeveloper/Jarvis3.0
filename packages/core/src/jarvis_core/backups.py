"""Backups locais versionados, sem rede e sem restauração implícita."""
from __future__ import annotations
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import zipfile

class BackupError(ValueError): pass

class LocalBackupService:
    _ROOTS = ("runtime.sqlite3", "memory.sqlite3", "notes", "tasks", "routines", "project-notebook.json", "knowledge-graph.json", "meetings", "productivity.json", "memory-snapshots", "workouts.json", "health.sqlite3", "mcp.json", "plans.json", "reviewed-agents.json", "semantic.sqlite3", "agenda.json", "vision.json", "web-research.json", "page-monitors.json", "page-monitor-schedules.json", "external-calendars.json", "ai-providers.json", "command-routines.json", "legacy-import.json", "response-feedback.json", "documents.sqlite3", "fact-extraction.json", "user-profile.json", "connectors.sqlite3", "scheduler.json", "morning-briefings.json", "channel-sessions.json", "tool-orchestrator.json", "dag-workflows.json", "skills-catalog.json")

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute(): raise BackupError("Diretório de dados deve ser absoluto.")

    def create(self, destination: Path) -> Path:
        destination = Path(destination)
        if not destination.is_absolute() or destination.suffix != ".zip": raise BackupError("Backup deve ser um arquivo .zip absoluto.")
        if self.data_dir.is_symlink() or destination.is_symlink(): raise BackupError("Links simbólicos não são permitidos no backup.")
        sources = []
        for relative in self._ROOTS:
            source = self.data_dir / relative
            if source.is_symlink(): raise BackupError("Origem do backup é um link simbólico.")
            if source.is_file(): sources.append(source)
            elif source.is_dir():
                if destination.resolve().is_relative_to(source.resolve()): raise BackupError("Destino não pode ficar dentro dos dados exportados.")
                for item in source.rglob("*"):
                    if item.is_symlink(): raise BackupError("Origem do backup contém link simbólico.")
                    if item.is_file(): sources.append(item)
        # Validate all sources before opening/truncating an existing destination.
        destination.parent.mkdir(parents=True, exist_ok=True)
        manifest = {"format": "jarvis3-backup", "version": 1, "created_at": datetime.now(timezone.utc).isoformat()}
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, separators=(",", ":")))
            for source in sources:
                archive.write(source, source.relative_to(self.data_dir).as_posix())
        return destination

    def preview(self, source: Path) -> dict[str, object]:
        source = self._source(source)
        with zipfile.ZipFile(source) as archive:
            try: manifest = json.loads(archive.read("manifest.json"))
            except (KeyError, json.JSONDecodeError) as exc: raise BackupError("Backup inválido.") from exc
            if isinstance(manifest, dict) and manifest.get("schema_version") == 1 and "files" in manifest: raise BackupError("Este é um backup do Jarvis 2.0: use Importar do Jarvis 2.0, em Sistema.")
            if not isinstance(manifest, dict) or manifest.get("format") != "jarvis3-backup" or manifest.get("version") != 1: raise BackupError("Formato de backup incompatível.")
            files = [name for name in archive.namelist() if not name.endswith("/")]
            if any(not self._allowed(name) for name in files): raise BackupError("Backup contém caminhos não permitidos.")
        return {"created_at": manifest.get("created_at"), "files": files}

    def restore(self, source: Path) -> Path:
        source = self._source(source)
        self.preview(source)
        safety = self.create(self.data_dir / "backups" / f"pre-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip")
        with TemporaryDirectory(dir=self.data_dir.parent) as temporary:
            stage = Path(temporary)
            with zipfile.ZipFile(source) as archive:
                for name in archive.namelist():
                    if name != "manifest.json" and not name.endswith("/"):
                        archive.extract(name, stage)
            for relative in self._ROOTS:
                target, staged = self.data_dir / relative, stage / relative
                if target.is_dir(): shutil.rmtree(target)
                elif target.exists(): target.unlink()
                if staged.exists(): staged.replace(target)
        return safety

    @staticmethod
    def _allowed(name: str) -> bool:
        if name == "ai-providers.json": return True
        parts = Path(name).parts
        return name in {"manifest.json", "runtime.sqlite3", "memory.sqlite3", "project-notebook.json", "knowledge-graph.json", "productivity.json", "workouts.json", "health.sqlite3", "mcp.json", "plans.json", "reviewed-agents.json", "semantic.sqlite3", "agenda.json", "vision.json", "web-research.json", "page-monitors.json", "page-monitor-schedules.json", "external-calendars.json", "command-routines.json", "legacy-import.json", "response-feedback.json", "documents.sqlite3", "fact-extraction.json", "user-profile.json", "connectors.sqlite3", "scheduler.json", "morning-briefings.json", "channel-sessions.json", "tool-orchestrator.json", "dag-workflows.json", "skills-catalog.json"} or bool(parts and parts[0] in {"notes", "tasks", "routines", "meetings", "memory-snapshots"} and ".." not in parts and not Path(name).is_absolute())

    @staticmethod
    def _source(source: Path) -> Path:
        source = Path(source)
        if not source.is_absolute() or source.suffix != ".zip" or not source.is_file(): raise BackupError("Arquivo de backup inválido.")
        return source
