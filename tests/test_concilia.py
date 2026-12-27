"""Fase 6: a diferença entre duas entregas, explicada até o último centavo."""

from collections import Counter

import pytest
from hypothesis import given
from hypothesis import strategies as st

from portaria.concilia import cascata
from portaria.concilia.cascata import CATEGORIAS, ErroConciliacao, classificar, comparar, comparar_total
from portaria.core import devolutiva
from portaria.core.contrato import Contrato, ErroContrato, ler_texto
from portaria.core.validacao import validar_arquivo, validar_conteudo
from portaria.servico import receber
from tests.test_carga import CABECALHO, linha, lote

LINHAS = st.lists(
    st.tuples(
        st.sampled_from([("1", 1), ("1", 2), ("2", 1), ("3", 1), ("4", 1)]),
        st.integers(-10_000_000, 10_000_000),
        st.sampled_from(["2026-10", "2026-11"]),
    ),
    max_size=14,
)


@given(LINHAS, LINHAS, st.sampled_from([None, "2026-10", "2026-12"]))
def test_residuo_e_sempre_zero(a, b, janela):
    passos = classificar(a, b, janela)
    total = lambda linhas: sum(v for _, v, mes in linhas if janela in (None, mes))  # noqa: E731
    assert list(passos) == list(CATEGORIAS)
    assert sum(p.valor for p in passos.values()) == total(b) - total(a)
    assert passos["entrou"].valor == sum(
        v for c, v, m in b if c not in {k for k, *_ in a} and janela in (None, m)
    )


@given(LINHAS)
def test_lote_igual_a_si_mesmo_nao_tem_diferenca(a):
    assert all(p.valor == 0 and p.chaves == 0 for p in classificar(a, list(reversed(a))).values())


@pytest.mark.parametrize(
    ("a", "b", "janela", "esperado"),
    [
        ([("k", 500, "10")], [], None, {"saiu": -500}),
        ([], [("k", 500, "10")], None, {"entrou": 500}),
        ([("k", 500, "10")], [("k", 500, "10")] * 2, None, {"duplicidade": 500}),
        ([("k", 500, "10")] * 3, [("k", 500, "10")], None, {"duplicidade": -1000}),
        ([("k", 500, "10")], [("k", 450, "10")], None, {"valor alterado": -50}),
        ([("k", 500, "10")], [("k", 500, "10"), ("k", 1, "10")], None, {"valor alterado": 1}),
        ([("k", 500, "10")], [("k", 500, "11")], None, {}),
        ([("k", 500, "10")], [("k", 500, "11")], "10", {"fora do mês comparado": -500}),
        (
            [("k", 500, "10")],
            [("k", 450, "11")],
            "10",
            {"valor alterado": -50, "fora do mês comparado": -450},
        ),
        ([("k", 500, "11")], [("k", 900, "11")], "10", {}),
    ],
)
def test_cada_categoria(a, b, janela, esperado):
    achado = {nome: p.valor for nome, p in classificar(a, b, janela).items() if p.valor}
    assert achado == esperado


@pytest.fixture
def enviar(banco, vendas):
    def _enviar(*linhas, contrato=vendas):
        r = validar_conteudo((CABECALHO + "".join(linhas)).encode(), "a.csv", contrato)
        return receber(banco, r).carga.lote_id

    return _enviar


def test_comparar_lotes_da_amostra_bate_com_o_gabarito(banco, vendas, samples, gabarito):
    a = receber(banco, validar_arquivo(samples / "limpo.csv", vendas)).carga.lote_id
    b = receber(banco, validar_arquivo(samples / "reenvio_alterado.csv", vendas)).carga.lote_id
    c = comparar(banco, vendas, a, b)
    alteracoes = gabarito["reenvio_alterado.csv"]["alteracoes"]
    esperado = sum(m["depois"] - m["antes"] for m in alteracoes)
    assert (c.diferenca, c.passos["valor alterado"].valor, c.nao_explicado) == (esperado, esperado, 0)
    assert {d.chave for d in c.detalhes} == {f"{m['pedido_id']} / {m['item']}" for m in alteracoes}
    so_outubro = comparar(banco, vendas, a, b, "2026-10")
    assert so_outubro.diferenca == next(
        m["depois"] - m["antes"] for m in alteracoes if m["periodo"] == "2026-10"
    )


def test_cascata_completa_com_centavos_no_banco(banco, vendas, enviar):
    politica = vendas.politica.model_copy(update={"chave_repetida": "avisar"})
    c = vendas.model_copy(update={"politica": politica})
    a = enviar(linha("1", "0,01"), linha("2", "10,10"), linha("3", "33,33"), linha("4", "5,55"), contrato=c)
    b = enviar(
        linha("2", "10,10"), linha("2", "10,10"), linha("3", "33,34"), linha("4", "5,55", "01/12/2026"),
        linha("5", "1.000.000,07"), contrato=c,
    )  # fmt: skip
    r = comparar(banco, c, a, b, "2026-11")
    assert {n: p.valor for n, p in r.passos.items()} == {
        "saiu": -1,
        "entrou": 100_000_007,
        "em quarentena": 0,
        "duplicidade": 1010,
        "valor alterado": 1,
        "fora do mês comparado": -555,
    }
    assert r.nao_explicado == 0
    assert r.total_b - r.total_a == r.diferenca == 100_000_462


