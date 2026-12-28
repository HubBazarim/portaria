"""Gera as cinco planilhas fictícias da demonstração e o gabarito. Mesma semente, mesmos bytes.

Uso, na raiz do projeto: python -m demo.planilhas

Empresas, pessoas e valores são inventados. Os CNPJs têm letras ou ordem 98xx, que não coincidem com
empresa real, e os CPFs são os de exemplo que aparecem em manuais.
"""

import csv
import io
import json
import random
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook

from portaria.amostras import _clientes, _xlsx_estavel, dinheiro, mascara, trocar_dv

PASTA = Path(__file__).parent / "planilhas"
SEMENTE = 20261228


def _csv(linhas: list[list], codificacao: str) -> bytes:
    saida = io.StringIO()
    csv.writer(saida, delimiter=";", lineterminator="\r\n").writerows(linhas)
    return saida.getvalue().encode(codificacao)


def _xlsx(linhas: list[list], larguras: list[int]) -> bytes:
    livro = Workbook()
    for linha in linhas:
        livro.active.append(linha)
    for coluna, largura in zip("ABCDEFGH", larguras, strict=False):
        livro.active.column_dimensions[coluna].width = largura
    return _xlsx_estavel(livro)


def _dia(rnd: random.Random, mes: int, ultimo: int) -> str:
    return (date(2026, mes, 1) + timedelta(days=rnd.randrange(ultimo))).strftime("%d/%m/%Y")


def _cafe(rnd: random.Random) -> tuple[bytes, dict]:
    """Uma torrefação manda as vendas do mês em Excel, com os erros de quem digita à mão."""
    clientes = _clientes(rnd, 24)
    produtos = {
        "Café em grão": (18000, 96000),
        "Café moído": (12000, 64000),
        "Cápsulas": (9000, 48000),
        "Filtro de papel": (2500, 9000),
    }
    linhas = []
    for i in range(118):
        produto = rnd.choice(list(produtos))
        linhas.append(
            [
                f"SA-{1041 + i}",
                mascara(rnd.choice(clientes)),
                _dia(rnd, 10, 31),
                produto,
                dinheiro(rnd.randint(*produtos[produto])),
                rnd.choice(["Helena Prado", "Davi Moura", "Iara Campos"]),
            ]
        )
    linhas[11][1] = mascara(trocar_dv(clientes[4]))
    linhas[23][2] = "31/09/2026"
    linhas[37][4] = "1250.90"
    linhas[52][0] = linhas[51][0]
    linhas[70][4] = "-320,00"
    linhas[88][5] = ""
    linhas[101][3] = "Cafe gelado"
    erros = [
        [13, "cnpj", "cnpj_invalido"],
        [25, "data", "data_invalida"],
        [39, "valor", "dinheiro_formato"],
        [53, "pedido", "chave_conflitante"],
        [54, "pedido", "chave_conflitante"],
        [72, "valor", "abaixo_do_minimo"],
        [90, "vendedor", "obrigatorio_vazio"],
        [103, "produto", "valor_fora_da_lista"],
    ]
    titulos = ["Pedido", "CNPJ", "Data", "Produto", "Valor", "Vendedor"]
    return _xlsx([titulos, *linhas], [12, 22, 13, 18, 12, 16]), {
        "status": "COM_QUARENTENA",
        "recebidas": 118,
        "aceitas": 110,
        "erros": erros,
        "avisos": [],
    }


def _fretes(rnd: random.Random) -> list[list]:
    empresas = ["Rota Clara", "Expresso Jatobá", "Três Pontes", "Vale Norte"]
    cidades = ["Campinas", "Uberaba", "Londrina", "Joinville", "Anápolis", "Niterói", "Sobral"]
    linhas = []
    for i in range(96):
        peso = rnd.randint(8, 900)
        frete = 4500 + peso * rnd.randint(38, 72)
        linhas.append(
            [
                f"CT{70210 + i}",
                rnd.choice(empresas),
                rnd.choice(cidades),
                _dia(rnd, 9, 30),
                str(peso),
                dinheiro(frete),
            ]
        )
    return linhas


