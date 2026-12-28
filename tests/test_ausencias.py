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
    assert (
        "1. Novembro de 2026: 1 linha que veio antes não está neste arquivo, no valor de R$ 150,00 (pedido_id / item): "
        "3 / 1. Ela foi cancelada ou faltou por engano? Até a sua resposta, ela continua no total." in texto
    )
    assert "com 1 ponto a confirmar" in texto.splitlines()[0] and "tudo certo" not in texto


def test_retirar_e_devolver(banco, vendas, enviar):
    enviar(linha("1"), linha("2"), linha("3"))
    lote = enviar(linha("1")).carga.lote_id
    assert decidir(banco, vendas, lote, retirar=True) == 2
    assert total(banco) == {"1": 1000}
    d = devolutiva.do_banco(banco, lote)
    assert d.faltas[0].situacao == "Foram retiradas do total."
    assert d.titulo == "Arquivo aceito" and "tudo certo" in devolutiva.mensagem(
        d
    )  # não há mais o que perguntar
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
    assert "Faltou mais do que veio (1): confira se este é o arquivo certo." in devolutiva.mensagem(
        r.devolutiva
    )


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
    assert (
        "recibo R1: tinha 2 linhas em novembro de 2026 no lote 1 (R$ 1.800,00) e agora veio com 1 (R$ 1.000,00)"
        in d.encolheram[0]["mensagem"]
    )
    assert d.titulo == "Arquivo aceito, com ponto a confirmar"
    texto = devolutiva.mensagem(d)
    assert ("tudo certo" in texto, "Se faltou linha, reenvie o arquivo completo." in texto) == (False, True)
    assert "Vieram com menos linhas que antes" in devolutiva.relatorio_html(d)
    assert recebidos(banco)[0]["pontos"] == ["1 item com menos linhas"]
    assert pagar(("R1", "1.000,00")).encolheram == []  # o aviso é de quem mudou, não se repete


def test_parcela_a_mais_ou_em_quarentena_nao_e_parcela_a_menos(pagar):
    pagar(("R1", "1.000,00"), ("R1", "800,00"))
    assert pagar(("R1", "1.000,00"), ("R1", "700,00")).encolheram == []
    assert pagar(("R1", "1,00"), ("R1", "2,00"), ("R1", "3,00")).encolheram == []
    ruins = [(f"R{i}", "5,00") for i in range(2, 9)]
    d = pagar(("R1", "1,00"), ("R1", "2,00"), ("R1", "60.000,00"), *ruins)
    assert (
        d.status == "COM_QUARENTENA"
    )  # a terceira veio, mas até ser corrigida o valor dela está fora do total
    assert "o resto ficou em quarentena e está fora do total" in d.encolheram[0]["mensagem"]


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


def test_dizer_que_nao_foi_cancelada_encerra_a_pergunta(banco, vendas, enviar):
    enviar(linha("1"), linha("2"))
    enviar(linha("1", "11,00"))
    assert decidir(banco, vendas, 2, retirar=False) == 1
    d = devolutiva.do_banco(banco, 2)
    assert (d.faltas[0].situacao, d.perguntas) == ("Foi confirmada e segue no total.", [])
    assert recebidos(banco)[0]["pontos"] == []
    d = enviar(linha("1", "12,00")).devolutiva  # continua faltando, mas a resposta já foi dada
    assert (d.faltas[0].mantidas, d.perguntas) == (1, [])
    assert total(banco) == {"1": 1200, "2": 1000}
    assert decidir(banco, vendas, 3, retirar=True) == 1  # dá para mudar de ideia
    assert total(banco) == {"1": 1200}


# --- parcelas em meses diferentes ---


def por_mes(banco):
    linhas = banco.consultar("SELECT pago_em, comissao_centavos AS c FROM atual_comissoes")
    soma = {}
    for x in linhas:
        soma[str(x["pago_em"])[:7]] = soma.get(str(x["pago_em"])[:7], 0) + int(x["c"])
    return soma


@pytest.fixture
def pagar_em(banco):
    def _pagar(*linhas, contrato=COMISSOES):
        texto = "recibo;cpf;pago_em;comissao;situacao;observacao;centro\n" + "".join(
            f"{r};111.444.777-35;{data};{valor};paga;;\n" for r, data, valor in linhas
        )
        return receber(banco, validar_conteudo(texto.encode(), "c.csv", contrato)).devolutiva

    return _pagar


