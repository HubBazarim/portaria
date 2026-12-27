"""O contrato muda depois de já haver dados: recarregar, grupo novo com mês fechado, coluna ainda vazia."""

import pytest

from portaria.cartorio.registro import fechar
from portaria.concilia.cascata import ErroConciliacao, comparar
from portaria.core.carga import historico
from portaria.core.contrato import ErroContrato, ler_texto
from portaria.core.validacao import validar_conteudo
from portaria.servico import receber
from tests.conftest import RAIZ
from tests.test_carga import CABECALHO, linha

VENDAS = (RAIZ / "contracts" / "vendas.yaml").read_text(encoding="utf-8")
OUT, NOV = "10/10/2026", "10/11/2026"


def variante(*trocas):
    texto = VENDAS.replace("versao: 1", "versao: 2")
    for antes, depois in trocas:
        assert antes in texto
        texto = texto.replace(antes, depois)
    return ler_texto(texto)


COM_REGIAO = variante(
    ("  vendedor:   {", "  regiao: { tipo: texto }\n  vendedor:   {"),
    ("grupos: [vendedor]", "grupos: [vendedor, regiao]"),
)


@pytest.fixture
def enviar(banco, vendas):
    def _enviar(*linhas, contrato=vendas, cabecalho=CABECALHO, **k):
        return receber(
            banco, validar_conteudo((cabecalho + "".join(linhas)).encode(), "v.csv", contrato), **k
        )

    return _enviar


def test_mesmo_arquivo_entra_de_novo_se_o_contrato_mudou_e_a_pessoa_pedir(banco, enviar):
    titulo = CABECALHO.replace("vendedor", "Consultor")
    novo = variante(('["representante"]', '["representante", "Consultor"]'))
    enviar(linha("1"), linha("2"), cabecalho=titulo)
    r = enviar(linha("1"), linha("2"), cabecalho=titulo, contrato=novo)
    assert (r.carga.ja_existia, r.carga.versao_anterior) == (True, 1)  # nunca sozinho, mas avisa
    assert enviar(linha("1"), linha("2"), cabecalho=titulo).carga.versao_anterior is None
    r = enviar(linha("1"), linha("2"), cabecalho=titulo, contrato=novo, de_novo=True)
    assert (r.carga.ja_existia, r.carga.lote_id) == (False, 2)
    vendedores = banco.consultar("SELECT vendedor FROM atual_vendas_mensais")
    assert [x["vendedor"] for x in vendedores] == ["Ana", "Ana"]  # substitui, não soma em dobro
    assert enviar(
        linha("1"), linha("2"), cabecalho=titulo, contrato=novo, de_novo=True
    ).carga.ja_existia  # pedir duas vezes não repete


def test_sem_chave_o_arquivo_nao_entra_de_novo_porque_contaria_em_dobro(banco, vendas, enviar):
    avulso = vendas.model_copy(update={"contrato": "avulso", "chave": [], "cortina": None})
    enviar(linha("1"), contrato=avulso)
    r = enviar(linha("1"), contrato=avulso.model_copy(update={"versao": 2}), de_novo=True)
    assert (r.carga.ja_existia, r.carga.versao_anterior, len(historico(banco))) == (True, None, 1)


def test_grupo_novo_com_mes_fechado_nao_trava_nem_da_alerta_falso(banco, vendas, enviar):
    enviar(linha("1", data=OUT), linha("2", data=OUT))
    fechar(banco, vendas, "2026-10")
    assert enviar(linha("3", data=NOV), contrato=COM_REGIAO).alertas == []
    alertas = enviar(linha("1", "99,00", data=OUT), linha("2", data=OUT), contrato=COM_REGIAO).alertas
    assert {a["grupo"] for a in alertas} == {"", "vendedor=Ana", "regiao=(vazio)"}


def test_fechar_mes_com_grupo_que_ainda_nao_tem_dados(banco, enviar):
    enviar(linha("1", data=OUT))
    assert fechar(banco, COM_REGIAO, "2026-10")["regiao=(vazio)", "linhas"] == 1


def test_comparar_por_coluna_que_ainda_nao_tem_dados_explica(banco, enviar):
    novo = variante(
        ("  vendedor:   {", "  liquido: { tipo: dinheiro_br }\n  vendedor:   {"),
        ("conciliacao: { valor: valor", "conciliacao: { valor: liquido"),
    )
    enviar(linha("1"))
    enviar(linha("1", "2,00"))
    with pytest.raises(ErroConciliacao, match="'liquido' é nova"):
        comparar(banco, novo, 1, 2)


@pytest.mark.parametrize(
    ("trocas", "motivo"),
    [
        ([("chave: [pedido_id, item]\n", "")], "cortina precisa de chave"),
        ([("coluna_extra: avisar", "chave_repetida: avisar")], "chave_repetida"),
        ([("vendedor:   { tipo: texto,", "vendedor:   { tipo: texto, sensivel: true,")], "sensível"),
    ],
)
def test_contrato_que_deixaria_vazar_valor_individual_e_recusado(trocas, motivo):
    with pytest.raises(ErroContrato, match=motivo):
        variante(*trocas)


def test_coluna_errada_e_erro_nos_dois_bancos(banco, enviar):
    """O SQLite trata "coluna_que_nao_existe" como texto, e um erro viraria número errado."""
    enviar(linha("1"))
    with pytest.raises(Exception, match="nao_existe"):
        banco.consultar('SELECT "nao_existe" FROM atual_vendas_mensais')
