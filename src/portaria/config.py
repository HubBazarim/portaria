"""Configuração por variáveis de ambiente, com `.env` opcional na pasta atual."""

import os
from pathlib import Path


def carregar_env(arquivo: Path = Path(".env")) -> None:
    """Lê linhas CHAVE=valor. O que já está no ambiente tem prioridade."""
    if not arquivo.is_file():
        return
    for linha in arquivo.read_text(encoding="utf-8").splitlines():
        chave, igual, valor = linha.strip().partition("=")
        if igual and not chave.startswith("#"):
            os.environ.setdefault(chave.strip(), valor.strip().strip("\"'"))


def pasta_contratos() -> Path:
    return Path(os.environ.get("PORTARIA_CONTRATOS") or "contracts")


def banco() -> str:
    return os.environ.get("PORTARIA_DB") or "data/portaria.db"


def pasta_devolutivas() -> Path:
    return Path(os.environ.get("PORTARIA_DEVOLUTIVAS") or "data/devolutivas")