def test_parcela_de_um_mes_nao_apaga_a_do_mes_anterior(banco, pagar_em):
    pagar_em(("R1", "05/10/2026", "1.000,00"), ("R2", "06/10/2026", "50,00"))
    d = pagar_em(("R1", "05/11/2026", "800,00"), ("R3", "06/11/2026", "70,00"))
    assert por_mes(banco) == {"2026-10": 105_000, "2026-11": 87_000}
    assert d.perguntas == []


def test_no_mesmo_mes_o_envio_novo_continua_valendo_no_lugar_do_antigo(banco, pagar_em):
    pagar_em(("R1", "05/10/2026", "1.000,00"), ("R1", "20/10/2026", "800,00"), ("R1", "05/11/2026", "10,00"))
    d = pagar_em(("R1", "05/10/2026", "900,00"))
    assert por_mes(banco) == {"2026-10": 90_000, "2026-11": 1_000}
    assert "tinha 2 linhas em outubro de 2026" in d.encolheram[0]["mensagem"]


def test_recibo_que_sai_de_um_mes_que_veio_e_perguntado(banco, pagar_em):
    pagar_em(("R1", "05/10/2026", "1.000,00"), ("R2", "06/10/2026", "50,00"))
    d = pagar_em(("R2", "06/10/2026", "50,00"), ("R1", "05/11/2026", "1.000,00"))
    assert [(f.periodo, f.abertas) for f in d.faltas] == [("2026-10", 1)]


def como_na_v17(banco):
    """A visão olhava só a chave, e não havia a regra guardada."""
    antiga = banco.consultar("SELECT definicao FROM visao")[0]["definicao"]
    mes = "COALESCE(substr({}.\"pago_em\", 1, 7), '')"
    for trecho in (
        f", {mes.format('x')} AS _mes",
        f", {mes.format('x')}",
        f" AND u._mes = {mes.format('d')}",
    ):
        assert trecho in antiga
        antiga = antiga.replace(trecho, "")
    banco.executar('DROP VIEW "atual_comissoes"')
    banco.executar(f'CREATE VIEW "atual_comissoes" AS {antiga}')
    banco.executar("UPDATE visao SET definicao = ?", (antiga,))
    banco.executar("DELETE FROM base_total")


def test_banco_da_v17_recupera_as_parcelas_que_tinham_sumido(banco, pagar_em):
    """Até a v1.7 a visão olhava só a chave. Na primeira carga as linhas voltam, e quem opera é avisado."""
    pagar_em(("R1", "05/10/2026", "1.000,00"))
    pagar_em(("R1", "05/11/2026", "800,00"))
    como_na_v17(banco)
    fechar(banco, COMISSOES, "2026-11")
    d = pagar_em(("R9", "05/12/2026", "1,00"))
    assert por_mes(banco) == {"2026-10": 100_000, "2026-11": 80_000, "2026-12": 100}
    assert "1 linha de envio antigo voltou ao total" in d.internos[0]["mensagem"]
    assert "voltaram ao total" not in devolutiva.mensagem(d)


def test_chave_repetida_em_contrato_sem_periodo(banco, pagar_em):
    """Sem mês para separar, o envio novo troca todas as linhas do recibo."""
    sem = COMISSOES.model_copy(update={"periodo": None, "cortina": None})
    pagar_em(("R1", "05/10/2026", "1.000,00"), ("R1", "05/11/2026", "800,00"), contrato=sem)
    d = pagar_em(("R1", "05/10/2026", "1.000,00"), contrato=sem)
    assert "recibo R1: tinha 2 linhas no lote 1 (R$ 1.800,00)" in d.encolheram[0]["mensagem"]
    assert comissao(banco) == 100_000


# --- achados da conferência da v1.8 ---


