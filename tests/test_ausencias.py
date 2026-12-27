"""Venda que some no reenvio: nunca em silêncio, nunca retirada sem alguém decidir, sempre reversível."""

import pytest

from portaria.cartorio.ausencias import ErroAusencia, decidir
from portaria.cartorio.registro import fechar
from portaria.core import devolutiva
from portaria.core.contrato import carregar as abrir
from portaria.core.validacao import validar_arquivo, validar_conteudo
from portaria.servico import receber, recebidos
from tests.conftest import RAIZ
from tests.test_carga import CABECALHO, linha

OUT, NOV = "10/10/2026", "10/11/2026"


@pytest.fixture
def enviar(banco, vendas):
    def _enviar(*linhas, contrato=vendas, **k):
        dados = (CABECALHO + "".join(linhas)).encode()
        return receber(banco, validar_conteudo(dados, "v.csv", contrato), **k)

    return _enviar


def total(banco):
    return {
        x["pedido_id"]: int(x["valor_centavos"])
        for x in banco.consultar(
            "SELECT pedido_id, valor_centavos FROM atual_vendas_mensais ORDER BY pedido_id"
        )
    }


def faltas(recebido):
    return {a["chave"]: a["valor"] for a in recebido.devolutiva.ausentes}


def test_falta_e_avisada_e_continua_no_total(banco, enviar):
    assert faltas(enviar(linha("1"), linha("2"), linha("3", "150,00"))) == {}
    r = enviar(linha("1"), linha("2", "11,00"))
    assert faltas(r) == {"3 / 1": 15000}
    assert total(banco) == {"1": 1000, "2": 1100, "3": 15000}
    (f,) = r.devolutiva.faltas
    assert (f.periodo, f.faltaram, f.vieram, f.valor, f.retiradas) == ("2026-11", 1, 2, 15000, 0)
    texto = devolutiva.mensagem(r.devolutiva)
    assert "2026-11: 1 linha que veio antes não está neste arquivo (R$ 150,00): 3 / 1." in texto
    assert "Continua no total até alguém confirmar" in texto
    assert "com um ponto a confirmar" in texto.splitlines()[0] and "tudo certo" not in texto


def test_retirar_e_devolver(banco, vendas, enviar):
    enviar(linha("1"), linha("2"), linha("3"))
    lote = enviar(linha("1")).carga.lote_id
    assert decidir(banco, vendas, lote, retirar=True) == 2
    assert total(banco) == {"1": 1000}
    assert "Foram retiradas do total" in devolutiva.mensagem(devolutiva.do_banco(banco, lote))
    assert banco.consultar("SELECT COUNT(*) AS n FROM dados_vendas_mensais")[0]["n"] == 4  # nada é apagado
    assert decidir(banco, vendas, lote, retirar=True) == 0
    assert decidir(banco, vendas, lote, retirar=False) == 2
    assert total(banco) == {"1": 1000, "2": 1000, "3": 1000}


def test_venda_retirada_que_volta_vale_de_novo(banco, vendas, enviar):
    enviar(linha("1"), linha("2"))
    decidir(banco, vendas, enviar(linha("1", "1,00")).carga.lote_id, retirar=True)
    enviar(linha("1"), linha("2", "9,00"), linha("3"))
    assert total(banco) == {"1": 1000, "2": 900, "3": 1000}


def test_mes_que_nao_veio_nao_e_tocado(enviar):
    enviar(linha("1", data=OUT), linha("2", data=OUT), linha("3", data=NOV))
    assert faltas(enviar(linha("4", data=NOV))) == {"3 / 1": 1000}


def test_venda_que_mudou_de_mes_nao_sumiu(enviar):
    enviar(linha("1", data=OUT), linha("2", data=OUT))
    assert faltas(enviar(linha("1", data=NOV), linha("2", "2,00", data=OUT))) == {}


def test_linha_em_quarentena_nao_conta_como_falta(enviar, vendas):
    politica = vendas.politica.model_copy(update={"max_quarentena_pct": 60})
    c = vendas.model_copy(update={"politica": politica})
    enviar(linha("1"), linha("2"), linha("3"), contrato=c)
    r = enviar(linha("1", "2,00"), linha("2", "dez reais"), contrato=c)
    assert r.devolutiva.quarentena == 1
    assert faltas(r) == {"3 / 1": 1000}


def test_arquivo_parcial_e_apontado(enviar):
    enviar(*(linha(str(i)) for i in range(10)))
    r = enviar(linha("0", "2,00"))
    assert r.devolutiva.faltas[0].parcial
    assert "Parece que o arquivo veio incompleto" in devolutiva.mensagem(r.devolutiva)


