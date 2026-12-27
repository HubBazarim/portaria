import json
import os
from pathlib import Path

import pytest

os.environ["LLM_MODE"] = "off"  # nenhum teste depende de modelo; os que usam ligam à parte

RAIZ = Path(__file__).parents[1]


@pytest.fixture
def samples() -> Path:
    return RAIZ / "samples"


@pytest.fixture
def gabarito(samples) -> dict:
    return json.loads((samples / "gabarito.json").read_text(encoding="utf-8"))


@pytest.fixture
def vendas():
    from portaria.core.contrato import carregar

    return carregar(RAIZ / "contracts" / "vendas.yaml")


@pytest.fixture
def pasta(tmp_path, monkeypatch) -> Path:
    """Pasta de trabalho isolada, com os contratos de exemplo e banco próprio."""
    contratos = tmp_path / "contracts"
    contratos.mkdir()
    for origem in (RAIZ / "contracts").glob("*.yaml"):
        (contratos / origem.name).write_bytes(origem.read_bytes())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PORTARIA_CONTRATOS", str(contratos))
    monkeypatch.setenv("PORTARIA_DB", str(tmp_path / "teste.db"))
    return tmp_path
