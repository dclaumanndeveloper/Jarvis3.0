"""Validador isolado: stdin limitado, nenhuma busca remota, saída sem valores."""
import json
import sys


def main():
    try:
        from importlib.metadata import version
        if version("jsonschema") != "4.25.1": raise ValueError()
        from jsonschema import validators, Draft202012Validator
        from referencing import Registry
        packet = sys.stdin.buffer.read(300000 + 1)
        if len(packet) > 300000: raise ValueError()
        payload = json.loads(packet)
        schema, arguments = payload["schema"], payload["arguments"]
        if not isinstance(schema, dict) or not isinstance(arguments, dict): raise ValueError()
        stack = [(schema, 0)]
        while stack:
            value, depth = stack.pop()
            if depth > 32: raise ValueError()
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in {"$ref", "$dynamicRef"} and (not isinstance(child, str) or not child.startswith("#")):
                        raise ValueError()
                    stack.append((child, depth + 1))
            elif isinstance(value, list): stack.extend((child, depth + 1) for child in value)
        cls = validators.validator_for(schema, default=None) if "$schema" in schema else Draft202012Validator
        if cls is None: raise ValueError()
        cls.check_schema(schema)
        # An explicit retrieve-less registry forbids network/filesystem resolution.
        validator = cls(schema, registry=Registry())
        validator.validate(arguments)
        result = {"valid": True}
    except Exception:
        result = {"valid": False}
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