def _reembolsos(rnd: random.Random) -> tuple[bytes, dict]:
    """CSV antigo, em Latin-1. O CPF nunca aparece inteiro no resultado."""
    equipe = [
        ("Nina Barreto", "123.456.789-09"),
        ("Otávio Lins", "111.444.777-35"),
        ("Célia Fontes", "529.982.247-25"),
    ]
    faixas = {
        "Transporte": (1200, 18000),
        "Hospedagem": (16000, 92000),
        "Refeição": (2200, 14000),
        "Material": (1500, 38000),
    }
    linhas = []
    for i in range(42):
        nome, cpf = rnd.choice(equipe)
        categoria = rnd.choice(list(faixas))
        valor = "R$ " + dinheiro(rnd.randint(*faixas[categoria]))
        linhas.append([f"N{3001 + i}", nome, cpf, _dia(rnd, 11, 30), categoria, valor])
    linhas[6][2] = "123.456.789-00"
    linhas[17][3] = "31/11/2026"
    linhas[25][4] = "Happy hour"
    linhas[33][4], linhas[33][5] = "Refeição", "R$ 4.850,00"
    titulos = ["Nota", "Funcionário", "CPF", "Data", "Categoria", "Valor"]
    return _csv([titulos, *linhas], "latin-1"), {
        "status": "COM_QUARENTENA",
        "recebidas": 42,
        "aceitas": 38,
        "erros": [
            [8, "cpf", "cpf_invalido"],
            [19, "data", "data_invalida"],
            [27, "categoria", "valor_fora_da_lista"],
            [35, "valor", "acima_do_maximo"],
        ],
        "avisos": [],
    }


def _contas(rnd: random.Random) -> tuple[bytes, dict]:
    """Dois títulos mudaram e o Excel guardou um CNPJ como número, sem o zero da frente."""
    nomes = ["Papelaria Girassol", "Luz do Vale", "Limpeza Aurora", "Gráfica Ipê", "Água Serena"]
    cnpjs = [c for c in _clientes(rnd, 9) if c.isdecimal()][: len(nomes)]
    linhas = []
    for i in range(54):
        j = rnd.randrange(len(nomes))
        valor = dinheiro(rnd.randint(8000, 420000))
        linhas.append([f"{8801 + i}", nomes[j], mascara(cnpjs[j]), _dia(rnd, 12, 31), valor])
    linhas[20][1], linhas[20][2] = nomes[0], int(cnpjs[0])
    titulos = ["Nota fiscal", "Fornecedor", "CNPJ", "Dt Vencimento", "Vlr Total"]
    return _xlsx([titulos, *linhas], [13, 22, 22, 16, 13]), {
        "status": "REJEITADO",
        "recebidas": 54,
        "aceitas": 0,
        "sugestoes": {"Dt Vencimento": "data_vencimento", "Vlr Total": "valor_total"},
        "depois_de_aceitar": {"status": "ACEITO", "aceitas": 54, "avisos": [[22, "cnpj"]]},
    }


def gerar() -> dict[str, bytes]:
    rnd = random.Random(SEMENTE)  # noqa: S311 - dado de exemplo, não segredo
    arquivos, gabarito = {}, {}
    arquivos["cafe_vendas_outubro.xlsx"], gabarito["cafe_vendas_outubro.xlsx"] = _cafe(rnd)

    titulos = ["Conhecimento", "Transportadora", "Destino", "Data entrega", "Peso kg", "Frete"]
    fretes = _fretes(rnd)
    limpo = {"status": "ACEITO", "erros": [], "avisos": []}
    arquivos["fretes_setembro.csv"] = _csv([titulos, *fretes], "utf-8-sig")
    gabarito["fretes_setembro.csv"] = limpo | {"recebidas": 96, "aceitas": 96}

    # O reenvio troca um valor e esquece três entregas. Ninguém avisou de nenhuma das duas coisas.
    antes = fretes[40][5]
    centavos = int(antes.replace(".", "").replace(",", ""))
    novo = [list(x) for x in fretes]
    novo[40][5] = dinheiro(centavos + 18700)
    sumiram = [novo[i][0] for i in (15, 58, 77)]
    novo = [x for x in novo if x[0] not in sumiram]
    arquivos["fretes_setembro_reenvio.csv"] = _csv([titulos, *novo], "utf-8-sig")
    gabarito["fretes_setembro_reenvio.csv"] = limpo | {
        "recebidas": 93,
        "aceitas": 93,
        "diferenca_centavos": 18700,
        "sumiram": sumiram,
    }

    arquivos["reembolsos_novembro.csv"], gabarito["reembolsos_novembro.csv"] = _reembolsos(rnd)
    arquivos["fornecedores_dezembro.xlsx"], gabarito["fornecedores_dezembro.xlsx"] = _contas(rnd)
    texto = json.dumps(gabarito, ensure_ascii=False, indent=2) + "\n"
    return arquivos | {"gabarito.json": texto.encode()}


if __name__ == "__main__":
    PASTA.mkdir(exist_ok=True)
    for nome, conteudo in gerar().items():
        (PASTA / nome).write_bytes(conteudo)
        print(nome, len(conteudo))
