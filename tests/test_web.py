"""Fase 3: página local. Só atende esta máquina e não confia no que recebe."""

import re

import pytest
from fastapi.testclient import TestClient

from portaria.cartorio.registro import fechar
from portaria.core.banco import Banco
from portaria.core.contrato import carregar as abrir_contrato
from portaria.web import criar_app
from tests.conftest import RAIZ


@pytest.fixture
def cliente(pasta):
    return TestClient(criar_app(), base_url="http://127.0.0.1:8000")


def enviar(cliente, caminho, acao="gravar", nome=None, contrato="vendas", **extra):
    return cliente.post(
        "/enviar",
        data={"contrato": contrato, "acao": acao},
        files={"arquivo": (nome or caminho.name, caminho.read_bytes())},
        **extra,
    )


def test_conferir_nao_grava_e_gravar_grava_uma_vez(cliente, samples):
    assert "Nenhum arquivo gravado ainda" in cliente.get("/").text
    r = enviar(cliente, samples / "erros_de_linha.csv", "conferir")
    assert (r.status_code, "Prévia: aceito em parte" in r.text, "nada foi gravado" in r.text) == (
        200,
        True,
        True,
    )
    assert "Nenhum arquivo gravado ainda" in cliente.get("/").text
    assert "Aceito em parte" in enviar(cliente, samples / "erros_de_linha.csv").text
    assert "já tinha entrado" in enviar(cliente, samples / "erros_de_linha.csv").text
    assert len(re.findall(r'href="/lotes/\d+"', cliente.get("/").text)) == 1


def test_lote_tem_relatorio_mensagem_e_csv(cliente, samples):
    enviar(cliente, samples / "erros_de_linha.csv")
    assert "O que corrigir" in cliente.get("/lotes/1").text
    assert cliente.get("/lotes/1/mensagem.txt").text.startswith("Assunto:")
    csv = cliente.get("/lotes/1/quarentena.csv")
    assert csv.headers["content-disposition"] == 'attachment; filename="lote_00001_quarentena.csv"'
    assert cliente.get("/lotes/99").status_code == 404


def test_arquivo_recusado_mostra_o_motivo(cliente, samples):
    r = enviar(cliente, samples / "estrutura_quebrada.csv")
    assert "Arquivo recusado" in r.text
    assert "Falta a coluna &#39;cnpj&#39;" in r.text


@pytest.mark.parametrize("contrato", ["../../segredo", "nada", "vendas.yaml"])
def test_contrato_fora_da_pasta_e_recusado(cliente, samples, contrato):
    assert enviar(cliente, samples / "limpo.csv", contrato=contrato).status_code == 400


def test_nome_malicioso_e_so_um_rotulo(cliente, samples, pasta):
    r = enviar(cliente, samples / "limpo.csv", nome="..\\..\\<img src=x>.csv")
    assert r.status_code == 200
    assert "<img" not in r.text
    assert {p.name for p in pasta.iterdir()} <= {"contracts", "teste.db"}


def test_outro_site_nao_consegue_enviar_nem_ler(cliente, samples):
    assert (
        enviar(cliente, samples / "limpo.csv", headers={"origin": "https://mau.example"}).status_code == 403
    )
    assert enviar(cliente, samples / "limpo.csv", headers={"origin": "null"}).status_code == 403
    assert (
        enviar(cliente, samples / "limpo.csv", headers={"origin": "http://127.0.0.1:8000"}).status_code == 200
    )
    assert cliente.get("/", headers={"host": "mau.example"}).status_code == 400


def test_limites_de_envio_e_cabecalhos(cliente, samples, monkeypatch):
    assert "script-src" not in cliente.get("/").headers["content-security-policy"]
    assert cliente.get("/").headers["x-content-type-options"] == "nosniff"
    assert cliente.post("/enviar", content=iter([b"x"])).status_code == 411
    monkeypatch.setattr("portaria.web.MAX_CORPO", 1000)
    assert enviar(cliente, samples / "limpo.csv").status_code == 413