def test_sobra_aparece_como_nao_explicada(banco, vendas, enviar, monkeypatch):
    a, b = enviar(linha("1", "10,00")), enviar(linha("1", "12,00"))
    original = cascata._total
    monkeypatch.setattr(cascata, "_total", lambda *args: original(*args) + (7 if args[2] == b else 0))
    c = comparar(banco, vendas, a, b)
    assert c.nao_explicado == 7
    assert "Não explicado" in devolutiva.ambiente(html=True).get_template("conciliacao.html.j2").render(c=c)
    assert "não explicado: +R$ 0,07" in cascata.texto(c)


def test_pedidos_sem_sentido_sao_recusados(banco, vendas, enviar, samples):
    a = enviar(linha("1"))
    rejeitado = receber(banco, validar_arquivo(samples / "estrutura_quebrada.csv", vendas)).carga.lote_id
    with pytest.raises(ErroConciliacao, match="Lote 99"):
        comparar(banco, vendas, a, 99)
    with pytest.raises(ErroConciliacao, match="recusado"):
        comparar(banco, vendas, a, rejeitado)
    outro = Contrato.model_validate(vendas.model_dump() | {"contrato": "outro"})
    with pytest.raises(ErroConciliacao, match="contrato"):
        comparar(banco, outro, a, a)
    with pytest.raises(ErroConciliacao, match="AAAA-MM"):
        comparar(banco, vendas, a, a, "novembro")


def test_total_informado_mostra_so_a_diferenca_e_hipoteses(banco, vendas, enviar):
    lote = enviar(
        *(linha(str(i), "10,00") for i in range(30)), linha("90", "7,77"), linha("91", "3,21", "31/02/2026")
    )
    r = comparar_total(banco, vendas, lote, 30777 + 321)
    assert (r.total_lote, r.diferenca) == (30777, 321)
    assert any("quarentena" in h for h in r.hipoteses)
    texto = cascata.texto_total(r)
    assert "Hipóteses, não conclusões" in texto
    r = comparar_total(banco, vendas, lote, 30000)
    assert any("linha 32" in h for h in r.hipoteses)
    assert comparar_total(banco, vendas, lote, 30777).hipoteses == []
    assert (
        "nenhuma hipótese simples" in cascata.texto_total(comparar_total(banco, vendas, lote, 30778)).lower()
    )


def test_contagem_de_chaves_por_categoria():
    a = [(str(i), 100, "10") for i in range(5)]
    b = [(str(i), 100 if i < 3 else 200, "10") for i in range(5)]
    passos = classificar(a, b)
    assert Counter({n: p.chaves for n, p in passos.items() if p.chaves}) == {"valor alterado": 2}


def test_linha_em_quarentena_nao_e_dada_como_ausente(banco, vendas):
    folga = vendas.model_copy(
        update={"politica": vendas.politica.model_copy(update={"max_quarentena_pct": 100})}
    )
    ruim = linha("2", "77,00", data="31/02/2026")
    receber(banco, lote(folga, linha("1"), linha("2", "77,00")))
    receber(banco, lote(folga, linha("1"), ruim))
    receber(banco, lote(folga, linha("1"), ruim, linha("9", "5,00", data="99/99/2026")))
    ida, volta = comparar(banco, folga, 1, 2), comparar(banco, folga, 2, 1)
    assert (ida.passos["em quarentena"].valor, ida.passos["saiu"].chaves) == (-7700, 0)
    assert (volta.passos["em quarentena"].valor, volta.passos["entrou"].chaves) == (7700, 0)
    assert (ida.nao_explicado, volta.nao_explicado) == (0, 0)
    assert "1 linha em quarentena (R$ 77,00)" in cascata.texto(ida)


def test_venda_de_valor_zero_que_saiu_e_contada(banco, vendas):
    receber(banco, lote(vendas, linha("1"), linha("2", "0,00")))
    receber(banco, lote(vendas, linha("1")))
    saiu = comparar(banco, vendas, 1, 2).passos["saiu"]
    assert (saiu.valor, saiu.chaves) == (0, 1)


def test_documento_na_chave_sai_mascarado(banco):
    c = ler_texto(
        "contrato: folha\nversao: 1\nremetente: rh\nchave: [cpf]\ncolunas:\n"
        "  cpf: { tipo: cpf, obrigatorio: true }\n  valor: { tipo: dinheiro_br }\n"
        "conciliacao: { valor: valor }\n"
    )
    for corpo in (b"cpf;valor\n12345678909;1,00\n11144477735;2,00\n", b"cpf;valor\n12345678909;1,00\n"):
        r = receber(banco, validar_conteudo(corpo, "a.csv", c))
    (detalhe,) = comparar(banco, c, 1, 2).detalhes
    assert detalhe.chave == "***35"
    assert [a["chave"] for a in r.devolutiva.ausentes] == ["***35"]
    with pytest.raises(ErroContrato, match="sensível"):
        ler_texto(
            "contrato: folha\nversao: 1\nremetente: rh\nchave: [cpf]\ncolunas:\n"
            "  cpf: { tipo: cpf, obrigatorio: true }\n  valor: { tipo: dinheiro_br }\n"
            "conciliacao: { valor: valor, grupos: [cpf] }\n"
        )
