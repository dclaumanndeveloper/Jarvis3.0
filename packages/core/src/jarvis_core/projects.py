"""Catálogo local de projetos e migração conservadora do espaço Pessoal."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shutil
from uuid import uuid4


class ProjectError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Project:
    id: str
    name: str


class ProjectCatalog:
    """Dados por projeto; a primeira inicialização copia, nunca apaga, legado."""

    _PERSONAL_ID = "personal"
    _LEGACY_ITEMS = ("notes", "tasks", "routines", "runtime.sqlite3", "memory.sqlite3")

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = Path(data_dir)
        if not self._data_dir.is_absolute():
            raise ProjectError("Diretório de projetos deve ser absoluto.")
        self._path = self._data_dir / "projects.json"
        self._root = self._data_dir / "projects"
        self._initialize()

    def _initialize(self) -> None:
        self._data_dir.mkdir(parents=True, exist_ok=True)
        if self._path.exists():
            self._read()
            return
        personal = Project(self._PERSONAL_ID, "Pessoal")
        workspace = self.workspace(personal.id)
        workspace.mkdir(parents=True, exist_ok=True)
        for name in self._LEGACY_ITEMS:
            source, target = self._data_dir / name, workspace / name
            if source.exists() and not target.exists():
                if source.is_dir():
                    shutil.copytree(source, target)
                elif source.is_file():
                    shutil.copy2(source, target)
        self._write((personal,), personal.id)

    def list(self) -> tuple[Project, ...]:
        return self._read()[0]

    def active(self) -> Project:
        projects, active_id = self._read()
        return next(project for project in projects if project.id == active_id)

    def workspace(self, project_id: str | None = None) -> Path:
        identifier = project_id or self._PERSONAL_ID
        if not identifier.isidentifier():
            raise ProjectError("Identificador de projeto inválido.")
        return self._root / identifier

    def create(self, name: str) -> Project:
        if not isinstance(name, str):
            raise ProjectError("Nome de projeto inválido.")
        normalized = name.strip()
        if not normalized or len(normalized) > 80:
            raise ProjectError("Nome de projeto inválido.")
        projects, active_id = self._read()
        project = Project(f"p_{uuid4().hex}", normalized)
        self.workspace(project.id).mkdir(parents=True, exist_ok=False)
        self._write((*projects, project), active_id)
        return project

    def activate(self, project_id: str) -> Project:
        """Define o próximo workspace ativo; o processo deve reiniciar para usá-lo."""
        projects, _ = self._read()
        project = next((item for item in projects if item.id == project_id), None)
        if project is None:
            raise ProjectError("Projeto não encontrado.")
        self._write(projects, project.id)
        return project

    def _read(self) -> tuple[tuple[Project, ...], str]:
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
            projects = tuple(Project(item["id"], item["name"]) for item in payload["projects"])
            active_id = payload["active_id"]
        except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ProjectError("Catálogo de projetos inválido.") from exc
        if not projects or active_id not in {project.id for project in projects}:
            raise ProjectError("Catálogo de projetos inválido.")
        return projects, active_id

    def _write(self, projects: tuple[Project, ...], active_id: str) -> None:
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"active_id": active_id, "projects": [{"id": project.id, "name": project.name} for project in projects]}, ensure_ascii=False),
            encoding="utf-8",
        )
        temporary.replace(self._path)