def test_tirar_do_total_nao_leva_a_linha_que_alguem_mandou_manter(banco, vendas, enviar):
    enviar(linha("1"), linha("X", "500,00"), linha("Y", "30,00"))
    enviar(linha("1", "10,50"), linha("Y", "30,00"))
    decidir(banco, vendas, 2, retirar=False)  # X não foi cancelada
    d = enviar(linha("1", "11,00")).devolutiva
    assert (d.faltas[0].mantidas, d.faltas[0].abertas, d.faltas[0].valor_aberto) == (1, 1, 3000)
    assert decidir(banco, vendas, 3, retirar=True) == 1
    assert total(banco) == {"1": 1100, "X": 50000}
    assert decidir(banco, vendas, 3, retirar=True) == 1  # sem nenhuma esperando, vale para a mantida
    assert total(banco) == {"1": 1100}


def test_manter_nao_devolve_a_linha_que_alguem_mandou_tirar(banco, vendas, enviar):
    enviar(linha("1"), linha("2"), linha("3"))
    enviar(linha("1", "11,00"))
    decidir(banco, vendas, 2, retirar=True)
    banco.executar("UPDATE ausencia SET retirada = 0, decidido_em = NULL WHERE linha = 3")
    assert decidir(banco, vendas, 2, retirar=False) == 1
    assert total(banco) == {"1": 1100, "2": 1000} or total(banco) == {"1": 1100, "3": 1000}


def test_parcela_com_o_mes_corrigido_e_perguntada(banco, pagar_em):
    """A data veio errada e voltou certa. Contar nos dois meses com "tudo certo" esconderia o erro."""
    pagar_em(("R1", "05/11/2026", "1.000,00"), ("R2", "05/10/2026", "50,00"))
    d = pagar_em(("R1", "05/10/2026", "1.000,00"), ("R2", "05/10/2026", "50,00"))
    assert d.titulo == "Arquivo aceito, com ponto a confirmar"
    (pergunta,) = d.perguntas
    assert "R1 agora veio em outubro de 2026. A data foi corrigida ou são duas parcelas?" in pergunta
    pagina = devolutiva.relatorio_html(d)
    assert (
        "1 linha deste mês veio agora em outro mês." in pagina and "arquivo parece incompleto" not in pagina
    )
    assert decidir(banco, COMISSOES, 2, retirar=True) == 1
    assert por_mes(banco) == {"2026-10": 105_000}


def test_parcela_com_o_mes_corrigido_na_v17_e_perguntada_ao_abrir_o_banco(banco, pagar_em):
    pagar_em(("R1", "05/11/2026", "1.000,00"), ("R2", "05/10/2026", "50,00"))
    pagar_em(("R1", "05/10/2026", "1.000,00"), ("R2", "05/10/2026", "50,00"))
    banco.executar("DELETE FROM ausencia")
    como_na_v17(banco)
    d = pagar_em(("R9", "05/12/2026", "1,00"))
    assert "R1 em 2026-11 (lote 1)" in d.internos[0]["mensagem"]
    assert "R1 agora veio em outubro de 2026" in d.perguntas[0]


def test_parcela_com_erro_em_um_mes_nao_esconde_a_que_faltou_em_outro(banco, pagar_em):
    folga = COMISSOES.model_copy(
        update={"politica": COMISSOES.politica.model_copy(update={"max_quarentena_pct": 100})}
    )
    pagar_em(("R1", "05/10/2026", "1.000,00"), ("R2", "05/10/2026", "50,00"), contrato=folga)
    d = pagar_em(("R2", "05/10/2026", "50,00"), ("R1", "05/11/2026", "erro"), contrato=folga)
    assert [(f.periodo, f.abertas) for f in d.faltas] == [("2026-10", 1)]
    pagar_em(("R3", "05/10/2026", "10,00"), ("R3", "06/10/2026", "20,00"), contrato=folga)
    d = pagar_em(("R3", "05/10/2026", "10,00"), ("R3", "05/11/2026", "erro"), contrato=folga)
    assert "A diferença já saiu do total" in d.encolheram[0]["mensagem"]
    d = pagar_em(("R2", "05/10/2026", "50,00"), ("R3", "31/02/2026", "10,00"), contrato=folga)
    assert "R3" not in [x["chave"] for x in d.ausentes]  # data ilegível: pode ser a de outubro


