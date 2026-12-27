"""Gera as amostras sintéticas e o gabarito. Mesma semente, mesmos bytes.

Uso: python -m portaria.amostras samples

O cálculo do dígito verificador aqui é proposital e independente de br/cnpj.py: se as duas
versões discordarem, os testes de gabarito falham.
"""

import csv
import io
import json
import random
import re
import sys
import unicodedata
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import Workbook

SEMENTE = 20261227
CABECALHO = ["pedido_id", "item", "cnpj", "data_venda", "valor", "vendedor"]
VENDEDORES = ["Marina Alves", "João Peçanha", "Tereza Antunes", "Caio Brandão", "Lúcia Farias"]
ALFABETO = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def com_dv(base: str) -> str:
    """Completa as 12 primeiras posições com os dois dígitos verificadores."""
    for pesos in ((5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2), (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)):
        resto = sum((ord(c) - 48) * p for c, p in zip(base, pesos, strict=True)) % 11
        base += str(0 if resto < 2 else 11 - resto)
    return base


def trocar_dv(cnpj: str) -> str:
    return cnpj[:-1] + str((int(cnpj[-1]) + 1) % 10)


def mascara(c: str) -> str:
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"


def dinheiro(centavos: int) -> str:
    return f"{centavos // 100:,}".replace(",", ".") + f",{centavos % 100:02d}"


def _clientes(rnd: random.Random, quantos: int) -> list[str]:
    """CNPJs válidos. Os só com números usam ordem 98xx, para não coincidir com empresa real."""
    saida = []
    for i in range(quantos):
        if i % 3 == 0:
            base = "".join(rnd.choice(ALFABETO) for _ in range(7)) + rnd.choice("ABCDEFGH") + "0001"
        else:
            base = "0" + "".join(rnd.choice("0123456789") for _ in range(7)) + f"98{rnd.randrange(100):02d}"
        saida.append(com_dv(base))
    return saida


def _vendas(rnd: random.Random, quantas: int, clientes: list[str]) -> list[dict]:
    linhas, pedido = [], 100
    while len(linhas) < quantas:
        pedido += 1
        cnpj, vendedor = rnd.choice(clientes), rnd.choice(VENDEDORES)
        dia = date(2026, 10, 1) + timedelta(days=rnd.randrange(92))
        for item in range(1, rnd.randint(1, 4) + 1):
            linhas.append(
                {
                    "pedido_id": f"{pedido:06d}",
                    "item": str(item),
                    "cnpj": cnpj,
                    "data_venda": dia,
                    "valor": rnd.randint(500, 900_000),
                    "vendedor": vendedor,
                }
            )
    return linhas[:quantas]


def _texto(v: dict, rnd: random.Random | None = None) -> list[str]:
    cnpj = mascara(v["cnpj"]) if rnd and rnd.random() < 0.3 else v["cnpj"]
    return [
        v["pedido_id"],
        v["item"],
        cnpj,
        v["data_venda"].strftime("%d/%m/%Y"),
        dinheiro(v["valor"]),
        v["vendedor"],
    ]


def _csv(linhas: list[list[str]], separador: str, encoding: str, aspas: int = csv.QUOTE_MINIMAL) -> bytes:
    saida = io.StringIO()
    csv.writer(saida, delimiter=separador, quoting=aspas, lineterminator="\r\n").writerows(linhas)
    return saida.getvalue().encode(encoding)


def _limpo(vendas: list[dict], rnd: random.Random) -> tuple[bytes, dict]:
    linhas = [_texto(v, rnd) for v in vendas]
    return _csv([CABECALHO, *linhas], ";", "utf-8-sig"), _ficha(len(linhas), "ACEITO")


def _ficha(recebidas: int, status: str, erros=(), avisos=(), estrutura=()) -> dict:
    return {
        "contrato": "vendas",
        "status": status,
        "linhas_recebidas": recebidas,
        "linhas_em_quarentena": len({e["linha"] for e in erros}),
        "erros": sorted(erros, key=lambda e: (e["linha"], e["coluna"], e["regra"])),
        "avisos": sorted(avisos, key=lambda e: (e["linha"], e["coluna"], e["regra"])),
        "estrutura": sorted(estrutura, key=lambda e: (e["regra"], e["coluna"])),
    }


