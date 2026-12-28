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


def test_load_grava_devolve_e_nao_repete(pasta, samples, capsys):
    codigo, texto = rodar(capsys, "load", samples / "erros_de_linha.csv", "-c", "vendas")
    assert (codigo, "Gravado como lote 1" in texto) == (1, True)
    salvos = {p.name for p in (pasta / "data" / "devolutivas").iterdir()}
    assert salvos == {"lote_00001.txt", "lote_00001.html", "lote_00001_quarentena.csv"}
    codigo, texto = rodar(capsys, "load", samples / "erros_de_linha.csv", "-c", "vendas")
    assert (codigo, "já entrou como lote 1" in texto) == (1, True)
    codigo, texto = rodar(capsys, "historico", "vendas")
    assert (codigo, texto.count("lote ")) == (0, 1)


def test_banco_inacessivel_vira_mensagem_e_nao_rastro_de_erro(pasta, samples, capsys, monkeypatch):
    (pasta / "arquivo").write_text("x")
    monkeypatch.setenv("PORTARIA_DB", str(pasta / "arquivo" / "banco.db"))
    codigo, texto = rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    assert (codigo, "PORTARIA_DB" in texto, "Traceback" in texto) == (3, True, False)


def test_mapear_so_grava_o_que_foi_aprovado(pasta, samples, capsys, monkeypatch):
    arquivo = samples / "estrutura_quebrada.csv"
    codigo, texto = rodar(capsys, "check", arquivo, "-c", "vendas")
    assert (codigo, "portaria mapear" in texto) == (2, True)
    respostas = iter(["talvez", "sim", ""])
    monkeypatch.setattr("typer.prompt", lambda *a, **k: next(respostas) or k["default"])
    codigo, texto = rodar(capsys, "mapear", arquivo, "-c", "vendas")
    assert (codigo, "1 apelido gravado" in texto) == (0, True)
    c = carregar(pasta / "contracts" / "vendas.yaml")
    assert (c.colunas["cnpj"].apelidos, c.colunas["data_venda"].apelidos) == (["CNPJ do Cliente"], [])
    assert rodar(capsys, "mapear", arquivo, "-c", "vendas", "--aceitar", "dt_venda=data_venda")[0] == 0
    assert rodar(capsys, "load", arquivo, "-c", "vendas")[0] == 0
    codigo, texto = rodar(capsys, "mapear", arquivo, "-c", "vendas")
    assert (codigo, "Nada a mapear" in texto) == (0, True)


def test_mapear_sem_sugestao_diz_o_proximo_passo(pasta, samples, capsys):
    texto = (
        (samples / "limpo.csv")
        .read_bytes()
        .decode("utf-8-sig")
        .replace("vendedor", "Representante da venda", 1)
    )
    for titulo, esperado in (
        ("Representante da venda", '--aceitar "Representante da venda=vendedor"'),
        (
            "Rep $(calc)",
            '--aceitar "TÍTULO=vendedor"',
        ),  # o título vem de fora e não vai para um comando pronto
    ):
        arquivo = pasta / "outro.csv"
        arquivo.write_text(texto.replace("Representante da venda", titulo, 1), encoding="utf-8")
        codigo, saida = rodar(capsys, "mapear", arquivo, "-c", "vendas")
        assert (codigo, "Nada a mapear" in saida, esperado in saida) == (0, True, True), saida


def test_mapear_recusa_par_que_nao_existe(pasta, samples, capsys):
    arquivo = samples / "estrutura_quebrada.csv"
    for par in ("dt_venda", "nao_tem=cnpj", "dt_venda=nao_tem"):
        assert rodar(capsys, "mapear", arquivo, "-c", "vendas", "--aceitar", par)[0] == 3


def test_fechar_e_alerta_pela_linha_de_comando(pasta, samples, capsys):
    rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    codigo, texto = rodar(capsys, "fechar", "vendas", "2026-10")
    assert (codigo, "2026-10 fechado" in texto) == (0, True)
    assert rodar(capsys, "fechar", "vendas", "2026-10")[0] == 3
    codigo, texto = rodar(capsys, "load", samples / "reenvio_alterado.csv", "-c", "vendas")
    assert (codigo, "ALERTA: 2026-10" in texto, "ALERTA: 2026-12" in texto) == (0, True, False)


