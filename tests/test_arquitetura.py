"""core/ e br/ são determinísticos: nunca importam llm/ nem um cliente de modelo."""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).parents[1] / "src" / "portaria"
PROIBIDOS = ("portaria.llm", "ollama", "openai", "anthropic")


def importados(arquivo: Path) -> set[str]:
    nomes = set()
    pacote = ["portaria", *arquivo.relative_to(SRC).parent.parts]
    for no in ast.walk(ast.parse(arquivo.read_text(encoding="utf-8"))):
        if isinstance(no, ast.Import):
            nomes |= {a.name for a in no.names}
        elif isinstance(no, ast.ImportFrom):
            base = pacote[: len(pacote) - no.level + 1] if no.level else []
            modulo = ".".join([*base, *([no.module] if no.module else [])])
            nomes |= {modulo, *(f"{modulo}.{a.name}" for a in no.names)}
    return nomes


@pytest.mark.parametrize("pasta", ["core", "br", "cartorio", "concilia", "chaves", "cortina"])
def test_modulo_deterministico_nao_importa_llm(pasta):
    arquivos = list((SRC / pasta).glob("**/*.py"))
    assert arquivos
    for arquivo in arquivos:
        ruins = [n for n in importados(arquivo) if n.startswith(PROIBIDOS)]
        assert ruins == [], f"{arquivo.name} importa {ruins}"


def test_o_teste_de_importacao_enxerga_import_relativo(tmp_path):
    alvo = SRC / "core" / "leitura.py"
    assert "portaria.br.base" in importados(alvo)
