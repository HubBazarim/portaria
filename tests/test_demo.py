"""A demonstração pública: as cinco planilhas batem com o gabarito e nada do visitante fica guardado."""

import json
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from demo import planilhas
from demo.app import app
from demo.casos import CASOS, MAX_ARQUIVO, PLANILHAS, conferir

GABARITO = json.loads((PLANILHAS / "gabarito.json").read_text(encoding="utf-8"))


@pytest.fixture
def cliente():
    return TestClient(app, base_url="https://demo.example")


def enviar(cliente, caso, conteudo, nome="minha.csv", **extra):
    return cliente.post("/conferir", data={"caso": caso}, files={"arquivo": (nome, conteudo)}, **extra)


def test_planilhas_do_repositorio_sao_as_do_gerador():
    gerados = planilhas.gerar()
    assert {p.name for p in PLANILHAS.iterdir()} == set(gerados)
    for nome, conteudo in gerados.items():
        if nome.endswith(".xlsx"):
            antes = load_workbook(PLANILHAS / nome).active.values
            assert list(antes) == list(load_workbook(planilhas.io.BytesIO(conteudo)).active.values)
        else:
            assert (PLANILHAS / nome).read_bytes() == conteudo


@pytest.mark.parametrize("caso", CASOS.values(), ids=CASOS)
def test_resultado_bate_com_o_gabarito(caso):
    d, esperado = conferir(caso).d, GABARITO[caso.arquivo]
    assert (d.status, d.recebidas, d.aceitas) == tuple(
        esperado[x] for x in ("status", "recebidas", "aceitas")
    )
    assert d.recebidas == d.aceitas + d.quarentena
    if "erros" in esperado:
        assert [[o["linha"], o["coluna"], o["regra"]] for o in d.erros] == esperado["erros"]
        assert d.avisos == esperado["avisos"]


def test_reenvio_mostra_a_mudanca_e_so_tira_o_que_foi_marcado(cliente):
    esperado = GABARITO["fretes_setembro_reenvio.csv"]
    v = conferir(CASOS["reenvio"])
    assert v.total - v.fechado == esperado["diferenca_centavos"]
    assert [x["chave"] for x in v.d.ausentes] == esperado["sumiram"]
    primeira = v.d.ausentes[0]
    marca = f"{primeira['lote_origem']}.{primeira['linha']}"
    pagina = cliente.get(f"/planilhas/reenvio?decidir=1&sai={marca}&sai=9.9&sai=x").text
    assert pagina.count("fora do total") == 1 and pagina.count(", mantida") == 2
    decidida = conferir(CASOS["reenvio"], retirar=[(primeira["lote_origem"], primeira["linha"])])
    assert decidida.total == v.total - primeira["valor"]


def test_aceitar_os_titulos_novos(cliente):
    esperado = GABARITO["fornecedores_dezembro.xlsx"]
    antes, depois = conferir(CASOS["contas"]), conferir(CASOS["contas"], aceitar=True)
    assert {s.titulo: s.coluna for s in antes.sugestoes} == esperado["sugestoes"]
    alvo = esperado["depois_de_aceitar"]
    assert (depois.d.status, depois.d.aceitas) == (alvo["status"], alvo["aceitas"])
    assert [[o["linha"], o["coluna"]] for o in depois.d.avisos] == alvo["avisos"]
    assert conferir(CASOS["contas"]).d.status == "REJEITADO"  # a resposta de um visitante não vale para outro
    assert "Você ensinou os títulos novos" in cliente.get("/planilhas/contas?aceitar=1").text


def test_todas_as_paginas_abrem_com_protecao(cliente):
    for caminho in ("/", *(f"/planilhas/{c}" for c in CASOS)):
        r = cliente.get(caminho)
        assert r.status_code == 200 and "default-src 'none'" in r.headers["content-security-policy"]
        assert "<script" not in r.text
    for c in CASOS.values():
        assert cliente.get(f"/planilhas/{c.id}/arquivo").content == c.caminho.read_bytes()


@pytest.mark.parametrize(
    "caminho",
    [
        "/planilhas/outra",
        "/planilhas/..%2Fcasos.py/arquivo",
        "/CLAUDE.md",
        "/demo/app.py",
        "/docs",
        "/lotes/1",
    ],
)
def test_nada_alem_da_demonstracao(cliente, caminho):
    r = cliente.get(caminho)
    assert r.status_code == 404 and "Página não encontrada" in r.text


def test_toda_pagina_avisa_que_e_demonstracao_e_leva_ao_programa(cliente):
    for caminho in ("/", *(f"/planilhas/{c}" for c in CASOS), "/nada"):
        texto = cliente.get(caminho).text
        assert "Isto é só uma demonstração." in texto and "projeto acadêmico" in texto
        assert 'href="https://github.com/HubBazarim/portaria#como-usar"' in texto


def test_cpf_nunca_aparece_inteiro(cliente):
    texto = cliente.get("/planilhas/reembolsos").text
    assert "***00" in texto
    assert not any(cpf in texto for cpf in ("123.456.789", "111.444.777", "529.982.247", "12345678900"))


def test_arquivo_do_visitante_e_conferido_escapado_e_descartado(cliente, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    original = CASOS["fretes"].caminho.read_text(encoding="utf-8-sig")
    assert "Nada ficou do lado de fora" in enviar(cliente, "fretes", original.encode()).text
    linhas = original.splitlines()
    linhas[3] = linhas[3].rsplit(";", 1)[0] + ";<b>caro</b>"
    r = enviar(cliente, "fretes", "\n".join(linhas).encode(), "<i>meu.csv")
    assert r.status_code == 200 and "1 linha parou aqui" in r.text
    assert "&lt;b&gt;caro" in r.text and "<b>caro" not in r.text and "<i>meu" not in r.text
    assert list(Path(tmp_path).iterdir()) == []


@pytest.mark.parametrize(
    "conteudo,nome",
    [
        (b"", "vazio.csv"),
        (b"\x00\x01\x02\xff" * 50, "lixo.csv"),
        (b"PK\x03\x04quebrado", "quebrado.xlsx"),
        (b"a;b\n1;2\n", "outra.csv"),
        (b"%PDF-1.7", "nota.pdf"),
    ],
)
@pytest.mark.parametrize("caso", CASOS)
def test_arquivo_estranho_e_recusado_com_motivo(cliente, caso, conteudo, nome):
    r = enviar(cliente, caso, conteudo, nome)
    assert r.status_code == 200 and "Arquivo recusado" in r.text


def test_envio_grande_de_outro_site_ou_incompleto(cliente):
    assert enviar(cliente, "fretes", b"x" * (MAX_ARQUIVO + 20_000)).status_code == 413
    assert enviar(cliente, "fretes", b"x" * (MAX_ARQUIVO + 1)).status_code == 413
    assert enviar(cliente, "fretes", b"a", headers={"origin": "https://outro.example"}).status_code == 403
    assert enviar(cliente, "nenhum", b"a").status_code == 422
    assert cliente.post("/conferir", data={"caso": "fretes"}).status_code == 422
