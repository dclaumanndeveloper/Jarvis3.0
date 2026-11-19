"""A starting-point plugin file, written from a form. Plain templating: no model, no execution.

The draft is a stub for a person to finish and read. Every command raises ``NotImplementedError``
until its author writes it. Nothing here loads, imports, runs or approves the result.
"""

from __future__ import annotations

import ast
import keyword
import pprint

from .plugins import MAX_SOURCE, NAME, PluginError, parse_manifest, validate_manifest

MAX_DRAFT_COMMANDS = 5
BODY = '    raise NotImplementedError("Rascunho: escreva aqui a lógica deste comando.")\n'


def _identifiers(manifest):
    for command in manifest["commands"]:
        for name in (command["name"], *(p["name"] for p in command["parameters"])):
            if keyword.iskeyword(name) or name in {"None", "True", "False"}:
                raise PluginError(f"`{name}` é uma palavra reservada do Python; escolha outro nome.")
        names = [p["name"] for p in command["parameters"]]
        if len(set(names)) != len(names):
            raise PluginError("Parâmetros repetidos em um comando.")


def _signature(command):
    required = [p for p in command["parameters"] if p["required"]]
    optional = [p for p in command["parameters"] if not p["required"]]
    return ", ".join([p["name"] for p in required] + [f"{p['name']}=None" for p in optional])


def render(file_name, manifest):
    """Source text for a validated manifest; ``file_name`` is only the stem used in a comment."""
    if not isinstance(file_name, str) or not NAME.fullmatch(file_name):
        raise PluginError("Nome do arquivo inválido: use [a-z][a-z0-9_]{0,39}.")
    manifest = validate_manifest(manifest)
    if not manifest["commands"] or len(manifest["commands"]) > MAX_DRAFT_COMMANDS:
        raise PluginError(f"Um rascunho tem de 1 a {MAX_DRAFT_COMMANDS} comandos.")
    _identifiers(manifest)
    functions = []
    for command in manifest["commands"]:
        functions.append(f"def {command['name']}({_signature(command)}):\n{BODY}")
    source = (
        f"# Rascunho de plugin do Jarvis ({file_name}.py), gerado a partir de um formulário.\n"
        "# NÃO foi aprovado nem executado. Cada comando abaixo ainda é um esqueleto: escreva a lógica,\n"
        "# releia o arquivo inteiro e só então aprove pela tela de Plugins (a aprovação vale para o hash exato).\n"
        "# Para usar, mova este arquivo para a pasta `plugins` do perfil; ele não é carregado a partir daqui.\n\n"
        "PLUGIN = " + pprint.pformat(manifest, width=100, sort_dicts=False) + "\n\n\n" + "\n\n".join(functions)
    )
    check(source, manifest)
    return source


def check(source, manifest):
    """The generated text must be one valid module whose literal manifest is exactly the reviewed one."""
    if len(source.encode("utf-8")) > MAX_SOURCE or "\0" in source:
        raise PluginError("O rascunho passou do limite de 64 KB.")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise PluginError("O rascunho gerado não é um módulo Python válido; nada foi criado.") from None
    if parse_manifest(source) != manifest:
        raise PluginError("O manifesto do rascunho não confere com o revisado; nada foi criado.")
    defined = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
    if defined != [command["name"] for command in manifest["commands"]]:
        raise PluginError("As funções do rascunho não conferem com os comandos; nada foi criado.")
