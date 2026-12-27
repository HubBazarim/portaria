"""Fase 3: carga atômica, idempotente e devolutiva."""

import csv
import io

import pytest
from hypothesis import given
from hypothesis import strategies as st

from portaria.core import carga, devolutiva
from portaria.core.banco import Banco, ErroBanco
from portaria.core.carga import carregar
from portaria.core.contrato import ler_texto
from portaria.core.validacao import validar_arquivo, validar_conteudo

CABECALHO = "pedido_id;item;cnpj;data_venda;valor;vendedor\n"


def linha(pedido="1", valor="10,00", data="05/11/2026", vendedor="Ana", item="1"):
    return f"{pedido};{item};12ABC34501DE35;{data};{valor};{vendedor}\n"


def lote(vendas, *linhas, nome="a.csv"):
    return validar_conteudo((CABECALHO + "".join(linhas)).encode(), nome, vendas)


def contar(banco, tabela):
    return banco.consultar(f"SELECT COUNT(*) AS n FROM {tabela}")[0]["n"]


def test_carregar_duas_vezes_nao_duplica(banco, samples, vendas):
    r = validar_arquivo(samples / "erros_de_linha.csv", vendas)
    primeira, segunda = carregar(banco, r), carregar(banco, r)
    assert (primeira.ja_existia, segunda.ja_existia) == (False, True)
    assert primeira.lote_id == segunda.lote_id
    assert contar(banco, "lote") == 1
    assert contar(banco, "dados_vendas_mensais") == 774
    assert contar(banco, "quarentena") == 29


def test_soma_no_banco_e_a_soma_do_arquivo_em_centavos(banco, samples, vendas):
    carregar(banco, validar_arquivo(samples / "limpo.csv", vendas))
    texto = (samples / "limpo.csv").read_text(encoding="utf-8-sig")
    valores = [
        int(x["valor"].replace(".", "").replace(",", ""))
        for x in csv.DictReader(io.StringIO(texto), delimiter=";")
    ]
    soma = banco.consultar("SELECT SUM(valor_centavos) AS s FROM dados_vendas_mensais")[0]["s"]
    assert soma == sum(valores)


@pytest.mark.parametrize("onde", ["_linhas", "_preparar_visao"])
def test_falha_no_meio_nao_deixa_carga_parcial(banco, vendas, monkeypatch, onde):
    original = getattr(carga, onde)

    def quebra(*args):
        original(*args)
        raise RuntimeError("queda de energia")

    monkeypatch.setattr(carga, onde, quebra)
    r = lote(vendas, linha("1"), linha("2"))
    with pytest.raises(RuntimeError):
        carregar(banco, r)
    assert (contar(banco, "lote"), contar(banco, "quarentena"), contar(banco, "aviso")) == (0, 0, 0)
    assert banco.colunas("dados_vendas_mensais") == {}
    monkeypatch.undo()
    assert carregar(banco, r).ja_existia is False
    assert contar(banco, "dados_vendas_mensais") == 2


def test_rejeitado_fica_registrado_sem_linhas_e_pode_ser_reenviado(banco, samples, vendas):
    r = validar_arquivo(samples / "estrutura_quebrada.csv", vendas)
    assert carregar(banco, r).status == "REJEITADO"
    assert carregar(banco, r).ja_existia is False
    assert banco.colunas("dados_vendas_mensais") == {}
    assert [x["quarentena"] for x in carga.historico(banco, "vendas_mensais")] == [50, 50]


def test_visao_atual_mostra_a_ultima_versao_de_cada_chave(banco, vendas):
    carregar(banco, lote(vendas, linha("1", "10,00"), linha("2", "20,00")))
    carregar(banco, lote(vendas, linha("2", "25,50"), linha("3", "1,00")))
    linhas = banco.consultar(
        "SELECT pedido_id, valor_centavos, valor FROM atual_vendas_mensais ORDER BY pedido_id"
    )
    assert [(x["pedido_id"], x["valor_centavos"], float(x["valor"])) for x in linhas] == [
        ("1", 1000, 10.0),
        ("2", 2550, 25.5),
        ("3", 100, 1.0),
    ]


