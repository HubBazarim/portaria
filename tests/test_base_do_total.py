"""Chave, valor e período definem o total. Mudá-los com dados já gravados não pode mexer nele em silêncio."""

import pytest

from portaria.core.banco import Banco, ErroBanco
from portaria.core.carga import ContratoMudou, historico
from portaria.core.validacao import validar_conteudo
from portaria.servico import receber
from tests.test_carga import CABECALHO, linha
from tests.test_contrato_mudou import VENDAS, variante

CNPJ = "12ABC34501DE35"
LOJA = ("  vendedor:   {", "  loja: { tipo: texto }\n  vendedor:   {")
LOJA_NA_CHAVE = (LOJA[0], LOJA[1].replace("texto }", "texto, obrigatorio: true }"))
SEM_CORTINA = (VENDAS[VENDAS.index("cortina:") :], "")
SEM_CHAVE = [("chave: [pedido_id, item]\n", ""), SEM_CORTINA]


def total(banco):
    x = banco.consultar("SELECT COUNT(*) AS n, SUM(valor_centavos) AS s FROM atual_vendas_mensais")[0]
    return x["n"], int(x["s"])


@pytest.fixture
def enviar(banco, vendas):
    def _enviar(texto, contrato=vendas):
        return receber(banco, validar_conteudo(texto.encode(), "v.csv", contrato))

    return _enviar


MUDANCAS = {
    "coluna nova na chave": (
        variante(("chave: [pedido_id, item]", "chave: [pedido_id, item, loja]"), LOJA_NA_CHAVE),
        f"pedido_id;item;loja;cnpj;data_venda;valor;vendedor\n9;1;X;{CNPJ};05/11/2026;10,00;Ana\n",
        "chave .* mudou: era pedido_id \\+ item e agora é pedido_id \\+ item \\+ loja",
    ),
    "coluna da chave com outro nome": (
        variante(("chave: [pedido_id, item]", "chave: [pedido, item]"), ("  pedido_id:", "  pedido:")),
        f"pedido;item;cnpj;data_venda;valor;vendedor\n9;1;{CNPJ};05/11/2026;10,00;Ana\n",
        "agora é pedido \\+ item",
    ),
    "coluna a menos na chave": (
        variante(("chave: [pedido_id, item]", "chave: [pedido_id]")),
        CABECALHO + linha("9"),
        "agora é pedido_id\\.",
    ),
    "contrato sem chave": (variante(*SEM_CHAVE), CABECALHO + linha("9"), "agora é nenhuma"),
    "outra coluna de valor": (
        variante(("  valor:", "  liquido:"), ("valor: valor", "valor: liquido"), SEM_CORTINA),
        f"pedido_id;item;cnpj;data_venda;liquido;vendedor\n9;1;{CNPJ};05/11/2026;10,00;Ana\n",
        "coluna de valor .* 'liquido'",
    ),
    "outra coluna de período": (
        variante(("  data_venda:", "  emissao:"), ("coluna: data_venda", "coluna: emissao"), SEM_CORTINA),
        f"pedido_id;item;cnpj;emissao;valor;vendedor\n9;1;{CNPJ};05/11/2026;10,00;Ana\n",
        "coluna de período .* 'emissao'",
    ),
}


@pytest.mark.parametrize("nome", MUDANCAS)
def test_mudar_o_que_define_o_total_e_recusado(banco, enviar, nome):
    contrato, arquivo, motivo = MUDANCAS[nome]
    enviar(CABECALHO + linha("1") + linha("2") + linha("3"))
    with pytest.raises(ContratoMudou, match=motivo):
        enviar(arquivo, contrato)
    assert (total(banco), len(historico(banco))) == ((3, 3000), 1)  # nada mudou e nada foi gravado
    enviar(CABECALHO + linha("4"))  # voltar ao contrato de antes resolve
    assert total(banco) == (4, 4000)


def test_chave_que_passa_a_existir_tambem_e_recusada(banco, enviar):
    enviar(CABECALHO + linha("1") + linha("2"), variante(*SEM_CHAVE))
    enviar(CABECALHO + linha("1") + linha("3"), variante(*SEM_CHAVE))
    with pytest.raises(ContratoMudou, match="era nenhuma"):
        enviar(CABECALHO + linha("4"))
    assert total(banco) == (4, 4000)


def test_coluna_de_valor_que_ja_existia_vazia_tambem_e_recusada(banco, enviar):
    """A coluna entra em uma versão e só vira o valor na seguinte: as linhas antigas continuam sem ela."""
    liquido = ("  vendedor:   {", "  liquido: { tipo: dinheiro_br }\n  vendedor:   {")
    titulo = "pedido_id;item;cnpj;data_venda;valor;liquido;vendedor\n"
    enviar(CABECALHO + linha("1"))
    enviar(f"{titulo}2;1;{CNPJ};05/11/2026;10,00;9,00;Ana\n", variante(liquido))
    with pytest.raises(ContratoMudou, match="lote 1"):
        enviar(
            f"{titulo}3;1;{CNPJ};05/11/2026;10,00;9,00;Ana\n",
            variante(liquido, ("valor: valor", "valor: liquido")),
        )


def test_mudancas_que_nao_mexem_no_total_continuam_livres(banco, enviar):
    enviar(CABECALHO + linha("1") + linha("2"))
    enviar(CABECALHO + linha("3"), variante(("chave: [pedido_id, item]", "chave: [item, pedido_id]")))
    com_loja = f"pedido_id;item;cnpj;data_venda;valor;vendedor;loja\n4;1;{CNPJ};05/11/2026;10,00;Ana;X\n"
    enviar(com_loja, variante(LOJA))
    assert total(banco) == (4, 4000)