def _erros_de_linha(vendas: list[dict], rnd: random.Random) -> tuple[bytes, dict]:
    linhas = [_texto(v) for v in vendas]
    col = {nome: i for i, nome in enumerate(CABECALHO)}
    # Cada erro cai no primeiro item de um pedido diferente, longe dos outros.
    livres = [i for i, v in enumerate(vendas) if v["item"] == "1"]
    rnd.shuffle(livres)
    erros, avisos = [], []

    def anotar(destino, i, coluna, regra):
        destino.append({"linha": i + 2, "coluna": coluna, "regra": regra})

    plantar = [
        ("pedido_id", "", "obrigatorio_vazio"),
        ("cnpj", "   ", "obrigatorio_vazio"),
        ("data_venda", "", "obrigatorio_vazio"),
        ("valor", "", "obrigatorio_vazio"),
        ("item", "1,5", "inteiro_invalido"),
        ("item", "um", "inteiro_invalido"),
        ("item", "0", "abaixo_do_minimo"),
        ("valor", "-10,00", "abaixo_do_minimo"),
        ("cnpj", trocar_dv(com_dv("012345679812")), "cnpj_invalido"),
        ("cnpj", trocar_dv("12ABC34501DE35"), "cnpj_invalido"),
        ("cnpj", "00000000000000", "cnpj_invalido"),
        ("cnpj", "12ABC3450DE35", "cnpj_formato"),
        ("cnpj", "12ABC34501DE3X", "cnpj_formato"),
        ("cnpj", "1,23457E+13", "cnpj_notacao_cientifica"),
        ("data_venda", "31/02/2026", "data_invalida"),
        ("data_venda", "2026-11-05", "data_invalida"),
        ("data_venda", "11/25/2026", "data_invalida"),
        ("valor", "1234.56", "dinheiro_formato"),
        ("valor", "1.23,45", "dinheiro_formato"),
        ("valor", "mil reais", "dinheiro_formato"),
        ("valor", "#N/D", "erro_excel"),
        ("vendedor", "#REF!", "erro_excel"),
    ]
    for coluna, valor, regra in plantar:
        i = livres.pop()
        linhas[i][col[coluna]] = valor
        anotar(erros, i, coluna, regra)

    i = livres.pop()  # dois problemas na mesma linha: os dois precisam aparecer
    linhas[i][col["data_venda"]], linhas[i][col["valor"]] = "30/02/2026", "12.5"
    anotar(erros, i, "data_venda", "data_invalida")
    anotar(erros, i, "valor", "dinheiro_formato")

    i = livres.pop()
    linhas[i] = linhas[i][:4]
    anotar(erros, i, "", "colunas_a_menos")
    i = livres.pop()
    linhas[i] = [*linhas[i], "sobrou"]
    anotar(erros, i, "", "colunas_a_mais")

    # Aceitas com aviso: a Portaria ajusta a forma, mas conta que ajustou.
    i = livres.pop()
    linhas[i][col["cnpj"]] = "191"
    anotar(avisos, i, "cnpj", "cnpj_zeros_completados")
    i = livres.pop()
    linhas[i][col["cnpj"]] = "12abc34501de35"
    anotar(avisos, i, "cnpj", "cnpj_minusculas")
    i = livres.pop()
    linhas[i][col["vendedor"]] = "  Marina Alves "
    anotar(avisos, i, "vendedor", "espacos_removidos")

    # Repetição exata: a primeira entra, a cópia não. Mesma chave com outro valor: ninguém entra.
    origem = livres.pop()
    linhas.append(list(linhas[origem]))
    anotar(erros, len(linhas) - 1, "pedido_id+item", "linha_repetida")
    origem = livres.pop()
    copia = list(linhas[origem])
    copia[col["valor"]] = "77,77"
    linhas.append(copia)
    anotar(erros, origem, "pedido_id+item", "chave_conflitante")
    anotar(erros, len(linhas) - 1, "pedido_id+item", "chave_conflitante")

    return _csv([CABECALHO, *linhas], ";", "latin-1"), _ficha(len(linhas), "COM_QUARENTENA", erros, avisos)