def test_contrato_novo_ganha_coluna_e_mudanca_de_tipo_e_recusada(banco):
    modelo = "contrato: x\nversao: {v}\nremetente: r\nchave: [id]\ncolunas:\n  id: {{tipo: texto, obrigatorio: true}}\n"
    v1 = ler_texto(modelo.format(v=1))
    v2 = ler_texto(modelo.format(v=2) + "  uf: {tipo: texto}\n")
    v3 = ler_texto(modelo.format(v=3) + "  uf: {tipo: inteiro}\n")
    carregar(banco, validar_conteudo(b"id\n1\n", "a.csv", v1))
    carregar(banco, validar_conteudo(b"id;uf\n2;SP\n", "a.csv", v2))
    linhas = banco.consultar("SELECT id, uf FROM atual_x ORDER BY id")
    assert [(x["id"], x["uf"]) for x in linhas] == [("1", None), ("2", "SP")]
    with pytest.raises(ErroBanco, match="era do tipo texto e agora é inteiro"):
        carregar(banco, validar_conteudo(b"id;uf\n3;1\n", "a.csv", v3))
    assert contar(banco, "lote") == 2


def test_banco_recusa_lote_que_nao_fecha(banco):
    with pytest.raises(Exception, match=r"(?i)check"):
        banco.executar(
            "INSERT INTO lote (contrato, versao, remetente, arquivo, sha256, recebido_em, linhas_recebidas, aceitas, "
            "quarentena, status) VALUES ('x', 1, 'r', 'a', 'h', 'agora', 10, 5, 4, 'ACEITO')"
        )


def test_banco_somente_leitura_nao_grava(destino, vendas):
    with Banco(destino) as b:
        carregar(b, lote(vendas, linha()))
    with Banco(destino, somente_leitura=True) as b:
        assert contar(b, "lote") == 1
        with pytest.raises(Exception, match=r"(?i)read.?only"):
            b.executar("DELETE FROM lote")


# --- devolutiva --------------------------------------------------------------------------------


def test_devolutiva_do_banco_e_igual_a_da_validacao(banco, samples, vendas):
    for nome in ("erros_de_linha.csv", "estrutura_quebrada.csv"):
        r = validar_arquivo(samples / nome, vendas)
        antes, depois = devolutiva.de_resultado(r), devolutiva.do_banco(banco, carregar(banco, r).lote_id)
        chave = lambda o: (o["linha"] or 0, o["coluna"], o["regra"])  # noqa: E731
        for parte in ("estrutura", "erros", "avisos"):
            assert sorted(getattr(antes, parte), key=chave) == sorted(getattr(depois, parte), key=chave)
        assert (antes.status, antes.aceitas, antes.quarentena) == (
            depois.status,
            depois.aceitas,
            depois.quarentena,
        )


def test_mensagem_diz_linha_coluna_e_o_que_corrigir(samples, vendas):
    texto = devolutiva.mensagem(
        devolutiva.de_resultado(validar_arquivo(samples / "erros_de_linha.csv", vendas))
    )
    assert texto.startswith("Assunto: erros_de_linha.csv: 774 linhas aceitas, 28 para corrigir\n")
    assert 'coluna data_venda, veio "11/25/2026": A data precisa existir' in texto
    assert "Olá, time-comercial." in texto


def test_mensagem_e_sempre_a_mesma(samples, vendas):
    d = devolutiva.de_resultado(validar_arquivo(samples / "erros_de_linha.csv", vendas))
    assert devolutiva.mensagem(d) == devolutiva.mensagem(d)


