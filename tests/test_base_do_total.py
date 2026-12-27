"""Chave, valor e período definem o total. Mudá-los com dados já gravados não pode mexer nele em silêncio."""

from pathlib import Path

import pytest

from portaria.core.banco import Banco, ErroBanco
from portaria.core.carga import ContratoMudou, historico
from portaria.core.contrato import ler_texto
from portaria.core.validacao import validar_conteudo
from portaria.servico import receber
from tests.test_carga import CABECALHO, linha
from tests.test_contrato_mudou import VENDAS, variante

RAIZ = Path(__file__).parent.parent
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


# --- a regra em uso fica guardada, e a comparação é linha por linha ---

DUAS = (
    "  vendedor:   {",
    "  liquido: { tipo: dinheiro_br }\n  emissao: { tipo: data, formato: DD/MM/AAAA }\n  vendedor:   {",
)
CAB_DUAS = "pedido_id;item;cnpj;data_venda;valor;liquido;emissao;vendedor\n"


def dupla(pedido, valor="10,00", liquido="9,00", emissao="06/11/2026"):
    return f"{pedido};1;{CNPJ};05/11/2026;{valor};{liquido};{emissao};Ana\n"


@pytest.mark.parametrize("com_base", [True, False], ids=["v18", "banco ate a v17"])
@pytest.mark.parametrize(
    ("troca", "motivo"),
    [
        (("valor: valor", "valor: liquido"), "valor"),
        (("coluna: data_venda", "coluna: emissao"), "período"),
        (("periodo: { coluna: data_venda }\n", ""), "período"),
        (
            (VENDAS[VENDAS.index("conciliacao:") : VENDAS.index("\n", VENDAS.index("conciliacao:")) + 1], ""),
            "valor",
        ),
    ],
    ids=["outro valor", "outro periodo", "sem periodo", "sem valor"],
)
def test_coluna_ja_preenchida_tambem_muda_o_total(banco, enviar, troca, motivo, com_base):
    """As duas colunas cheias: antes da v1.8 só a coluna vazia era percebida."""
    enviar(CAB_DUAS + dupla("1", emissao="06/12/2026") + dupla("2"), variante(DUAS, SEM_CORTINA))
    if not com_base:
        banco.executar("DELETE FROM base_total")
    with pytest.raises(ContratoMudou, match=f"coluna de {motivo}"):
        enviar(CAB_DUAS + dupla("3"), variante(DUAS, troca, SEM_CORTINA))
    assert total(banco) == (2, 2000)


def test_troca_que_nao_muda_nenhuma_linha_valendo_e_aceita(banco, enviar):
    """Tudo foi reenviado com a coluna nova, com o mesmo valor e no mesmo mês: o lote antigo já não conta."""
    enviar(CABECALHO + linha("1") + linha("2"))
    enviar(CAB_DUAS + dupla("1", liquido="10,00") + dupla("2", liquido="10,00"), variante(DUAS))
    novo = variante(DUAS, ("valor: valor", "valor: liquido"), ("coluna: data_venda", "coluna: emissao"))
    enviar(CAB_DUAS + dupla("3"), novo)
    assert total(banco) == (3, 3000)


def test_valor_trocado_antes_da_v17_continua_funcionando(banco, enviar):
    """O contrato que funcionava ontem é a regra em uso, mesmo que os lotes mais velhos sejam de outra."""
    enviar(CABECALHO + linha("1"))
    enviar(CAB_DUAS + dupla("2"), variante(DUAS))
    lote = banco.consultar("SELECT MAX(id) AS id FROM lote")[0]["id"]
    banco.executar(
        "UPDATE registro_lote SET valor = 900 WHERE lote_id = ? AND metrica = 'soma_centavos' AND grupo = ''",
        (lote,),
    )
    banco.executar("DELETE FROM base_total")
    trocado = variante(DUAS, ("valor: valor", "valor: liquido"))
    enviar(CAB_DUAS + dupla("3"), trocado)
    with pytest.raises(ContratoMudou):
        enviar(CAB_DUAS + dupla("4"), variante(DUAS))