def test_serve_so_escuta_nesta_maquina(monkeypatch):
    import uvicorn

    from portaria import cli

    visto = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **k: visto.update(k))
    with pytest.raises(SystemExit):
        cli.main(["serve"])
    assert visto["host"] == "127.0.0.1"


def test_comparar_na_pagina(cliente, samples):
    enviar(cliente, samples / "limpo.csv")
    enviar(cliente, samples / "reenvio_alterado.csv")
    r = cliente.get("/comparar", params={"a": 1, "b": 2})
    assert (r.status_code, "Lote 1 e lote 2" in r.text) == (200, True)
    assert cliente.get("/comparar", params={"a": 1, "b": 9}).status_code == 400


@pytest.mark.parametrize("numero", ["99999999999999999999999", "-1", "0"])
def test_numero_de_lote_absurdo_nao_derruba_a_pagina(cliente, samples, numero):
    enviar(cliente, samples / "limpo.csv")
    for caminho in ("", "/mensagem.txt", "/quarentena.csv"):
        assert cliente.get(f"/lotes/{numero}{caminho}").status_code in (404, 422)
    assert cliente.get("/comparar", params={"a": numero, "b": 1}).status_code in (400, 422)
    assert cliente.get("/comparar", params={"a": 1, "b": numero}).status_code in (400, 422)


def test_retirar_e_devolver_na_pagina(cliente, samples):
    enviar(cliente, samples / "limpo.csv")
    pagina = enviar(cliente, samples / "reenvio_com_falta.csv").text
    assert (
        "Vieram antes e não estão neste arquivo" in pagina
        and "tirar do total" in pagina
        and "manter no total" in pagina
    )
    dados = {"acao": "retirar", "periodo": "2026-10"}
    r = cliente.post("/lotes/2/ausentes", data=dados)
    assert (r.status_code, "Devolver ao total" in r.text) == (200, True)
    r = cliente.post("/lotes/2/ausentes", data=dados | {"acao": "devolver"})
    assert "Foi confirmada" in r.text or "Foram confirmadas" in r.text
    assert "tirar do total" in r.text and "O que fazer agora" not in r.text
    assert cliente.post("/lotes/1/ausentes", data=dados).status_code == 400
    outro_site = cliente.post("/lotes/2/ausentes", data=dados, headers={"origin": "http://exemplo.invalid"})
    assert outro_site.status_code == 403


def test_escolher_linha_por_linha_na_pagina(cliente, samples):
    enviar(cliente, samples / "limpo.csv")
    pagina = enviar(cliente, samples / "reenvio_com_falta.csv").text
    marcas = re.findall(r'type="checkbox" name="linha" value="([^"]+)"', pagina)
    assert len(marcas) == 3 and "Decidir linha por linha" in pagina and "checked" not in pagina
    dados = {"periodo": "2026-10", "escolher": "1"}
    r = cliente.post("/lotes/2/ausentes", data=dados | {"acao": "retirar", "linha": marcas[:2]})
    assert "2 foram retiradas do total; 1 continua no total até alguém decidir." in r.text
    assert "Tirar do total a que espera decisão" in r.text and "Todas foram canceladas" not in r.text
    r = cliente.post("/lotes/2/ausentes", data=dados | {"acao": "devolver", "linha": marcas[2:]})
    assert "2 foram retiradas do total; 1 foi confirmada e segue no total." in r.text
    vazio = cliente.post("/lotes/2/ausentes", data=dados | {"acao": "retirar"})
    assert (vazio.status_code, "Marque pelo menos uma linha" in vazio.text) == (400, True)
    for ruim in ("1", "a.b", "1.2.3", "-1.2", "1.99999", "9" * 30 + ".1"):
        r = cliente.post("/lotes/2/ausentes", data=dados | {"acao": "retirar", "linha": ruim})
        assert r.status_code in (400, 422)
    assert "1 foi confirmada" in cliente.get("/lotes/2").text