def test_valor_recebido_nao_injeta_html_nem_quebra_a_mensagem(vendas):
    r = lote(
        vendas,
        linha(valor='"<script>alert(1)</script>\n\nAssunto: golpe"'),
        *(linha(str(i)) for i in range(50)),
    )
    d = devolutiva.de_resultado(r)
    assert "<script>" not in devolutiva.relatorio_html(d)
    assert "\nAssunto: golpe" not in devolutiva.mensagem(d)


@given(st.sampled_from(["=", "+", "-", "@", " =", "\t=", "\r@"]), st.text(max_size=20))
def test_csv_exportado_nunca_comeca_com_formula(prefixo, resto):
    assert devolutiva.neutralizar(prefixo + resto).startswith("'")


def test_csv_da_quarentena_neutraliza_o_valor(vendas):
    r = lote(vendas, linha(valor="=1+1"), *(linha(str(i)) for i in range(50)))
    texto = devolutiva.quarentena_csv(devolutiva.de_resultado(r))
    assert ";'=1+1;" in texto


def test_nome_do_arquivo_nunca_vira_caminho(banco, vendas, tmp_path):
    r = lote(vendas, linha(), nome="..\\..\\Windows\\mau\n.csv")
    d = devolutiva.do_banco(banco, carregar(banco, r).lote_id)
    assert d.arquivo == "mau.csv"
    arquivos = devolutiva.salvar(d, tmp_path / "saida")
    assert [a.name for a in arquivos] == ["lote_00001.txt", "lote_00001.html"]
    assert all(a.parent == tmp_path / "saida" for a in arquivos)


def test_mensagem_de_recusa_nao_diz_que_algo_entrou(samples, vendas):
    d = devolutiva.de_resultado(validar_arquivo(samples / "estrutura_quebrada.csv", vendas))
    assert "Entrou" not in devolutiva.mensagem(d)
    assert "Entrou" not in devolutiva.relatorio_html(d)


def test_banco_criado_por_versao_antiga_ganha_as_colunas_novas(destino, vendas):
    with Banco(destino) as antigo:
        antigo.executar("DROP INDEX lote_unico")
        antigo.executar("ALTER TABLE lote DROP COLUMN valor_retido")
        antigo.executar("ALTER TABLE lote DROP COLUMN repeticao")
        antigo.executar("DROP TABLE ausencia")
        antigo.executar(
            "CREATE UNIQUE INDEX lote_sem_repetir ON lote (contrato, sha256) WHERE status <> 'REJEITADO'"
        )
    with Banco(destino) as novo:
        assert carregar(novo, lote(vendas, linha("1"))).lote_id == 1
        assert carregar(novo, lote(vendas, linha("1", "2,00"))).lote_id == 2
        assert carregar(novo, lote(vendas, linha("1")), de_novo=True).lote_id == 3


def test_segunda_carga_no_meio_da_primeira_espera_e_responde_que_ja_entrou(destino, vendas):
    """No PostgreSQL, a segunda não via a primeira e terminava em erro de chave duplicada."""
    import threading

    Banco(destino).fechar()
    r, no_meio, cargas = lote(vendas, linha("1")), threading.Event(), {}

    class Demora:
        def antes(self, banco):
            no_meio.set()
            threading.Event().wait(0.5)  # tempo para a segunda chegar com a primeira ainda aberta

        def depois(self, banco, lote_id): ...

    def primeira():
        with Banco(destino) as uma:
            cargas["primeira"] = carregar(uma, r, Demora())

    with Banco(destino) as outra:  # já aberta: abrir o banco também espera, e as duas não se encontrariam
        em_paralelo = threading.Thread(target=primeira)
        em_paralelo.start()
        assert no_meio.wait(10)
        cargas["segunda"] = carregar(outra, r)
        em_paralelo.join()
    assert [(cargas[n].lote_id, cargas[n].ja_existia) for n in ("primeira", "segunda")] == [
        (1, False),
        (1, True),
    ]
