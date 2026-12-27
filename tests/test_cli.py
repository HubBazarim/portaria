"""Fase 2 em diante: comandos e códigos de saída."""

import pytest

from portaria.cli import main
from portaria.core.contrato import carregar
from portaria.core.validacao import validar_arquivo


def rodar(capsys, *args) -> tuple[int, str]:
    with pytest.raises(SystemExit) as saida:
        main([str(a) for a in args])
    capturado = capsys.readouterr()
    return saida.value.code, capturado.out + capturado.err


def test_check_codigos_de_saida(pasta, samples, capsys):
    assert rodar(capsys, "check", samples / "limpo.csv", "-c", "vendas")[0] == 0
    codigo, texto = rodar(capsys, "check", samples / "erros_de_linha.csv", "-c", "vendas")
    assert codigo == 1
    assert "802 recebidas = 774 aceitas + 28 em quarentena" in texto
    assert rodar(capsys, "check", samples / "estrutura_quebrada.csv", "-c", "vendas")[0] == 2


def test_erro_de_uso_sai_com_3(pasta, samples, capsys):
    assert rodar(capsys, "check", "nao_existe.csv", "-c", "vendas")[0] == 3
    assert rodar(capsys, "check", samples / "limpo.csv")[0] == 3
    assert rodar(capsys, "comando_que_nao_existe")[0] == 3
    codigo, texto = rodar(capsys, "check", samples / "limpo.csv", "-c", "outro")
    assert (codigo, "vendas" in texto) == (3, True)  # diz quais contratos existem
    assert rodar(capsys, "check", samples / "limpo.csv", "-c", "../contracts/vendas")[0] == 3
    assert rodar(capsys, "--help")[0] == 0


def test_check_nao_grava_nada(pasta, samples, capsys):
    rodar(capsys, "check", samples / "limpo.csv", "-c", "vendas")
    assert not (pasta / "teste.db").exists()


def test_init_gera_rascunho_que_valida_a_propria_amostra(pasta, samples, capsys):
    codigo, texto = rodar(capsys, "init", samples / "limpo.csv", "--nome", "novo")
    assert codigo == 0, texto
    c = carregar(pasta / "contracts" / "novo.yaml")
    assert {n: col.tipo for n, col in c.colunas.items()} == {
        "pedido_id": "texto",
        "item": "inteiro",
        "cnpj": "cnpj",
        "data_venda": "data",
        "valor": "dinheiro_br",
        "vendedor": "texto",
    }
    assert c.chave == ["pedido_id", "item"]
    assert validar_arquivo(samples / "limpo.csv", c).status == "ACEITO"
    assert rodar(capsys, "init", samples / "limpo.csv", "--nome", "novo")[0] == 3  # não sobrescreve


def test_init_com_excel_e_cabecalho_feio(pasta, samples, capsys):
    (pasta / "feio.csv").write_text("2º Nome;Preço (R$);Nº\nA;1,50;1\nB;2,00;2\n", encoding="utf-8")
    assert rodar(capsys, "init", pasta / "feio.csv")[0] == 0
    c = carregar(pasta / "contracts" / "feio.yaml")
    assert list(c.colunas) == ["c_2o_nome", "preco_r", "no"]
    assert validar_arquivo(pasta / "feio.csv", c).status == "ACEITO"
    assert rodar(capsys, "init", samples / "excel_numerico.xlsx", "--aba", "Vendas")[0] == 0
    c = carregar(pasta / "contracts" / "excel_numerico.yaml")
    assert (c.arquivo.aba, c.colunas["cnpj"].tipo, c.colunas["data_venda"].tipo) == ("Vendas", "cnpj", "data")