def test_decidir_por_mes(banco, vendas, enviar):
    enviar(linha("1", data=OUT), linha("2", data=OUT), linha("3", data=NOV), linha("4", data=NOV))
    lote = enviar(linha("1", "2,00", data=OUT), linha("3", "2,00", data=NOV)).carga.lote_id
    assert decidir(banco, vendas, lote, retirar=True, periodo="2026-11") == 1
    assert total(banco) == {"1": 200, "2": 1000, "3": 200}
    with pytest.raises(ErroAusencia, match="2026-07"):
        decidir(banco, vendas, lote, retirar=True, periodo="2026-07")
    with pytest.raises(ErroAusencia, match="Nenhuma linha faltou"):
        decidir(banco, vendas, 1, retirar=True)


def test_retirar_de_mes_fechado_gera_alerta_e_devolver_apaga(banco, vendas, enviar):
    enviar(linha("1"), linha("2", "5,00"))
    fechar(banco, vendas, "2026-11")
    r = enviar(linha("1"), linha("3", "1,00"))
    soma = lambda d: [(a["antes"], a["depois"]) for a in d.alertas if a["metrica"] == "soma_centavos" and not a["grupo"]]  # noqa: E731  # fmt: skip
    assert soma(r.devolutiva) == [(1500, 1600)]
    decidir(banco, vendas, r.carga.lote_id, retirar=True)
    assert soma(devolutiva.do_banco(banco, r.carga.lote_id)) == [(1500, 1100)]
    decidir(banco, vendas, r.carga.lote_id, retirar=False)
    assert soma(devolutiva.do_banco(banco, r.carga.lote_id)) == [(1500, 1600)]


def test_contrato_pode_desligar_o_aviso_e_sem_chave_nao_compara(banco, vendas, enviar):
    desligado = vendas.model_copy(
        update={"politica": vendas.politica.model_copy(update={"linha_ausente": "ignorar"})}
    )
    enviar(linha("1"), linha("2"), contrato=desligado)
    assert faltas(enviar(linha("1", "2,00"), contrato=desligado)) == {}
    sem_chave = vendas.model_copy(update={"contrato": "avulso", "chave": []})
    enviar(linha("1"), linha("2"), contrato=sem_chave)
    assert faltas(enviar(linha("1", "2,00"), contrato=sem_chave)) == {}


def test_lote_rejeitado_nao_marca_falta(enviar):
    enviar(linha("1"), linha("2"))
    r = enviar(linha("1", "dez"), linha("2", "vinte"))
    assert (r.devolutiva.status, faltas(r)) == ("REJEITADO", {})


def test_voltar_ao_arquivo_antigo(banco, enviar):
    """Enviar de novo a versão 1 depois da 2 não pode ser aceito nem recusado em silêncio."""
    v1, v2 = (linha("1"), linha("2")), (linha("1", "99,00"), linha("2"))
    enviar(*v1)
    assert enviar(*v1).carga.superadas == 0
    enviar(*v2)
    r = enviar(*v1)
    assert (r.carga.ja_existia, r.carga.lote_id, r.carga.superadas) == (True, 1, 2)
    assert total(banco)["1"] == 9900
    r = enviar(*v1, de_novo=True)
    assert (r.carga.ja_existia, r.carga.lote_id) == (False, 3)
    assert total(banco)["1"] == 1000
    assert enviar(*v1, de_novo=True).carga.ja_existia  # clicar duas vezes não duplica


def test_amostra_com_falta_bate_com_o_gabarito(banco, vendas, samples, gabarito):
    receber(banco, validar_arquivo(samples / "limpo.csv", vendas))
    r = receber(banco, validar_arquivo(samples / "reenvio_com_falta.csv", vendas))
    esperado = gabarito["reenvio_com_falta.csv"]["ausentes"]
    assert faltas(r) == {f"{a['pedido_id']} / {a['item']}": a["valor"] for a in esperado}


COMISSOES = abrir(RAIZ / "contracts" / "comissoes.yaml")


@pytest.fixture
def pagar(banco):
    def _pagar(*parcelas):
        titulo = "recibo;cpf;pago_em;comissao;situacao;observacao;centro\n"
        linhas = "".join(f"{r};12345678909;05/11/2026;{v};paga;;\n" for r, v in parcelas)
        return receber(banco, validar_conteudo((titulo + linhas).encode(), "c.csv", COMISSOES)).devolutiva

    return _pagar


def comissao(banco):
    return int(banco.consultar("SELECT SUM(comissao_centavos) AS s FROM atual_comissoes")[0]["s"])