def test_arquivo_antigo_so_volta_a_valer_se_a_pessoa_marcar(cliente, samples):
    enviar(cliente, samples / "limpo.csv")
    assert "versão mais nova" not in enviar(cliente, samples / "limpo.csv").text
    enviar(cliente, samples / "reenvio_alterado.csv")
    assert "800 linhas dele têm versão mais nova" in enviar(cliente, samples / "limpo.csv").text
    r = cliente.post(
        "/enviar",
        data={"contrato": "vendas", "acao": "gravar", "de_novo": "true"},
        files={"arquivo": ("limpo.csv", (samples / "limpo.csv").read_bytes())},
    )
    assert "lote 3" in r.text and "já tinha entrado" not in r.text


def test_formulario_da_propria_pagina_passa_e_origem_escondida_nao(cliente, samples):
    """Com Referrer-Policy "no-referrer", o navegador manda Origin: null e o envio real era recusado."""
    assert cliente.get("/").headers["referrer-policy"] == "same-origin"
    arquivo = {"arquivo": ("limpo.csv", (samples / "limpo.csv").read_bytes())}
    dados = {"contrato": "vendas", "acao": "conferir"}
    for origem, codigo in (("http://testserver", 200), ("null", 403), ("http://exemplo.invalid", 403)):
        host = str(cliente.base_url).removeprefix("http://")
        origem = origem.replace("testserver", host)
        r = cliente.post("/enviar", data=dados, files=arquivo, headers={"origin": origem})
        assert r.status_code == codigo, origem


def test_arquivo_grande_mostra_o_tamanho_de_verdade(cliente, pasta):
    contrato = pasta / "contracts" / "vendas.yaml"
    contrato.write_text(
        contrato.read_text(encoding="utf-8").replace("max_mb: 20", "max_mb: 1"), encoding="utf-8"
    )
    r = cliente.post(
        "/enviar",
        data={"contrato": "vendas", "acao": "conferir"},
        files={"arquivo": ("grande.csv", b"x" * (3 * 1024 * 1024))},
    )
    assert "tem 3,0 MB e o limite deste contrato é 1 MB" in r.text


def test_lista_mostra_o_que_a_situacao_aceito_esconderia(cliente, samples, pasta):
    enviar(cliente, samples / "limpo.csv")
    with Banco(str(pasta / "teste.db")) as banco:
        fechar(banco, abrir_contrato(pasta / "contracts" / "vendas.yaml"), "2026-10")
    assert "Mudou mês fechado" not in cliente.get("/").text
    enviar(cliente, samples / "reenvio_alterado.csv")
    r = enviar(cliente, samples / "reenvio_com_falta.csv")
    assert "Arquivo aceito, com ponto a confirmar" in r.text
    assert "Decida sobre 3 linhas que vieram antes" in r.text
    inicio = cliente.get("/").text
    assert inicio.count("Mudou mês fechado: outubro de 2026") == 2 and "3 linhas faltaram" in inicio
    cliente.post("/lotes/3/ausentes", data={"acao": "retirar", "periodo": "2026-10"})
    assert "linhas faltaram" not in cliente.get("/").text
    assert "Decida sobre" not in cliente.get("/lotes/3").text


def test_resultado_comeca_pelo_que_fazer(cliente, samples):
    pagina = enviar(cliente, samples / "erros_de_linha.csv").text
    ordem = ["O que fazer agora", 'id="corrigir"', 'id="avisos"', 'id="mensagem"']
    assert [pagina.index(x) for x in ordem] == sorted(pagina.index(x) for x in ordem)
    assert "correção de 28 linhas" in pagina and "Assunto: erros_de_linha.csv" in pagina
    limpo = enviar(cliente, samples / "limpo.csv", "conferir").text
    assert "Nenhum problema encontrado" in limpo and "Assunto:" not in limpo


def test_previa_e_arquivo_antigo_oferecem_o_proximo_passo_sem_perder_o_contrato(cliente, samples):
    previa = enviar(cliente, samples / "limpo.csv", "conferir").text
    assert 'name="contrato" value="vendas"' in previa and 'name="de_novo"' not in previa
    enviar(cliente, samples / "limpo.csv")
    assert 'name="de_novo"' not in enviar(cliente, samples / "limpo.csv").text
    enviar(cliente, samples / "reenvio_alterado.csv")
    antigo = enviar(cliente, samples / "limpo.csv").text
    assert 'name="de_novo" value="true"' in antigo and 'name="contrato" value="vendas"' in antigo