def test_comparar_pela_linha_de_comando(pasta, samples, capsys):
    for nome in ("limpo.csv", "reenvio_alterado.csv"):
        rodar(capsys, "load", samples / nome, "-c", "vendas")
    codigo, texto = rodar(capsys, "comparar", "1", "2")
    assert (codigo, "não explicado: R$ 0,00" in texto) == (0, True)
    assert (pasta / "data" / "devolutivas" / "comparacao_1_2.html").exists()
    codigo, texto = rodar(capsys, "comparar", "1", "--total", "1.000,00")
    assert (codigo, "Hipóteses" in texto or "hipótese" in texto) == (0, True)
    assert rodar(capsys, "comparar", "1")[0] == 3
    assert rodar(capsys, "comparar", "1", "2", "--total", "1,00")[0] == 3
    assert rodar(capsys, "comparar", "1", "--total", "mil")[0] == 3
    assert rodar(capsys, "comparar", "1", "99")[0] == 3
    assert rodar(capsys, "comparar", "1", "9" * 30)[0] == 3


def test_chaves_pela_linha_de_comando(pasta, samples, capsys, monkeypatch):
    rodar(capsys, "load", samples / "clientes.csv", "-c", "clientes")
    codigo, texto = rodar(capsys, "chaves", "sugerir", "clientes")
    assert (codigo, "unidos por CNPJ idêntico" in texto) == (0, True)
    respostas = iter(["u", "n", "p", "s"])
    monkeypatch.setattr("typer.prompt", lambda *a, **k: next(respostas) or k["default"])
    codigo, texto = rodar(capsys, "chaves", "revisar", "clientes")
    assert (codigo, "1 unida, 1 recusada" in texto) == (0, True)
    codigo, texto = rodar(capsys, "chaves", "decisoes", "clientes")
    ultima = texto.splitlines()[0].split()[1]
    assert rodar(capsys, "chaves", "desfazer", "clientes", ultima)[0] == 0
    assert rodar(capsys, "chaves", "desfazer", "clientes", ultima)[0] == 3
    codigo, texto = rodar(capsys, "chaves", "decisoes", "clientes")
    separacoes = [x for x in texto.splitlines() if x.startswith("separação")]
    assert {x.rsplit(" | ", 1)[1] for x in separacoes} == {"recusa", "união desfeita"}
    for separacao in (x.split()[1] for x in separacoes):
        assert rodar(capsys, "chaves", "reabrir", "clientes", separacao)[0] == 0
        assert rodar(capsys, "chaves", "reabrir", "clientes", separacao)[0] == 3
    assert rodar(capsys, "chaves", "sugerir", "vendas")[0] == 3


def test_serve_desvia_de_porta_ocupada_e_mostra_o_endereco(pasta, capsys, monkeypatch):
    import socket

    abertas = []
    monkeypatch.setattr("uvicorn.run", lambda app, **k: abertas.append(k["port"]))
    monkeypatch.setattr("portaria.cli._porta_livre", lambda p: p != 8000)
    codigo, texto = rodar(capsys, "serve")
    assert (codigo, abertas) == (0, [8001])
    assert "http://127.0.0.1:8001" in texto
    monkeypatch.undo()
    with socket.socket() as ocupada:
        ocupada.bind(("127.0.0.1", 0))
        ocupada.listen()
        codigo, texto = rodar(capsys, "serve", "--porta", ocupada.getsockname()[1])
    assert (codigo, "já está em uso" in texto) == (3, True)


def test_falta_no_reenvio_pela_linha_de_comando(pasta, samples, capsys):
    rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    codigo, texto = rodar(capsys, "load", samples / "reenvio_com_falta.csv", "-c", "vendas")
    assert (codigo, "FALTOU em 2026-10: 3 linhas" in texto, "ausentes 2 --retirar" in texto) == (
        0,
        True,
        True,
    )
    codigo, texto = rodar(capsys, "ausentes", "2", "--retirar")
    assert (codigo, "3 retiradas do total" in texto) == (0, True)
    assert "tudo certo" in (pasta / "data/devolutivas/lote_00002.txt").read_text(encoding="utf-8")
    assert "3 confirmadas no total" in rodar(capsys, "ausentes", "2", "--devolver")[1]
    codigo, texto = rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    assert (codigo, "--de-novo" in texto) == (0, True)
    assert "lote 3" in rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas", "--de-novo")[1]
    codigo, texto = rodar(capsys, "ausentes", "2", "--retirar")
    assert (codigo, "já voltou em outro envio" in texto) == (3, True)
    assert "voltou no lote 3" in rodar(capsys, "ausentes", "2")[1]
    assert "Nenhuma linha faltou" in rodar(capsys, "ausentes", "1")[1]
    assert rodar(capsys, "ausentes", "1", "--retirar")[0] == 3
    assert rodar(capsys, "ausentes", "2", "--retirar", "--devolver")[0] == 3


