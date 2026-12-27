"""Fase 3: página local. Só atende esta máquina e não confia no que recebe."""

import re

import pytest
from fastapi.testclient import TestClient

from portaria.web import criar_app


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
    assert (r.status_code, "prévia, nada foi gravado" in r.text) == (200, True)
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
    assert "Vieram antes e não estão neste arquivo" in pagina and "retirar do total" in pagina
    dados = {"acao": "retirar", "periodo": "2026-10"}
    r = cliente.post("/lotes/2/ausentes", data=dados)
    assert (r.status_code, "Devolver ao total" in r.text) == (200, True)
    r = cliente.post("/lotes/2/ausentes", data=dados | {"acao": "devolver"})
    assert "retirar do total" in r.text
    assert cliente.post("/lotes/1/ausentes", data=dados).status_code == 400
    outro_site = cliente.post("/lotes/2/ausentes", data=dados, headers={"origin": "http://exemplo.invalid"})
    assert outro_site.status_code == 403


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