def test_so_oferece_comparar_o_que_da_para_comparar(cliente, samples):
    enviar(cliente, samples / "limpo.csv")
    enviar(cliente, samples / "estrutura_quebrada.csv")
    assert "Comparar" not in cliente.get("/").text  # um aceito e um recusado
    enviar(cliente, samples / "clientes.csv", contrato="clientes")
    enviar(cliente, samples / "reenvio_alterado.csv")
    inicio = cliente.get("/").text
    assert re.findall(r'<option value="(\d+)"( selected)?>', inicio) == [
        ("4", ""), ("1", " selected"), ("4", " selected"), ("1", ""),
    ]  # fmt: skip
    assert 'href="/comparar?a=1&amp;b=4"' in cliente.get("/lotes/4").text
    assert "/comparar" not in cliente.get("/lotes/3").text  # clientes não tem valor para somar


def test_erro_chega_como_pagina_com_caminho_de_volta(cliente, samples, monkeypatch):
    monkeypatch.setattr("portaria.web.MAX_CORPO", 1000)
    casos = {
        404: [cliente.get("/lotes/99"), cliente.get("/nada")],
        413: [enviar(cliente, samples / "limpo.csv")],
        422: [cliente.get("/comparar", params={"a": "x", "b": 1})],
    }
    for codigo, respostas in casos.items():
        for r in respostas:
            assert r.status_code == codigo and "Voltar ao início" in r.text
            assert r.headers["content-security-policy"].startswith("default-src 'none'")


def test_nenhuma_tela_depende_de_script_ou_de_arquivo_de_fora():
    for modelo in (RAIZ / "src/portaria/modelos").glob("*.html.j2"):
        texto = modelo.read_text(encoding="utf-8")
        assert not re.search(r"<script|<link|<img|url\(|@import|https?://| on\w+=", texto), modelo.name


def test_contrato_que_mudaria_o_total_vira_pagina_que_explica(cliente, samples, pasta):
    enviar(cliente, samples / "limpo.csv")
    contrato = pasta / "contracts" / "vendas.yaml"
    texto = contrato.read_text(encoding="utf-8")
    contrato.write_text(
        texto.replace("chave: [pedido_id, item]", "chave: [pedido_id, item, cnpj]"), encoding="utf-8"
    )
    r = enviar(cliente, samples / "reenvio_alterado.csv")
    assert (r.status_code, "Este contrato mudou" in r.text, "Nada foi gravado" in r.text) == (409, True, True)


def test_menos_linhas_na_mesma_chave_aparece_no_que_fazer(cliente, samples):
    for nome in ("comissoes.xlsx", "comissoes_sem_parcela.csv"):
        r = enviar(cliente, samples / nome, contrato="comissoes")
    assert "Confirme 1 item que veio com menos linhas que antes" in r.text
    assert "recibo R0021: tinha 2 linhas" in r.text
    assert "1 item com menos linhas" in cliente.get("/").text


def test_contrato_mudado_e_recusado_antes_de_validar(cliente, samples, pasta):
    """Com a chave trocada os erros seriam do contrato, e a mensagem mandaria o remetente corrigir o arquivo."""
    enviar(cliente, samples / "limpo.csv")
    contrato = pasta / "contracts" / "vendas.yaml"
    texto = contrato.read_text(encoding="utf-8")
    contrato.write_text(texto.replace("chave: [pedido_id, item]", "chave: [pedido_id]"), encoding="utf-8")
    for nome in ("limpo.csv", "reenvio_alterado.csv"):
        r = enviar(cliente, samples / nome)
        assert (r.status_code, "Este contrato mudou" in r.text) == (409, True)


def test_lote_antigo_avisa_que_ha_envio_mais_novo(cliente, samples):
    enviar(cliente, samples / "limpo.csv")
    assert "Há envio mais novo" not in cliente.get("/lotes/1").text
    enviar(cliente, samples / "reenvio_alterado.csv")
    assert "Há envio mais novo" in cliente.get("/lotes/1").text