@pytest.mark.parametrize("com_base", [True, False], ids=["v18", "banco ate a v17"])
def test_texto_que_vira_data_e_recusado(banco, enviar, com_base):
    """No PostgreSQL, 05/10/2026 virava 10 de maio."""
    texto = variante(
        ('data_venda: { tipo: data, formato: "DD/MM/AAAA",', "data_venda: { tipo: texto,"),
        ("periodo: { coluna: data_venda }\n", ""),
        SEM_CORTINA,
    )
    enviar(CABECALHO + linha("1"), texto)
    if not com_base:
        banco.executar("DELETE FROM base_total")
    with pytest.raises(ContratoMudou, match="'data_venda' era do tipo texto e agora é data"):
        enviar(CABECALHO + linha("2"))


def test_tipo_da_chave_que_vira_texto_e_recusado(banco, enviar):
    enviar(CABECALHO + linha("1"))
    with pytest.raises(ContratoMudou, match="'cnpj' era do tipo cnpj e agora é texto"):
        enviar(
            CABECALHO + linha("2"),
            variante(("cnpj:       { tipo: cnpj,", "cnpj: { tipo: texto,"), SEM_CORTINA),
        )


def como_se_a_chave_tivesse_mudado(banco):
    """Até a v1.6 dava para pôr a loja na chave com dados gravados."""
    dados = "dados_vendas_mensais"
    banco.executar(f'ALTER TABLE "{dados}" ADD COLUMN loja TEXT')
    por = '"pedido_id", "item", "loja"'
    antiga = (
        f'SELECT d.* FROM "{dados}" d JOIN (SELECT {por}, MAX(_lote_id) AS ultimo FROM "{dados}" GROUP BY {por}) u '
        'ON u."pedido_id" = d."pedido_id" AND u."item" = d."item" AND u."loja" = d."loja" AND d._lote_id = u.ultimo'
    )
    banco.executar('DROP VIEW "atual_vendas_mensais"')
    banco.executar(f'CREATE VIEW "atual_vendas_mensais" AS {antiga}')
    banco.executar("UPDATE visao SET definicao = ?", (antiga,))
    banco.executar("DELETE FROM base_total")


def test_chave_trocada_ate_a_v16_avisa_e_pode_voltar(banco, enviar):
    enviar(CABECALHO + linha("1") + linha("2"))
    contrato, arquivo, _ = MUDANCAS["coluna nova na chave"]
    como_se_a_chave_tivesse_mudado(banco)
    d = enviar(arquivo, contrato).devolutiva
    assert "2 linhas antigas estão fora do total" in d.internos[0]["mensagem"]
    assert total(banco) == (1, 1000)
    d = enviar(CABECALHO + linha("3")).devolutiva  # volta à chave original
    assert "2 linhas de envios antigos voltaram" in d.internos[0]["mensagem"]
    assert total(banco) == (4, 4000)


def test_fechar_e_decidir_tambem_conferem_o_contrato(banco, enviar):
    from portaria.cartorio.ausencias import decidir
    from portaria.cartorio.registro import fechar

    enviar(CAB_DUAS + dupla("1") + dupla("2"), variante(DUAS))
    enviar(CAB_DUAS + dupla("1", "11,00"), variante(DUAS))
    trocado = variante(DUAS, ("valor: valor", "valor: liquido"))
    with pytest.raises(ContratoMudou):
        fechar(banco, trocado, "2026-11")
    with pytest.raises(ContratoMudou):
        decidir(banco, trocado, 2, retirar=True)


def test_visao_recriada_devolve_acesso_por_coluna_repasse_e_comentario(pg, enviar):
    enviar(CABECALHO + linha("1"), variante(LOJA))
    v = "atual_vendas_mensais"
    pg.executar(f"GRANT SELECT ON {v} TO pg_monitor WITH GRANT OPTION")
    pg.executar(f"GRANT SELECT (valor, loja) ON {v} TO pg_read_all_stats")
    pg._con.execute(f"COMMENT ON VIEW {v} IS 'total ''certo'' 100%'")
    pg._con.execute(f"COMMENT ON COLUMN {v}.valor IS 'em reais?'")
    enviar(CABECALHO + linha("2"))
    x = pg.consultar(
        f"SELECT has_table_privilege('pg_monitor', '{v}', 'SELECT WITH GRANT OPTION') AS repassa, "
        f"has_column_privilege('pg_read_all_stats', '{v}', 'valor', 'SELECT') AS coluna, "
        f"has_table_privilege('pg_read_all_stats', '{v}', 'SELECT') AS tudo, obj_description('{v}'::regclass) AS nota, "
        f"col_description('{v}'::regclass, (SELECT attnum FROM pg_attribute WHERE attrelid = '{v}'::regclass "
        "AND attname = 'valor')) AS nota_coluna"
    )[0]
    assert x == {
        "repassa": True,
        "coluna": True,
        "tudo": False,
        "nota": "total 'certo' 100%",
        "nota_coluna": "em reais?",
    }