def _estrutura_quebrada(vendas: list[dict]) -> tuple[bytes, dict]:
    cabecalho = ["Pedido ID", "Item", "CNPJ do Cliente", "dt_venda", "Valor", "Representante", "observacao"]
    linhas = [[*_texto(v), "ok"] for v in vendas]
    estrutura = [
        {"coluna": "cnpj", "regra": "coluna_faltando"},
        {"coluna": "data_venda", "regra": "coluna_faltando"},
        {"coluna": "CNPJ do Cliente", "regra": "coluna_extra"},
        {"coluna": "dt_venda", "regra": "coluna_extra"},
        {"coluna": "observacao", "regra": "coluna_extra"},
    ]
    return _csv([cabecalho, *linhas], ",", "utf-8", csv.QUOTE_ALL), _ficha(
        len(linhas), "REJEITADO", estrutura=estrutura
    )


def _reenvio(vendas: list[dict]) -> tuple[bytes, dict]:
    """O arquivo limpo de novo, com uma venda de outubro e uma de dezembro alteradas sem aviso."""
    novas, alteracoes = [dict(v) for v in vendas], []
    for periodo, diferenca in (("2026-10", -12_345), ("2026-12", 50_000)):
        v = next(v for v in novas if v["data_venda"].strftime("%Y-%m") == periodo and v["valor"] > 20_000)
        antes, v["valor"] = v["valor"], v["valor"] + diferenca
        alteracoes.append(
            {
                "pedido_id": v["pedido_id"],
                "item": v["item"],
                "periodo": periodo,
                "vendedor": v["vendedor"],
                "antes": antes,
                "depois": v["valor"],
            }
        )
    ficha = _ficha(len(novas), "ACEITO") | {"alteracoes": alteracoes}
    return _csv([CABECALHO, *(_texto(v) for v in novas)], ";", "utf-8-sig"), ficha


def _reenvio_com_falta(vendas: list[dict]) -> tuple[bytes, dict]:
    """O arquivo limpo de novo, sem três vendas de outubro. Ninguém avisou se foram canceladas."""
    outubro = [i for i, v in enumerate(vendas) if v["data_venda"].strftime("%Y-%m") == "2026-10"]
    fora = [outubro[k] for k in (5, 60, 200)]
    ausentes = [
        {"pedido_id": vendas[i]["pedido_id"], "item": vendas[i]["item"], "valor": vendas[i]["valor"]}
        for i in fora
    ]
    ficam = [_texto(v) for i, v in enumerate(vendas) if i not in fora]
    ficha = _ficha(len(ficam), "ACEITO") | {"ausentes": ausentes}
    return _csv([CABECALHO, *ficam], ";", "utf-8-sig"), ficha


RAMOS = [
    "Padaria",
    "Mercearia",
    "Auto Peças",
    "Farmácia",
    "Papelaria",
    "Construtora",
    "Distribuidora",
    "Ótica",
]
NOMES = [
    "Estrela do Vale",
    "São Benedito",
    "Três Irmãos",
    "Bela Vista",
    "Santo Antônio",
    "Flor do Campo",
    "Boa Esperança",
]
NOMES += [
    "Nova Aliança",
    "Pedra Branca",
    "Sol Nascente",
    "Água Clara",
    "Monte Alegre",
    "Vitória Régia",
    "Pão Dourado",
]
CIDADES = ["São Paulo", "Santos", "Ribeirão Preto", "Goiânia", "Belém", "Vitória", "Maringá", "Florianópolis"]