def test_contrato_sem_nenhuma_linha_gravada_pode_mudar_a_chave(banco, enviar):
    tolerante = variante(("max_quarentena_pct: 5", "max_quarentena_pct: 100"))
    r = enviar(CABECALHO + linha("1", "dez reais"), tolerante)
    assert (r.devolutiva.status, r.devolutiva.aceitas) == ("COM_QUARENTENA", 0)
    contrato, arquivo, _ = MUDANCAS["coluna nova na chave"]
    enviar(arquivo, contrato)
    assert total(banco) == (1, 1000)
    indice = f"chave_lote_{contrato.contrato}"
    assert indice in banco.indices("dados_vendas_mensais")


def test_banco_criado_antes_da_v17_tambem_recusa(banco, enviar):
    """Até a v1.4 a visão era outra. A chave antiga sai do texto dela, que não mudou nesse trecho."""
    enviar(CABECALHO + linha("1"))
    antiga = (
        'SELECT d._lote_id FROM "dados_vendas_mensais" d JOIN (SELECT "pedido_id", "item", MAX(_lote_id) AS ultimo '
        'FROM "dados_vendas_mensais" GROUP BY "pedido_id", "item") u ON u."pedido_id" = d."pedido_id" '
        'AND u."item" = d."item" AND d._lote_id = u.ultimo'
    )
    banco.executar("UPDATE visao SET definicao = ?", (antiga,))
    contrato, arquivo, _ = MUDANCAS["coluna a menos na chave"]
    with pytest.raises(ContratoMudou):
        enviar(arquivo, contrato)
    enviar(CABECALHO + linha("2"))
    assert total(banco) == (2, 2000)


def test_indice_tem_o_lote_e_o_antigo_sai(banco, enviar):
    """Sem o lote no índice, a visão do SQLite ficava com o quadrado do tempo."""
    enviar(CABECALHO + linha("1"))
    dados = "dados_vendas_mensais"
    banco.executar('DROP INDEX "chave_lote_vendas_mensais"')
    banco.executar(f'CREATE INDEX "chave_vendas_mensais_1" ON "{dados}" ("pedido_id", "item")')
    enviar(CABECALHO + linha("2"))
    assert {i for i in banco.indices(dados) if i.startswith("chave_")} == {"chave_lote_vendas_mensais"}
    if not banco.postgres:
        colunas = banco.consultar("SELECT name FROM pragma_index_info('chave_lote_vendas_mensais')")
        assert [c["name"] for c in colunas] == ["pedido_id", "item", "_lote_id"]


def quem_le(banco):
    linhas = banco.consultar(
        "SELECT grantee FROM information_schema.role_table_grants WHERE table_schema = current_schema() "
        "AND table_name = 'atual_vendas_mensais' AND privilege_type = 'SELECT' AND grantee <> current_user"
    )
    return {x["grantee"] for x in linhas}


@pytest.fixture
def pg(banco):
    if not banco.postgres:
        pytest.skip("permissão e visão dependente são do PostgreSQL")
    return banco


def test_trocar_a_visao_mantem_permissoes_e_visoes_de_cima(pg, enviar):
    enviar(CABECALHO + linha("1"))
    pg.executar("GRANT SELECT ON atual_vendas_mensais TO pg_monitor, PUBLIC")
    pg.executar("CREATE VIEW painel AS SELECT SUM(valor) AS total FROM atual_vendas_mensais")
    pg.executar("UPDATE visao SET definicao = definicao || ' '")
    enviar(CABECALHO + linha("2"))
    # A coluna nova está no meio do contrato e entra no fim da visão.
    enviar(CABECALHO + linha("3"), variante(LOJA))
    assert int(pg.consultar("SELECT total FROM painel")[0]["total"]) == 30
    assert list(pg.colunas("atual_vendas_mensais"))[-1] == "loja"
    assert quem_le(pg) == {"pg_monitor", "PUBLIC"}


def test_coluna_que_sai_do_contrato(pg, enviar):
    enviar(CABECALHO + linha("1"), variante(LOJA))
    pg.executar("GRANT SELECT ON atual_vendas_mensais TO pg_monitor, PUBLIC")
    enviar(CABECALHO + linha("2"))
    assert "loja" not in pg.colunas("atual_vendas_mensais")
    assert quem_le(pg) == {"pg_monitor", "PUBLIC"}
    enviar(CABECALHO + linha("3"), variante(LOJA))
    pg.executar("CREATE VIEW painel AS SELECT loja FROM atual_vendas_mensais")
    with pytest.raises(ErroBanco, match="outra visão do banco usa atual_vendas_mensais"):
        enviar(CABECALHO + linha("4"))
    assert total(pg) == (3, 3000)


def test_banco_da_v16_ganha_as_colunas_novas(destino, vendas):
    def enviar(banco, *linhas):
        dados = (CABECALHO + "".join(linhas)).encode()
        return receber(banco, validar_conteudo(dados, "v.csv", vendas)).devolutiva

    with Banco(destino) as antigo:
        enviar(antigo, linha("1"), linha("2"), linha("3"))
        enviar(antigo, linha("1"), linha("3"))
        antigo.executar("ALTER TABLE ausencia DROP COLUMN voltou_em")
        antigo.executar("ALTER TABLE de_para DROP COLUMN separa")
    with Banco(destino) as novo:
        assert {"voltou_em"} <= novo.colunas("ausencia").keys()
        assert {"separa"} <= novo.colunas("de_para").keys()
        enviar(novo, linha("1"), linha("2", "20,00"), linha("3"))
        assert total(novo) == (3, 4000)
        assert novo.consultar("SELECT voltou_em FROM ausencia")[0]["voltou_em"] == 3