def test_escolher_pelo_numero_da_lista(pasta, samples, capsys):
    rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    rodar(capsys, "load", samples / "reenvio_com_falta.csv", "-c", "vendas")
    texto = rodar(capsys, "ausentes", "2")[1]
    assert "  2. 000176 / 2 | " in texto and "--retirar --item 1" in texto
    codigo, texto = rodar(capsys, "ausentes", "2", "--retirar", "--item", "2")
    assert (codigo, "1 retirada do total." in texto) == (0, True)
    assert [x.rsplit(" | ")[-1] for x in texto.splitlines() if x.startswith("  ")] == [
        "no total",
        "retirada",
        "no total",
    ]
    assert (
        "2 confirmadas no total."
        in rodar(capsys, "ausentes", "2", "--devolver", "--item", "1", "--item", "3")[1]
    )
    for errado in (("--retirar", "--item", "4"), ("--item", "1"), ("--retirar", "--item", "0")):
        assert rodar(capsys, "ausentes", "2", *errado)[0] == 3


def test_retirar_de_mes_fechado_mostra_o_alerta_na_tela(pasta, samples, capsys):
    rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    rodar(capsys, "fechar", "vendas", "2026-10")
    rodar(capsys, "load", samples / "reenvio_com_falta.csv", "-c", "vendas")
    assert "ALERTA: 2026-10 estava fechado" in rodar(capsys, "ausentes", "2", "--retirar")[1]
    assert "ALERTA" not in rodar(capsys, "ausentes", "2", "--devolver")[1]


def test_de_novo_que_nao_muda_nada_explica(pasta, samples, capsys):
    rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    codigo, texto = rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas", "--de-novo")
    assert (codigo, "aumente a versao" in texto) == (0, True)


def test_contrato_que_mudaria_o_total_sai_com_3(pasta, samples, capsys):
    rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    contrato = pasta / "contracts" / "vendas.yaml"
    texto = contrato.read_text(encoding="utf-8")
    contrato.write_text(
        texto.replace("chave: [pedido_id, item]", "chave: [pedido_id, item, cnpj]"), encoding="utf-8"
    )
    codigo, texto = rodar(capsys, "load", samples / "reenvio_alterado.csv", "-c", "vendas")
    assert (codigo, "A chave do contrato mudou" in texto, "Nada foi gravado" in texto) == (3, True, True)


def test_init_com_duas_abas_diz_como_escolher(pasta, capsys):
    from openpyxl import Workbook

    livro = Workbook()
    livro.active.title = "Vendas"
    livro.active.append(["id", "x"])
    livro.active.append(["1", "a"])
    livro.create_sheet("Metas").append(["id", "meta"])
    livro.save(pasta / "duas.xlsx")
    codigo, texto = rodar(capsys, "init", pasta / "duas.xlsx")
    assert (codigo, '--aba "Vendas"' in texto) == (3, True)
    assert rodar(capsys, "init", pasta / "duas.xlsx", "--aba", "Vendas")[0] == 0


def test_falha_inesperada_sai_com_4_e_nunca_com_1(pasta, samples, capsys, monkeypatch):
    """1 quer dizer "aceito em parte": uma automação seguiria em frente sem nada gravado."""

    def quebra(*a, **k):
        raise RuntimeError("não era para acontecer")

    monkeypatch.setattr("portaria.servico.receber", quebra)
    codigo, texto = rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    assert (codigo, "Erro inesperado (RuntimeError)" in texto, "Traceback" in texto) == (4, True, False)


def test_banco_ocupado_ou_que_nao_e_banco_sai_com_3(pasta, samples, capsys, monkeypatch):
    import sqlite3

    rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    conectar = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: conectar(*a, **(k | {"timeout": 0})))
    outro = conectar(pasta / "teste.db", isolation_level=None)
    outro.execute("BEGIN IMMEDIATE")
    codigo, texto = rodar(capsys, "load", samples / "reenvio_alterado.csv", "-c", "vendas")
    assert (codigo, "ocupado" in texto) == (3, True)
    outro.close()
    (pasta / "teste.db").write_bytes(b"isto nao e um banco de dados" * 50)
    codigo, texto = rodar(capsys, "load", samples / "limpo.csv", "-c", "vendas")
    assert (codigo, "não é um banco da Portaria" in texto) == (3, True)