# --- achados da conferência da v1.8 ---


def test_banco_antigo_recusa_a_coluna_que_so_o_ultimo_lote_aceita(banco, enviar):
    """Novembro tem os dois valores iguais, então não prova nada. Outubro prova que a regra era 'valor'."""
    enviar(CAB_DUAS + dupla("1", "100,00", "90,00"), variante(DUAS))
    enviar(CAB_DUAS + dupla("2", "10,00", "10,00"), variante(DUAS))
    banco.executar("DELETE FROM base_total")
    with pytest.raises(ContratoMudou, match="Todos os lotes gravados batem com 'data_venda' e 'valor'"):
        enviar(CAB_DUAS + dupla("3"), variante(DUAS, ("valor: valor", "valor: liquido")))
    enviar(CAB_DUAS + dupla("3"), variante(DUAS))
    assert total(banco) == (3, 12000)


def test_reparo_da_chave_nao_aceita_qualquer_coluna_cheia(banco, enviar):
    enviar(CABECALHO + linha("1") + linha("2"))
    como_se_a_chave_tivesse_mudado(banco)
    with pytest.raises(ContratoMudou, match="A chave do contrato mudou"):
        enviar(
            CABECALHO + linha("5", "77,00"),
            variante(("chave: [pedido_id, item]", "chave: [valor]"), SEM_CORTINA),
        )


def test_linha_antiga_fora_do_total_conta_uma_vez_por_venda(banco, enviar):
    enviar(CABECALHO + linha("1") + linha("2"))
    enviar(CABECALHO + linha("1", "11,00") + linha("2"))
    como_se_a_chave_tivesse_mudado(banco)
    contrato, arquivo, _ = MUDANCAS["coluna nova na chave"]
    d = enviar(arquivo, contrato).devolutiva
    assert "2 linhas antigas estão fora do total" in d.internos[0]["mensagem"]


def test_saida_sugerida_para_o_tipo_da_chave_e_so_outro_contrato(banco, enviar):
    enviar(CABECALHO + linha("1"))
    with pytest.raises(ContratoMudou) as erro:
        enviar(
            CABECALHO + linha("2"),
            variante(("pedido_id:  { tipo: texto,", "pedido_id: { tipo: inteiro,"), SEM_CORTINA),
        )
    assert "Dê outro nome ao contrato" in str(erro.value) and "à coluna" not in str(erro.value)


def test_periodo_novo_nao_traz_de_volta_parcela_ja_trocada(banco, enviar):
    texto = (RAIZ / "contracts/comissoes.yaml").read_text(encoding="utf-8")
    texto = texto.replace(
        "  centro:     { tipo: texto }",
        '  centro:     { tipo: texto }\n  vence: { tipo: data, formato: "DD/MM/AAAA" }',
    )
    assert "vence" in texto
    antes, depois = ler_texto(texto), ler_texto(texto.replace("coluna: pago_em", "coluna: vence"))
    cab = "recibo;cpf;pago_em;comissao;situacao;observacao;centro;vence\n"

    def parcela(recibo, valor, pago, vence):
        return f"{recibo};111.444.777-35;{pago};{valor};paga;;;{vence}\n"

    enviar(cab + parcela("R1", "1.000,00", "05/10/2026", "05/11/2026"), antes)
    enviar(cab + parcela("R1", "900,00", "05/10/2026", "05/10/2026"), antes)
    with pytest.raises(ContratoMudou, match="já trocou voltariam ao total"):
        enviar(cab + parcela("R5", "1,00", "05/12/2026", "05/12/2026"), depois)
