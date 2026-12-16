"""Escreve openapi.json na raiz em JSON ordenado, sem a versão do build, para não depender do ambiente."""

import json
from pathlib import Path

from app.main import app

SPEC_PATH = Path(__file__).resolve().parent.parent / "openapi.json"
UNVERSIONED = "0.0.0"


def render_spec() -> str:
    spec = app.openapi()
    spec = {**spec, "info": {**spec["info"], "version": UNVERSIONED}}
    return json.dumps(spec, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    SPEC_PATH.write_text(render_spec(), encoding="utf-8")


if __name__ == "__main__":
    main()
