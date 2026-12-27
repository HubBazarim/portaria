"""Fase 5: registro por período e grupo, fechamento e alerta de período alterado."""

import json

import pytest

from portaria.cartorio import registro
from portaria.cartorio.registro import ErroCartorio, fechar
from portaria.core import devolutiva
from portaria.core.validacao import validar_arquivo, validar_conteudo
from portaria.servico import receber
from tests.test_carga import CABECALHO, linha


@pytest.fixture
def enviar(banco, vendas):
    def _enviar(*linhas):
        return receber(banco, validar_conteudo((CABECALHO + "".join(linhas)).encode(), "a.csv", vendas))

    return _enviar


def resumo(alertas):
    return [(a["periodo"], a["grupo"], a["metrica"], a["antes"], a["depois"]) for a in alertas]


def test_registro_do_lote_guarda_contagem_e_soma_por_periodo_e_grupo(banco, enviar):
    r = enviar(linha("1", "10,00"), linha("2", "0,05", vendedor="Bia"), linha("3", "7,00", "01/12/2026"))
    linhas = banco.consultar("SELECT * FROM registro_lote WHERE lote_id = ?", (r.carga.lote_id,))
    assert {(x["periodo"], x["grupo"], x["metrica"]): x["valor"] for x in linhas} == {
        ("2026-11", "", "linhas"): 2,
        ("2026-11", "", "soma_centavos"): 1005,
        ("2026-11", "vendedor=Ana", "linhas"): 1,
        ("2026-11", "vendedor=Ana", "soma_centavos"): 1000,
        ("2026-11", "vendedor=Bia", "linhas"): 1,
        ("2026-11", "vendedor=Bia", "soma_centavos"): 5,
        ("2026-12", "", "linhas"): 1,
        ("2026-12", "", "soma_centavos"): 700,
        ("2026-12", "vendedor=Ana", "linhas"): 1,
        ("2026-12", "vendedor=Ana", "soma_centavos"): 700,
    }


def test_reenvio_da_amostra_alerta_so_o_mes_fechado(banco, vendas, samples):
    receber(banco, validar_arquivo(samples / "limpo.csv", vendas))
    fechar(banco, vendas, "2026-10")
    r = receber(banco, validar_arquivo(samples / "reenvio_alterado.csv", vendas))
    mudancas = json.loads((samples / "gabarito.json").read_text("utf-8"))["reenvio_alterado.csv"][
        "alteracoes"
    ]
    outubro = next(m for m in mudancas if m["periodo"] == "2026-10")
    assert {m["periodo"] for m in mudancas} == {"2026-10", "2026-12"}
    assert {(a["periodo"], a["grupo"], a["metrica"]) for a in r.alertas} == {
        ("2026-10", "", "soma_centavos"),
        ("2026-10", f"vendedor={outubro['vendedor']}", "soma_centavos"),
    }
    assert all(a["depois"] - a["antes"] == outubro["depois"] - outubro["antes"] for a in r.alertas)
    assert all(a["antes"] == a["fechado"] for a in r.alertas)


def test_periodo_aberto_nao_alerta(enviar):
    enviar(linha("1", "10,00"))
    assert enviar(linha("1", "99,00")).alertas == []


def test_venda_que_sai_do_mes_fechado_pela_data_tambem_alerta(banco, vendas, enviar):
    enviar(linha("1", "10,00"), linha("2", "5,00"))
    fechar(banco, vendas, "2026-11")
    r = enviar(linha("1", "10,00", "01/12/2026"))  # o arquivo novo nem cita novembro
    assert ("2026-11", "", "soma_centavos", 1500, 500) in resumo(r.alertas)
    assert ("2026-11", "", "linhas", 2, 1) in resumo(r.alertas)


def test_so_o_lote_que_mexeu_recebe_o_alerta(banco, vendas, enviar):
    enviar(linha("1", "10,00"))
    fechar(banco, vendas, "2026-11")
    assert enviar(linha("1", "12,00")).alertas
    assert enviar(linha("9", "1,00", "01/12/2026")).alertas == []
    volta = enviar(linha("1", "10,00"), linha("8", "1,00", "01/12/2026")).alertas
    assert (volta[0]["fechado"], volta[0]["antes"], volta[0]["depois"]) == (1000, 1200, 1000)