def test_parcela_que_some_de_uma_chave_repetida_e_avisada(banco, pagar):
    """A chave veio, então não é falta. Mas uma das linhas dela saiu do total."""
    pagar(("R1", "1.000,00"), ("R1", "800,00"), ("R2", "50,00"))
    d = pagar(("R1", "1.000,00"), ("R2", "50,00"))
    assert comissao(banco) == 105_000
    assert [o["valor"] for o in d.encolheram] == ["R1"]
    assert "2 linhas no lote 1 (R$ 1.800,00) e agora veio com 1 (R$ 1.000,00)" in d.encolheram[0]["mensagem"]
    assert d.titulo == "Arquivo aceito, com ponto a confirmar"
    texto = devolutiva.mensagem(d)
    assert ("tudo certo" in texto, "Faltou alguma linha no arquivo?" in texto) == (False, True)
    assert "Vieram com menos linhas que antes" in devolutiva.relatorio_html(d)
    assert recebidos(banco)[0]["pontos"] == ["1 item com menos linhas"]
    assert pagar(("R1", "1.000,00")).encolheram == []  # o aviso é de quem mudou, não se repete


def test_parcela_a_mais_ou_em_quarentena_nao_e_parcela_a_menos(pagar):
    pagar(("R1", "1.000,00"), ("R1", "800,00"))
    assert pagar(("R1", "1.000,00"), ("R1", "700,00")).encolheram == []
    assert pagar(("R1", "1,00"), ("R1", "2,00"), ("R1", "3,00")).encolheram == []
    ruins = [(f"R{i}", "5,00") for i in range(2, 9)]
    d = pagar(("R1", "1,00"), ("R1", "2,00"), ("R1", "60.000,00"), *ruins)
    assert (d.status, d.encolheram) == ("COM_QUARENTENA", [])  # a terceira veio, e a pessoa já sabe dela


def test_amostra_sem_parcela_bate_com_o_gabarito(banco, samples, gabarito):
    receber(banco, validar_arquivo(samples / "comissoes.xlsx", COMISSOES))
    d = receber(banco, validar_arquivo(samples / "comissoes_sem_parcela.csv", COMISSOES)).devolutiva
    esperado = gabarito["comissoes_sem_parcela.csv"]["menos_linhas_na_chave"]
    assert [o["valor"] for o in d.encolheram] == [x["recibo"] for x in esperado]
    for o, x in zip(d.encolheram, esperado, strict=True):
        assert all(devolutiva.reais(x[k]) in o["mensagem"] for k in ("antes", "agora"))


def test_a_mesma_venda_faltando_em_dois_lotes_conta_uma_vez(banco, vendas, enviar):
    enviar(linha("1"), linha("2"), linha("3"))
    enviar(linha("1"), linha("3"))
    enviar(linha("1", "11,00"))
    assert decidir(banco, vendas, 3, retirar=True) == 2
    assert total(banco) == {"1": 1100}


def test_texto_diz_o_que_saiu_o_que_ficou_e_o_que_voltou(banco, vendas, enviar):
    enviar(linha("1"), linha("2"), linha("3"), linha("4"))
    enviar(linha("1"), linha("3"), linha("4"))  # falta a 2
    enviar(linha("1", "11,00"))  # faltam 2, 3 e 4
    decidir(banco, vendas, 2, retirar=True)
    falta = devolutiva.do_banco(banco, 3).faltas[0]
    assert (falta.decidida, falta.retiradas, falta.abertas) == (False, 1, 2)
    texto = devolutiva.falta_em_texto(falta)
    assert "1 foi retirada do total; 2 continuam no total" in texto
    assert "veio incompleto" in texto
    enviar(linha("1", "11,00"), linha("2"), linha("3"), linha("4"))
    d = devolutiva.do_banco(banco, 3)
    assert devolutiva.falta_em_texto(d.faltas[0]).endswith("Já voltaram em outro envio.")
    assert "Já voltaram em outro envio." in devolutiva.relatorio_html(d)
    assert recebidos(banco)[1]["pontos"] == []  # não há mais o que decidir
    with pytest.raises(ErroAusencia, match="já voltou em outro envio"):
        decidir(banco, vendas, 3, retirar=True)


def test_decisao_tardia_nao_leva_a_culpa_do_que_outro_lote_mudou(banco, vendas, enviar):
    """Lote 2 perde uma venda; lote 3 traz outra. Retirar depois só pode mostrar a venda retirada."""

    def alertas(lote):
        return [
            (a["antes"], a["depois"])
            for a in devolutiva.do_banco(banco, lote).totais_alterados
            if a["metrica"] == "soma_centavos"
        ]

    enviar(linha("1", data=OUT), linha("2", data=OUT))
    fechar(banco, vendas, "2026-10")
    enviar(linha("1", "15,00", data=OUT))
    enviar(linha("1", "15,00", data=OUT), linha("3", "500,00", data=OUT))
    decidir(banco, vendas, 2, retirar=True)
    assert (alertas(2), alertas(3)) == ([(2000, 1500)], [(2500, 52500)])
    decidir(banco, vendas, 2, retirar=False)
    assert (alertas(2), alertas(3)) == ([(2000, 2500)], [(2500, 52500)])