def _sem_acento(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()


def _clientes_rotulados(rnd: random.Random) -> tuple[bytes, dict]:
    """Cadastro com repetições rotuladas e armadilhas: homônimos, filiais e nomes quase iguais."""
    nomes = [f"{r} {n}" for r in RAMOS for n in NOMES]
    rnd.shuffle(nomes)
    letras = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    linhas: list[list[str]] = []
    mesmo, mesma_raiz = [], []

    def base() -> str:
        return "".join(rnd.choice(ALFABETO) for _ in range(6)) + rnd.choice(letras) + rnd.choice(letras)

    def incluir(cnpj: str, nome: str, cidade: str) -> int:
        linhas.append([cnpj, nome, cidade])
        return len(linhas) - 1

    for i, nome in enumerate(nomes):
        cidade, raiz = rnd.choice(CIDADES), base()
        matriz = com_dv(raiz + "0001")
        primeiro = incluir(matriz, f"{nome} Ltda", cidade)
        caso = i % 8
        if caso == 0:  # mesmo CNPJ, nome fantasia diferente
            mesmo.append((primeiro, incluir(matriz, f"Loja {i} {nome.split()[-1]}", cidade)))
        elif caso == 1:  # filial: mesma raiz, não é o mesmo cadastro
            incluir(com_dv(raiz + "0002"), f"{nome} Ltda", cidade)
            mesma_raiz.append(raiz)
        elif caso == 2:  # sem CNPJ, sem acento, outro tipo de empresa
            mesmo.append(
                (primeiro, incluir("", f"{_sem_acento(nome).upper()} ME", _sem_acento(cidade).upper()))
            )
        elif caso == 3:  # erro de digitação
            corte = len(nome) - 3
            mesmo.append((primeiro, incluir("", nome[:corte] + nome[corte + 1 :], cidade)))
        elif caso == 4:  # abreviação: difícil de propósito
            mesmo.append((primeiro, incluir("", f"{nome[:3]}. {nome.split(' ', 1)[1]}", cidade)))
        elif caso == 5:  # homônimo no mesmo município, outra empresa
            incluir(com_dv(base() + "0001"), f"{nome} EPP", cidade)
        elif caso == 6:  # nome quase igual sem CNPJ, outra empresa
            incluir("", f"{nome} II", cidade)
        else:  # mesmo nome em outro município
            incluir(
                com_dv(base() + "0001"), f"{nome} S/A", CIDADES[(CIDADES.index(cidade) + 1) % len(CIDADES)]
            )
    ordem = list(range(len(linhas)))
    rnd.shuffle(ordem)
    codigo = {antigo: f"C{novo + 1:04d}" for novo, antigo in enumerate(ordem)}
    corpo = [[codigo[i], *linhas[i]] for i in ordem]
    ficha = _ficha(len(corpo), "ACEITO") | {
        "contrato": "clientes",
        "mesmo_cliente": sorted(sorted(codigo[i] for i in par) for par in mesmo),
        "mesma_raiz": sorted(mesma_raiz),
    }
    return _csv([["codigo", "cnpj", "razao_social", "municipio"], *corpo], ";", "utf-8-sig"), ficha


def _excel(vendas: list[dict]) -> tuple[bytes, dict]:
    """Planilha como o Excel costuma entregar: CNPJ, data e valor como números."""
    livro = Workbook()
    livro.active.title = "Leia-me"
    livro.active.append(["Aba de instruções; os dados estão em Vendas"])
    aba = livro.create_sheet("Vendas")
    aba.append(CABECALHO)
    erros, avisos = [], []
    for i, v in enumerate(vendas):
        linha = i + 2
        cnpj = int(v["cnpj"]) if v["cnpj"].isdigit() else v["cnpj"]
        dia, valor = (
            datetime(v["data_venda"].year, v["data_venda"].month, v["data_venda"].day),
            v["valor"] / 100,
        )
        if isinstance(cnpj, int):
            avisos.append({"linha": linha, "coluna": "cnpj", "regra": "cnpj_zeros_completados"})
        if i == 40:
            dia = 46331  # data que perdeu o formato e virou número serial
            erros.append({"linha": linha, "coluna": "data_venda", "regra": "data_invalida"})
        if i == 80:
            valor = 10.005
            erros.append({"linha": linha, "coluna": "valor", "regra": "dinheiro_formato"})
        aba.append([v["pedido_id"], int(v["item"]), cnpj, dia, valor, v["vendedor"]])
    return _xlsx_estavel(livro), _ficha(len(vendas), "COM_QUARENTENA", erros, avisos)


def _comissoes() -> tuple[bytes, dict]:
    """As regras que vendas não usa: CPF, lista de valores, máximo e o que o Excel muda sozinho."""
    # CPFs de exemplo, conhecidos em manuais e testes. Nenhum foi sorteado, para não cair no de alguém.
    cpfs = ["12345678909", "111.444.777-35"]
    livro = Workbook()
    livro.active.title = "Comissões"
    livro.active.append(["recibo", "cpf", "pago_em", "comissao", "situacao", "observacao"])
    oculta = livro.create_sheet("Rascunho")
    oculta.append(["não usar"])
    oculta.sheet_state = "hidden"
    plantar = {  # linha da planilha -> (coluna, valor, regra, é erro?)
        3: ("cpf", "123.456.789", "cpf_formato", True),
        5: ("cpf", "12345678900", "cpf_invalido", True),
        7: ("comissao", 50000.01, "acima_do_maximo", True),
        9: ("situacao", "pago", "valor_fora_da_lista", True),
        11: ("cpf", 1234567890, "cpf_zeros_completados", False),
        13: ("comissao", 100.1000000001, "dinheiro_arredondado", False),
        15: ("pago_em", datetime(2026, 11, 5, 14, 30), "hora_descartada", False),
        17: ("observacao", 7, "texto_veio_como_numero", False),
        19: ("observacao", datetime(2026, 5, 3), "texto_veio_como_data", False),
        21: ("observacao", True, "texto_veio_como_logico", False),
        23: ("recibo", "R0021", "chave_repetida", False),
    }
    erros, avisos = [], []
    for linha in range(2, 32):
        valores = {
            "recibo": f"R{linha - 1:04d}",
            "cpf": cpfs[linha % 2],
            "pago_em": datetime(2026, 11, linha - 1),
            "comissao": linha * 10.5,
            "situacao": "paga",
            "observacao": "",
        }
        if linha in plantar:
            coluna, valor, regra, erro = plantar[linha]
            valores[coluna] = valor
            (erros if erro else avisos).append({"linha": linha, "coluna": coluna, "regra": regra})
        livro.active.append(list(valores.values()))
    estrutura = [
        {"coluna": "", "regra": "aba_oculta_ignorada"},
        {"coluna": "centro", "regra": "coluna_opcional_ausente"},
    ]
    ficha = _ficha(30, "COM_QUARENTENA", erros, avisos, estrutura)
    return _xlsx_estavel(livro), ficha | {"contrato": "comissoes"}


def _comissoes_sem_parcela() -> tuple[bytes, dict]:
    """As comissões de novo, já corrigidas, mas o recibo R0021 perdeu a segunda parcela. Ninguém avisou."""
    linhas = [["recibo", "cpf", "pago_em", "comissao", "situacao", "observacao"]]
    for linha in range(2, 32):
        if linha != 23:  # em comissoes.xlsx, as linhas 22 e 23 são as duas parcelas do R0021
            valor = f"{linha * 10.5:.2f}".replace(".", ",")
            linhas.append([f"R{linha - 1:04d}", "12345678909", f"{linha - 1:02d}/11/2026", valor, "paga", ""])
    ficha = _ficha(
        len(linhas) - 1, "ACEITO", estrutura=[{"coluna": "centro", "regra": "coluna_opcional_ausente"}]
    )
    menos = [{"recibo": "R0021", "tinha": 2, "veio": 1, "antes": 47_250, "agora": 23_100}]
    return _csv(linhas, ";", "utf-8-sig"), ficha | {"contrato": "comissoes", "menos_linhas_na_chave": menos}


def _recusados(vendas: list[dict]) -> dict[str, tuple[bytes, dict]]:
    """Um arquivo pequeno para cada motivo que recusa tudo."""
    linhas = [_texto(v) for v in vendas[:20]]

    def recusa(*regras, erros=(), recebidas=0):
        estrutura = [{"coluna": coluna, "regra": regra} for regra, coluna in regras]
        return _ficha(recebidas, "REJEITADO", erros, estrutura=estrutura)

    ruins = [[*x[:4], "a combinar", x[5]] if i < 3 else x for i, x in enumerate(linhas)]
    erros = [{"linha": i + 2, "coluna": "valor", "regra": "dinheiro_formato"} for i in range(3)]
    repetida = [[*x[:5], "JoÃ£o PeÃ§anha", x[4]] for x in linhas]
    return {
        "recusado_ilegivel.csv": (
            _csv([CABECALHO, *linhas], ";", "utf-8") + b'"aspas que nunca fecham;1\r\n',
            recusa(("leitura", "")),
        ),
        "recusado_so_cabecalho.csv": (_csv([CABECALHO], ";", "utf-8"), recusa(("sem_linhas", ""))),
        "recusado_muitos_erros.csv": (
            _csv([CABECALHO, *ruins], ";", "utf-8"),
            recusa(("quarentena_acima_do_limite", ""), erros=erros, recebidas=20),
        ),
        "recusado_coluna_repetida.csv": (
            _csv([[*CABECALHO, "Valor"], *repetida], ";", "utf-8"),
            recusa(("coluna_repetida", "valor"), ("acento_embaralhado", ""), recebidas=20),
        ),
    }


def _xlsx_estavel(livro: Workbook) -> bytes:
    """O openpyxl grava a hora atual no arquivo; aqui ela vira uma data fixa."""
    bruto, saida = io.BytesIO(), io.BytesIO()
    livro.save(bruto)
    with zipfile.ZipFile(bruto) as origem, zipfile.ZipFile(saida, "w", zipfile.ZIP_STORED) as destino:
        for nome in sorted(origem.namelist()):
            conteudo = origem.read(nome)
            if nome == "docProps/core.xml":
                conteudo = re.sub(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", b"2026-12-27T00:00:00Z", conteudo)
            info = zipfile.ZipInfo(nome, (2026, 12, 27, 0, 0, 0))
            info.create_system = 0
            destino.writestr(info, conteudo)
    return saida.getvalue()


def gerar(semente: int = SEMENTE) -> dict[str, bytes]:
    rnd = random.Random(semente)
    clientes = _clientes(rnd, 60)
    vendas = _vendas(rnd, 800, clientes)
    arquivos, gabarito = {}, {}
    arquivos["limpo.csv"], gabarito["limpo.csv"] = _limpo(vendas, rnd)
    arquivos["erros_de_linha.csv"], gabarito["erros_de_linha.csv"] = _erros_de_linha(
        _vendas(rnd, 800, clientes), rnd
    )
    arquivos["estrutura_quebrada.csv"], gabarito["estrutura_quebrada.csv"] = _estrutura_quebrada(vendas[:50])
    arquivos["excel_numerico.xlsx"], gabarito["excel_numerico.xlsx"] = _excel(vendas[:120])
    arquivos["reenvio_alterado.csv"], gabarito["reenvio_alterado.csv"] = _reenvio(vendas)
    arquivos["clientes.csv"], gabarito["clientes.csv"] = _clientes_rotulados(rnd)
    arquivos["reenvio_com_falta.csv"], gabarito["reenvio_com_falta.csv"] = _reenvio_com_falta(vendas)
    for nome, (conteudo, ficha) in {
        "comissoes.xlsx": _comissoes(),
        "comissoes_sem_parcela.csv": _comissoes_sem_parcela(),
        **_recusados(vendas),
    }.items():
        arquivos[nome], gabarito[nome] = conteudo, ficha
    arquivos["gabarito.json"] = (json.dumps(gabarito, ensure_ascii=False, indent=1) + "\n").encode()
    return arquivos


def main() -> None:
    pasta = Path(sys.argv[1] if len(sys.argv) > 1 else "samples")
    pasta.mkdir(parents=True, exist_ok=True)
    for nome, conteudo in gerar().items():
        (pasta / nome).write_bytes(conteudo)
        print(f"{nome}: {len(conteudo):,} bytes".replace(",", "."))


if __name__ == "__main__":
    main()
