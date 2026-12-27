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
    monkeypatch.delenv("PORTARIA_DEVOLUTIVAS", raising=False)
    return tmp_path


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def destino(request, tmp_path):
    """Endereço de um banco vazio. O PostgreSQL usa um esquema descartável por teste."""
    if request.param == "sqlite":
        yield str(tmp_path / "banco.db")
        return
    url = os.environ.get("PORTARIA_TEST_PG")
    if not url:
        pytest.skip("PORTARIA_TEST_PG não definido")
    import uuid

    import psycopg

    esquema = f"teste_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(url, autocommit=True) as con:
        con.execute(f"CREATE SCHEMA {esquema}")
        yield f"{url}?options=-csearch_path%3D{esquema}"
        con.execute(f"DROP SCHEMA {esquema} CASCADE")


@pytest.fixture
def banco(destino):
    from portaria.core.banco import Banco

    with Banco(destino) as aberto:
        yield aberto
