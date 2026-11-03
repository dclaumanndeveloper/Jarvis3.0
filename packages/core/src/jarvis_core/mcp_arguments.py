"""Validação com processo próprio e deadline; não executa servidor MCP."""
import importlib.util
from importlib.metadata import version, PackageNotFoundError
import json
from pathlib import Path
import subprocess
import sys


def validator_available():
    try:
        return importlib.util.find_spec("jsonschema") is not None and importlib.util.find_spec("referencing") is not None and version("jsonschema") == "4.25.1"
    except (PackageNotFoundError, ValueError):
        return False


def validate_arguments(schema, arguments):
    if not validator_available():
        raise ValueError("Instale o validador JSON Schema pelo painel MCP antes de preparar chamadas.")
    if not isinstance(arguments, dict) or len(json.dumps(arguments, allow_nan=False).encode()) > 32000:
        raise ValueError("Argumentos devem ser objeto JSON de até 32 KB.")
    packet = json.dumps({"schema": schema, "arguments": arguments}, allow_nan=False).encode()
    if len(packet) > 300000:
        raise ValueError("Schema e argumentos excedem o limite de validação.")
    try:
        result = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("mcp_schema.py"))], input=packet, capture_output=True, timeout=5, check=False)
        if result.returncode or len(result.stdout) > 1000 or json.loads(result.stdout).get("valid") is not True:
            raise ValueError("Argumentos não correspondem ao schema, ou o schema não pode ser validado com segurança. Confira o objeto JSON e faça nova revisão.")
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as exc:
        raise ValueError("Validação indisponível ou excedeu cinco segundos. Nenhuma ferramenta foi chamada.") from exc
