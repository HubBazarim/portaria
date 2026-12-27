"""Do arquivo original ao banco, por um caminho que não usa a leitura nem a validação da Portaria.

Os bytes são lidos com a biblioteca padrão (o XLSX, direto do XML), o valor esperado é calculado aqui, e o resultado
é comparado com o que foi gravado, linha por linha.
"""

import csv
import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from decimal import ROUND_HALF_UP, Decimal

import pytest

from portaria.core.contrato import carregar
from portaria.core.validacao import validar_arquivo
from portaria.servico import receber
from tests.conftest import RAIZ

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def ler_csv(caminho, codificacao):
    texto = caminho.read_bytes().decode(codificacao)
    linhas = csv.reader(io.StringIO(texto, newline=""), delimiter=";")
    return {n: [("t", c) for c in linha] for n, linha in enumerate(linhas, 1) if n > 1}


def ler_xlsx(caminho, folha):
    with zipfile.ZipFile(caminho) as pacote:
        raiz = ET.fromstring(pacote.read(f"xl/worksheets/{folha}.xml"))  # noqa: S314 - arquivo do repositório
    linhas = {}
    for linha in raiz.iter(NS + "row"):
        celulas = [("t", "")] * 7
        for c in linha:
            coluna = ord(re.match("[A-Z]", c.get("r"))[0]) - ord("A")
            valor = c.find(NS + "v")
            if c.get("t") == "inlineStr":
                celulas[coluna] = ("t", "".join(t.text or "" for t in c.iter(NS + "t")))
            elif valor is not None:
                celulas[coluna] = ("n", valor.text)
        linhas[int(linha.get("r"))] = celulas
    return {n: celulas for n, celulas in linhas.items() if n > 1}


def documento(celula, tamanho=14):
    return "".join(c for c in celula[1].upper() if c.isalnum()).rjust(tamanho, "0") if celula[1] else None


def dia(celula):
    tipo, texto = celula
    if tipo == "n":
        return (dt.datetime(1899, 12, 30) + dt.timedelta(days=float(texto))).date().isoformat()
    d, m, a = texto.strip().split("/")
    return f"{a}-{m}-{d}"


def centavos(celula):
    tipo, texto = celula
    if tipo == "t":
        texto = texto.replace("R$", "").strip().replace(".", "").replace(",", ".")
    return int((Decimal(texto) * 100).quantize(Decimal(1), ROUND_HALF_UP))


def limpo(celula):
    return celula[1].strip() or None


def venda(c):
    return {
        "pedido_id": limpo(c[0]),
        "item": int(Decimal(c[1][1])),
        "cnpj": documento(c[2]),
        "data_venda": dia(c[3]),
        "valor_centavos": centavos(c[4]),
        "vendedor": limpo(c[5]),
    }


def cliente(c):
    return {"codigo": c[0][1], "cnpj": documento(c[1]), "razao_social": limpo(c[2]), "municipio": limpo(c[3])}


def comissao(c):
    return {
        "recibo": c[0][1],
        "cpf": documento(c[1], 11),
        "pago_em": dia(c[2]),
        "comissao_centavos": centavos(c[3]),
        "situacao": c[4][1],
    }


@pytest.mark.parametrize(
    ("nome", "leitura", "contrato", "esperado", "gravadas", "retidas"),
    [
        ("limpo.csv", "utf-8-sig", "vendas", venda, 800, 0),
        ("erros_de_linha.csv", "latin-1", "vendas", venda, 774, 28),
        ("excel_numerico.xlsx", "sheet2", "vendas", venda, 118, 2),
        ("comissoes.xlsx", "sheet1", "comissoes", comissao, 26, 4),
        ("clientes.csv", "utf-8-sig", "clientes", cliente, 224, 0),
    ],
)
def test_cada_linha_chega_igual(banco, samples, nome, leitura, contrato, esperado, gravadas, retidas):
    regra = carregar(RAIZ / "contracts" / f"{contrato}.yaml")
    receber(banco, validar_arquivo(samples / nome, regra))
    original = (ler_xlsx if nome.endswith("xlsx") else ler_csv)(samples / nome, leitura)
    banco_tem = {r["_linha"]: r for r in banco.consultar(f'SELECT * FROM "dados_{regra.contrato}"')}
    fora = {r["linha"] for r in banco.consultar("SELECT DISTINCT linha FROM quarentena")}

    assert (len(banco_tem), len(fora)) == (gravadas, retidas)
    assert banco_tem.keys() | fora == original.keys()
    assert not banco_tem.keys() & fora
    diferentes = {}
    for n, r in banco_tem.items():
        certo = esperado(original[n])
        if certo != {c: r[c] for c in certo}:
            diferentes[n] = (certo, dict(r))
    assert diferentes == {}
