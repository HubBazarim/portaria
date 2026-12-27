"""Arquivos que liam errado sem avisar: prefixo no XML, abas a mais, acento estragado, códigos virando data."""

import io
import re
import zipfile
from datetime import datetime

import pytest
from openpyxl import Workbook

from portaria.core.contrato import ErroContrato, carregar, localizar
from portaria.core.validacao import validar_conteudo
from tests.test_validacao import contrato

TEXTO = contrato("tipo: texto")


def livro(*linhas, extra=None) -> bytes:
    w = Workbook()
    w.active.title = "Vendas"
    for linha in linhas:
        w.active.append(linha)
    if extra:
        extra(w)
    saida = io.BytesIO()
    w.save(saida)
    return saida.getvalue()


def trocar(xlsx: bytes, mudar) -> bytes:
    """Reescreve o XML da primeira aba, para imitar outros programas."""
    saida = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(xlsx)) as origem, zipfile.ZipFile(saida, "w") as destino:
        for nome in origem.namelist():
            parte = origem.read(nome)
            destino.writestr(nome, mudar(parte.decode()) if nome.endswith("sheet1.xml") else parte)
    return saida.getvalue()


def com_prefixo(xml: str) -> str:
    """Como o Open XML SDK, da Microsoft, grava: <x:c><x:f>."""
    return re.sub(r"<(/?)(\w)", r"<\1x:\2", xml).replace("xmlns=", "xmlns:x=")


def regras(r):
    return [o.regra for o in r.estrutura]


@pytest.mark.parametrize("mudar", [str, com_prefixo])
def test_formula_sem_resultado_e_recusada_em_qualquer_dialeto(mudar):
    r = validar_conteudo(trocar(livro(["id", "x"], ["1", "=1+1"], ["2", "b"]), mudar), "a.xlsx", TEXTO)
    assert (r.status, "célula B2" in r.estrutura[0].mensagem) == ("REJEITADO", True)


@pytest.mark.parametrize("mudar", [str, com_prefixo])
def test_formula_calculada_que_deu_vazio_e_aceita(mudar):
    def excel(xml):
        return mudar(
            re.sub(r'<c r="B2"[^>]*>.*?</c>', '<c r="B2" t="str"><f>IF(A2="","",A2)</f><v></v></c>', xml)
        )

    r = validar_conteudo(trocar(livro(["id", "x"], ["1", "=1+1"], ["2", "b"]), excel), "a.xlsx", TEXTO)
    assert [x.valores for x in r.linhas] == [("1", None), ("2", "b")]


@pytest.mark.parametrize("mudar", [lambda x: x[:-60], lambda x: x.replace("<v>10.5</v>", "<v>abc</v>")])
def test_excel_corrompido_e_recusado_sem_quebrar(mudar):
    r = validar_conteudo(trocar(livro(["id", "x"], ["1", 10.5]), mudar), "a.xlsx", TEXTO)
    assert (r.status, regras(r)) == ("REJEITADO", ["leitura"])


def test_duas_abas_com_dados_nao_sao_escolhidas_no_chute():
    def fevereiro(w):
        w.create_sheet("Fevereiro").append(["id", "x"])
        w.create_sheet("Vazia")

    r = validar_conteudo(livro(["id", "x"], ["1", "a"], extra=fevereiro), "a.xlsx", TEXTO)
    assert r.status == "REJEITADO"
    assert "Vendas, Fevereiro" in r.estrutura[0].mensagem


def test_aba_oculta_nao_e_lida_e_e_avisada():
    def dados(w):
        for linha in (["id", "x"], ["9", "certo"]):
            (w["Dados"] if "Dados" in w.sheetnames else w.create_sheet("Dados")).append(linha)
        w["Vendas"].sheet_state = "hidden"
        w.active = 1

    r = validar_conteudo(livro(["id", "x"], ["1", "velho"], extra=dados), "a.xlsx", TEXTO)
    assert (r.aba, [x.valores for x in r.linhas]) == ("Dados", [("9", "certo")])
    assert (r.status, regras(r)) == ("ACEITO", ["aba_oculta_ignorada"])


def test_codigo_que_o_excel_virou_data_ou_logico_e_avisado():
    r = validar_conteudo(livro(["id", "x"], [datetime(2026, 5, 3), True]), "a.xlsx", TEXTO)
    assert r.status == "ACEITO"
    assert [(o.coluna, o.regra) for o in r.avisos] == [
        ("id", "texto_veio_como_data"),
        ("x", "texto_veio_como_logico"),
    ]


def test_utf8_com_byte_estragado_e_recusado_e_diz_a_linha():
    r = validar_conteudo("id;x\n1;Júlia Água Índio\n2;ok ".encode() + b"\xff\n", "a.csv", TEXTO)
    assert (r.status, "linha 3" in r.estrutura[0].mensagem) == ("REJEITADO", True)


@pytest.mark.parametrize(
    "dados",
    [
        "id;x\n1;JÃºlia\n".encode(),
        "id;x\n1;Júlia\n2;ok ".encode() + b"\xff\n",
        *(
            f"id;x\n1;{certo.encode().decode('cp1252')}\n".encode()
            for certo in ("SÃO", "JOSÉ", "Nº 5", "JÓIA", "MAÇÃ")
        ),
        "id;x\n1;S\ufffdO PAULO\n".encode(),
    ],
)
def test_acento_embaralhado_e_avisado(dados):
    r = validar_conteudo(dados, "a.csv", TEXTO)
    assert (r.status, regras(r)) == ("ACEITO", ["acento_embaralhado"])
    assert "linha 2" in r.estrutura[0].mensagem


@pytest.mark.parametrize(
    "texto", ["AÇÃO Nº 5", "“MAÇÔ", "JOÃO E IRMÃ", "São João; já é", "MAÇÖVERDE", "IRMÃ… E Cº", "ÂNGELA Â"]
)
@pytest.mark.parametrize("encoding", ["utf-8", "cp1252"])
def test_acento_certo_nao_gera_alarme_falso(texto, encoding):
    r = validar_conteudo(f'id;x\n1;"{texto}"\n'.encode(encoding), "a.csv", TEXTO)
    assert (r.status, regras(r), r.linhas[0].valores[1]) == ("ACEITO", [], texto)


def test_acento_embaralhado_dentro_do_excel_tambem_e_avisado():
    r = validar_conteudo(livro(["id", "x"], ["1", "certo"], ["2", "SÃƒO"]), "a.xlsx", TEXTO)
    assert (r.status, regras(r)) == ("ACEITO", ["acento_embaralhado"])
    assert "linha 3" in r.estrutura[0].mensagem


def test_contrato_em_ansi_nao_quebra_nem_esconde_os_outros(pasta):
    (pasta / "contracts" / "aaa.yaml").write_bytes("contrato: x\nremetente: João\n".encode("latin-1"))
    with pytest.raises(ErroContrato, match="UTF-8"):
        carregar(pasta / "contracts" / "aaa.yaml")
    assert localizar("vendas_mensais", pasta / "contracts").stem == "vendas"