def test_mensagem_nao_culpa_o_arquivo_pela_decisao_de_quem_opera(banco, vendas, enviar):
    enviar(linha("1"), linha("2"))
    fechar(banco, vendas, "2026-11")
    enviar(linha("1"))
    decidir(banco, vendas, 2, retirar=True)
    (pergunta,) = devolutiva.do_banco(banco, 2).perguntas
    assert "Com este arquivo e a decisão sobre as linhas que faltaram, o total passou de" in pergunta


def test_mes_comum_de_parcelas_nao_trava_o_postgres(banco):
    """Com a tabela já contada (o PostgreSQL faz isso sozinho), o lote novo parecia ter uma linha e a carga levava 13 s."""
    titulo = "recibo;cpf;pago_em;comissao;situacao;observacao;centro\n"

    def mes(m):
        linhas = "".join(f"R{i};52998224725;05/{m}/2026;10,00;paga;;\n" for i in range(2000))
        return receber(banco, validar_conteudo((titulo + linhas).encode(), f"{m}.csv", COMISSOES))

    for m in ("06", "07", "08"):
        mes(m)
    if banco.postgres:
        for tabela in ("dados_comissoes", "registro_lote", "ausencia", "aviso", "lote"):
            banco.executar(f"ANALYZE {tabela}")
        banco.executar("SET statement_timeout = '5s'")  # com a contagem em dia, leva menos de 1 s
    assert mes("09").carga.status == "ACEITO"
    assert comissao(banco) == 4 * 2000 * 1000


# --- achados da conferência da v1.9 ---


def escolher(d, *chaves):
    return [(x["lote_origem"], x["linha"]) for x in d.ausentes if x["chave"] in chaves]


def test_cada_linha_do_mesmo_mes_pode_ter_a_sua_resposta(banco, vendas, enviar):
    enviar(linha("1"), linha("X", "500,00"), linha("Y", "30,00"), linha("Z", "7,00"))
    d = enviar(linha("1")).devolutiva
    assert decidir(banco, vendas, 2, retirar=True, linhas=escolher(d, "X / 1")) == 1
    assert total(banco) == {"1": 1000, "Y": 3000, "Z": 700}
    d = devolutiva.do_banco(banco, 2)
    assert (d.faltas[0].retiradas, d.faltas[0].abertas) == (1, 2)
    assert decidir(banco, vendas, 2, retirar=False, linhas=escolher(d, "Y / 1")) == 1
    # A escolha direta vale também para o que já estava decidido, sem mexer no resto.
    assert decidir(banco, vendas, 2, retirar=True, linhas=escolher(d, "Y / 1")) == 1
    assert decidir(banco, vendas, 2, retirar=False, linhas=escolher(d, "X / 1", "Y / 1")) == 2
    assert total(banco) == {"1": 1000, "X": 50000, "Y": 3000, "Z": 700}
    assert devolutiva.do_banco(banco, 2).faltas[0].abertas == 1


def test_escolha_vazia_ou_de_linha_alheia_nao_muda_nada(banco, vendas, enviar):
    enviar(linha("1"), linha("X", "500,00"), linha("Y", "30,00"))
    enviar(linha("1"))
    antes = total(banco)
    for linhas in ([], [(1, 2)], [(1, 3), (1, 99)], [(2, 2)]):
        with pytest.raises(ErroAusencia, match=r"Nada mudou|Nenhuma linha faltou"):
            decidir(banco, vendas, 2, retirar=True, linhas=linhas)
    with pytest.raises(ErroAusencia):
        decidir(banco, vendas, 2, retirar=True, periodo="2026-10", linhas=[(1, 3)])
    assert total(banco) == antes


def test_parcela_corrigida_e_parcela_esquecida_no_mesmo_mes(banco, pagar_em):
    pagar_em(
        ("R1", "05/11/2026", "1.000,00"),
        ("R5", "06/11/2026", "500,00"),
        ("R2", "05/10/2026", "50,00"),
        ("R9", "09/11/2026", "1,00"),
    )
    d = pagar_em(
        ("R1", "05/10/2026", "1.000,00"), ("R2", "05/10/2026", "50,00"), ("R9", "09/11/2026", "1,00")
    )
    assert ["R5" in p for p in d.perguntas] == [True, False]
    decidir(banco, COMISSOES, 2, retirar=True, linhas=escolher(d, "R1"))
    decidir(banco, COMISSOES, 2, retirar=False, linhas=escolher(d, "R5"))
    assert por_mes(banco) == {"2026-10": 105_000, "2026-11": 50_100}
    assert devolutiva.do_banco(banco, 2).perguntas == []