def test_vendedor_novo_em_mes_fechado_sai_de_zero(banco, vendas, enviar):
    enviar(linha("1", "10,00"))
    fechar(banco, vendas, "2026-11")
    assert ("2026-11", "vendedor=Bia", "soma_centavos", 0, 300) in resumo(
        enviar(linha("2", "3,00", vendedor="Bia")).alertas
    )


def test_fechar_confere_o_pedido(banco, vendas, enviar):
    with pytest.raises(ErroCartorio, match="Nenhuma linha"):
        fechar(banco, vendas, "2026-11")
    enviar(linha("1", "10,00"))
    with pytest.raises(ErroCartorio, match="AAAA-MM"):
        fechar(banco, vendas, "11/2026")
    with pytest.raises(ErroCartorio, match="Nenhuma linha"):
        fechar(banco, vendas, "2025-01")
    assert fechar(banco, vendas, "2026-11")["", "soma_centavos"] == 1000
    with pytest.raises(ErroCartorio, match="já está fechado"):
        fechar(banco, vendas, "2026-11")
    enviar(linha("1", "12,00"))
    assert fechar(banco, vendas, "2026-11", refazer=True)["", "soma_centavos"] == 1200
    ativos = banco.consultar("SELECT ativo FROM fechamento ORDER BY id")
    assert [bool(x["ativo"]) for x in ativos] == [False, True]  # o fechamento antigo não some


def test_falha_ao_registrar_desfaz_a_carga(banco, vendas, monkeypatch):
    def quebra(*_):
        raise RuntimeError

    monkeypatch.setattr(registro, "_registrar", quebra)
    with pytest.raises(RuntimeError):
        receber(banco, validar_conteudo((CABECALHO + linha()).encode(), "a.csv", vendas))
    assert banco.consultar("SELECT * FROM lote") == []


def test_mensagem_pergunta_se_a_mudanca_foi_intencional(banco, vendas, enviar):
    enviar(linha("1", "1.234,56"))
    fechar(banco, vendas, "2026-11")
    r = enviar(linha("1", "1.000,00"))
    texto = devolutiva.mensagem(r.devolutiva)
    assert (
        "Novembro de 2026 já estava fechado. Com este arquivo, o total passou de R$ 1.234,56 para R$ 1.000,00"
        in texto
    )
    assert "vendedor: Ana" in devolutiva.relatorio_html(r.devolutiva)


def test_troca_de_vendedor_em_mes_fechado_e_perguntada_a_quem_enviou(banco, vendas, enviar):
    enviar(linha("1"), linha("2", vendedor="Bia"))
    fechar(banco, vendas, "2026-11")
    texto = devolutiva.mensagem(enviar(linha("1", vendedor="Bia"), linha("2", vendedor="Bia")).devolutiva)
    assert "com 1 ponto a confirmar" in texto.splitlines()[0]
    assert "O total é o mesmo, mas a divisão mudou: vendedor=Ana de R$ 10,00 para R$ 0,00;" in texto


def test_fechamento_refeito_recomeca_a_conta_do_alerta(banco, vendas, enviar):
    """Sem isto, devolver a venda depois de refazer o fechamento parecia uma mudança desfeita."""
    from portaria.cartorio.ausencias import decidir

    enviar(linha("1"), linha("2", "77,00"))
    fechar(banco, vendas, "2026-11")
    enviar(linha("1", "10,00", vendedor="Bia"))
    decidir(banco, vendas, 2, retirar=True)
    fechar(banco, vendas, "2026-11", refazer=True)
    decidir(banco, vendas, 2, retirar=False)
    (a,) = [x for x in devolutiva.do_banco(banco, 2).totais_alterados if x["metrica"] == "soma_centavos"]
    assert (a["fechado"], a["antes"], a["depois"]) == (1000, 1000, 8700)


def test_alerta_sem_numero_do_fechamento_que_vale_continua_a_conta(banco, vendas, enviar):
    """Até a v1.7 o alerta não dizia de qual fechamento era. O valor fechado diz."""
    from portaria.cartorio.ausencias import decidir

    enviar(linha("1"), linha("2", "90,00"))
    fechar(banco, vendas, "2026-11")
    fechar(banco, vendas, "2026-11", refazer=True)
    enviar(linha("1"))
    decidir(banco, vendas, 2, retirar=True)
    banco.executar("UPDATE alerta SET fechamento_id = NULL")
    decidir(banco, vendas, 2, retirar=False)
    assert devolutiva.do_banco(banco, 2).alertas == []
