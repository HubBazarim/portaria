"""Fase 0: o gerador é determinístico e o gabarito descreve o que foi plantado."""

import csv
import io
import json
from pathlib import Path

import pytest

from portaria import amostras

RAIZ = Path(__file__).parents[1]


def test_gerador_produz_sempre_os_mesmos_bytes():
    assert amostras.gerar() == amostras.gerar()


def test_semente_diferente_muda_os_arquivos():
    assert amostras.gerar(1)["limpo.csv"] != amostras.gerar(2)["limpo.csv"]


def test_amostras_no_repositorio_sao_as_do_gerador():
    gerado = amostras.gerar()
    no_disco = {p.name: p.read_bytes() for p in (RAIZ / "samples").iterdir() if p.name != "README.md"}
    assert gerado.keys() == no_disco.keys()
    diferentes = [nome for nome in gerado if gerado[nome] != no_disco[nome]]
    assert diferentes == [], "rode: python -m portaria.amostras samples"


def test_gabarito_tem_os_tres_cenarios_e_aponta_linhas_que_existem():
    arquivos = amostras.gerar()
    gabarito = json.loads(arquivos["gabarito.json"])
    assert {"limpo.csv", "erros_de_linha.csv", "estrutura_quebrada.csv"} <= gabarito.keys()
    assert gabarito["limpo.csv"]["erros"] == []
    texto = arquivos["erros_de_linha.csv"].decode("latin-1")
    total = len(list(csv.reader(io.StringIO(texto), delimiter=";")))
    erros = gabarito["erros_de_linha.csv"]["erros"]
    assert erros
    assert all(2 <= e["linha"] <= total for e in erros)


@pytest.mark.parametrize("cnpj", ["12ABC34501DE35", "00000000000191", "00000000E08G12"])
def test_dv_do_gerador_confere_com_os_vetores_da_spec(cnpj):
    assert amostras.com_dv(cnpj[:12]) == cnpj