def test_parcela_que_veio_em_outro_mes_nao_e_dada_como_fora_do_arquivo(pagar_em):
    """O envio antigo nem tinha novembro. Quem enviou vai achar R1 no arquivo, com outra data."""
    pagar_em(("R1", "05/10/2026", "1.000,00"), ("R2", "06/10/2026", "50,00"))
    d = pagar_em(("R1", "05/11/2026", "1.000,00"), ("R2", "06/10/2026", "50,00"))
    (pergunta,) = d.perguntas
    assert "R1 agora veio em novembro de 2026. A data foi corrigida ou são duas parcelas?" in pergunta
    assert "não está neste arquivo" not in devolutiva.mensagem(d) + devolutiva.relatorio_html(d)


def test_parcela_que_ja_estava_no_outro_mes_continua_sendo_falta(pagar_em):
    pagar_em(("R1", "05/10/2026", "10,00"), ("R1", "05/11/2026", "10,00"), ("R2", "06/10/2026", "50,00"))
    d = pagar_em(("R1", "05/11/2026", "10,00"), ("R2", "06/10/2026", "50,00"))
    assert (
        "1 linha que veio antes neste mês não veio agora, no valor de R$ 10,00 (recibo): R1."
        in d.perguntas[0]
    )


def test_arquivo_que_traz_meses_anteriores_pergunta_da_data_corrigida(pagar_em):
    pagar_em(("R1", "05/10/2026", "10,00"), ("R1", "05/11/2026", "20,00"), ("R2", "05/12/2026", "1,00"))
    d = pagar_em(("R1", "05/10/2026", "10,00"), ("R1", "05/12/2026", "20,00"), ("R2", "05/12/2026", "1,00"))
    assert "R1 agora veio em dezembro de 2026" in d.perguntas[0]


def test_parcela_com_erro_em_outro_mes_diz_onde_ela_esta(pagar_em):
    folga = COMISSOES.model_copy(
        update={"politica": COMISSOES.politica.model_copy(update={"max_quarentena_pct": 100})}
    )
    pagar_em(("R1", "05/11/2026", "1.000,00"), ("R4", "05/11/2026", "4,00"), contrato=folga)
    d = pagar_em(("R1", "05/10/2026", "mil"), ("R4", "05/11/2026", "4,00"), contrato=folga)
    assert "R1 (veio em outubro de 2026, com erro)" in d.perguntas[0]
    assert "veio em outubro de 2026 com erro" in devolutiva.relatorio_html(d)


def test_segunda_parcela_de_todos_vira_um_aviso_e_nao_trinta_perguntas(banco, pagar_em):
    """Outubro trouxe um pagamento de novembro. A segunda parcela dos outros não é data corrigida."""
    pagar_em(*((f"R{i}", "05/10/2026", "100,00") for i in range(1, 31)), ("Z1", "01/11/2026", "50,00"))
    d = pagar_em(*((f"R{i}", "05/11/2026", "100,00") for i in range(1, 31)), ("Z1", "01/11/2026", "50,00"))
    assert (d.perguntas, d.faltas, d.titulo) == ([], [], "Arquivo aceito")
    (aviso,) = d.internos
    assert "30 linhas de outubro de 2026 têm agora outra em novembro de 2026" in aviso["mensagem"]
    assert "e mais 25" in aviso["mensagem"] and "normal em parcelas" in aviso["mensagem"]
    assert "normal em parcelas" not in devolutiva.mensagem(d)  # é para quem opera
    assert por_mes(banco) == {"2026-10": 300_000, "2026-11": 305_000}
    # Se era mesmo uma correção, o arquivo que traz outubro mostra a linha antiga para decidir.
    d = pagar_em(*((f"R{i}", "05/10/2026", "100,00") for i in range(2, 31)), ("Z1", "01/11/2026", "50,00"))
    assert [x["chave"] for f in d.faltas for x in f.linhas if f.periodo == "2026-10"] == ["R1"]
