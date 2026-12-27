"""Fase 1: leitura segura. Tudo chega como texto; nada é adivinhado nem executado."""

import csv
import io
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from openpyxl import Workbook

from portaria.br.base import TextoData, TextoNumerico
from portaria.core import leitura
from portaria.core.leitura import ErroLeitura, ler, ler_caminho

SAMPLES = Path(__file__).parents[1] / "samples"


def planilha(linhas, aba="Vendas") -> bytes:
    livro = Workbook()
    livro.active.title = aba
    for linha in linhas:
        livro.active.append(linha)
    saida = io.BytesIO()
    livro.save(saida)
    return saida.getvalue()


def test_amostras_lidas_sem_perder_zeros():
    lido = ler_caminho(SAMPLES / "limpo.csv")
    assert (lido.encoding, lido.separador, len(lido.linhas)) == ("utf-8-sig", ";", 800)
    assert lido.cabecalho == ["pedido_id", "item", "cnpj", "data_venda", "valor", "vendedor"]
    assert lido.linhas[0].numero == 2
    assert all(linha.celulas[0].startswith("000") for linha in lido.linhas)


def test_latin1_e_virgula_sao_detectados_e_registrados():
    assert ler_caminho(SAMPLES / "erros_de_linha.csv").encoding == "latin-1"
    assert ler_caminho(SAMPLES / "estrutura_quebrada.csv").separador == ","


def test_excel_conta_o_que_era_numero_e_o_que_era_data():
    lido = ler_caminho(SAMPLES / "excel_numerico.xlsx", aba="Vendas")
    assert lido.linhas[0].celulas[0] == "000101"
    assert isinstance(lido.linhas[0].celulas[3], TextoData)
    assert isinstance(lido.linhas[0].celulas[4], TextoNumerico)
    assert lido.aba == "Vendas"


def test_aspas_e_travessao_do_windows_nao_viram_lixo():
    lido = ler("nome;x\nPreço – “bom”;1\n".encode("cp1252"), "a.csv")
    assert (lido.encoding, lido.linhas[0].celulas[0]) == ("cp1252", "Preço – “bom”")


@settings(max_examples=60, deadline=None)
@given(
    st.lists(
        st.lists(
            st.text(st.characters(codec="utf-8", exclude_characters="\0\r\ufeff")), min_size=3, max_size=3
        ).filter(lambda c: any(x.strip() for x in c)),
        min_size=1,
        max_size=8,
    ),
    st.sampled_from([";", ",", "\t", "|"]),
)
def test_csv_ida_e_volta_preserva_cada_celula(linhas, separador):
    saida = io.StringIO()
    csv.writer(saida, delimiter=separador, quoting=csv.QUOTE_ALL).writerows([["a", "b", "c"], *linhas])
    lido = ler(saida.getvalue().encode(), "x.csv")
    assert [linha.celulas for linha in lido.linhas] == linhas


def test_arquivo_acima_do_limite_e_recusado_com_mensagem_clara(tmp_path):
    grande = tmp_path / "grande.csv"
    grande.write_bytes(b"a;b\n" + b"1;2\n" * 400_000)
    with pytest.raises(ErroLeitura, match=r"1,5 MB.*limite.*1 MB"):
        ler_caminho(grande, max_mb=1)
    with pytest.raises(ErroLeitura, match="mais de 10 linhas"):
        ler_caminho(grande, max_mb=5, max_linhas=10)


@pytest.mark.parametrize(
    ("conteudo", "nome", "mensagem"),
    [
        (b"", "a.csv", "vazio"),
        (b"\n\n", "a.csv", "vazio"),
        ("a;b\n1;2".encode("utf-16"), "a.csv", "UTF-16"),
        (b"a;b\n1;\0\n", "a.csv", "nulo"),
        (b'a;b\n1;"sem fim\n2;3\n', "a.csv", "aspas"),
        (b"PK\x03\x04", "a.csv", "Excel"),
        (b"a;b\n1;2\n", "a.xlsx", "Excel"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "a.xls", "xlsx"),
        (b"x", "a.xlsm", "xlsm"),
        (b"PK\x03\x04quebrado", "a.xlsx", "Excel"),
    ],
)
def test_arquivo_ilegivel_tem_mensagem_em_portugues(conteudo, nome, mensagem):
    with pytest.raises(ErroLeitura, match=mensagem):
        ler(conteudo, nome)


def test_formato_fora_do_contrato():
    with pytest.raises(ErroLeitura, match="xlsx"):
        ler(b"a;b\n1;2\n", "a.csv", formatos=("xlsx",))


def test_aba_inexistente_lista_as_que_existem():
    with pytest.raises(ErroLeitura, match=r"Vendas.*Outra"):
        ler(planilha([["a"], [1]], aba="Outra"), "a.xlsx", aba="Vendas")


def test_formula_sem_valor_calculado_nao_some_em_silencio():
    with pytest.raises(ErroLeitura, match="B2"):
        ler(planilha([["a", "b"], ["x", "=1+1"]]), "a.xlsx")


def test_zip_bomba_e_recusada(monkeypatch):
    monkeypatch.setattr(leitura, "MAX_DESCOMPACTADO", 1000)
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", b"0" * 100_000)
    with pytest.raises(ErroLeitura, match="descompactada"):
        ler(saida.getvalue(), "a.xlsx")


def test_linhas_em_branco_nao_contam_mas_a_numeracao_segue_a_planilha():
    lido = ler(b"a;b\n1;2\n;\n\n3;4\n\n\n", "a.csv")
    assert [linha.numero for linha in lido.linhas] == [2, 5]
    assert lido.linhas_em_branco == 2


def test_tipos_do_excel_viram_texto_sem_notacao_cientifica():
    lido = ler(
        planilha([["a", "b", "c", "d"], [12345678000195, 0.00001, True, datetime(2026, 1, 2, 3, 4)]]),
        "a.xlsx",
    )
    assert lido.linhas[0].celulas == ["12345678000195", "0.00001", "VERDADEIRO", "2026-01-02T03:04:00"]
