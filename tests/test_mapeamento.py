"""Fase 4: de-para assistido. Funciona sem IA, e nenhum valor de célula chega ao modelo."""

import json

import pytest

from portaria.core import mapeamento
from portaria.core.contrato import carregar
from portaria.core.leitura import ler, ler_caminho
from portaria.core.validacao import validar_arquivo
from portaria.llm import cliente, depara

CABECALHO = "Pedido ID;Item;Doc do comprador;dt_venda;Quanto pagou;Representante\n"
CANARIOS = ["PEDIDOSECRETO77", "12ABC34501DE35", "05/11/2026", "98.765,43", "Fulana Canário"]
LINHA = "PEDIDOSECRETO77;1;12ABC34501DE35;05/11/2026;98.765,43;Fulana Canário\n"


@pytest.fixture
def modelo(monkeypatch):
    """Troca o cliente do Ollama por um dublê que guarda tudo o que receberia."""
    recebido, resposta = [], {"valor": {"sugestoes": []}}

    class Duble:
        def __init__(self, **opcoes):
            recebido.append(opcoes)

        def chat(self, **pedido):
            recebido.append(pedido)
            conteudo = resposta["valor"]
            texto = conteudo if isinstance(conteudo, str) else json.dumps(conteudo)
            return {"message": {"content": texto}, "prompt_eval_count": 10}

    monkeypatch.setenv("LLM_MODE", "local")
    monkeypatch.setattr(cliente, "Client", Duble)
    return recebido, resposta


def pares(sugestoes):
    return {s.titulo: s.coluna for s in sugestoes}


def test_sem_ia_resolve_abreviacao_e_nome_maior(samples, vendas):
    planilha = ler_caminho(samples / "estrutura_quebrada.csv")
    assert pares(mapeamento.sugerir(vendas, planilha)) == {
        "CNPJ do Cliente": "cnpj",
        "dt_venda": "data_venda",
    }


def test_so_sugere_coluna_cujo_conteudo_serve(vendas):
    texto = CABECALHO.replace("dt_venda", "obs_venda") + LINHA.replace("05/11/2026", "nada disso")
    assert "obs_venda" not in pares(mapeamento.sugerir(vendas, ler(texto.encode(), "a.csv")))


def test_empate_nao_vira_sugestao(vendas):
    texto = "pedido_id;item;cnpj cliente;cnpj filial;data_venda;valor;vendedor\n1;1;00000000000191;12ABC34501DE35;05/11/2026;1,00;A\n"
    assert mapeamento.sugerir(vendas, ler(texto.encode(), "a.csv")) == []


def test_llm_desligado_nao_chama_ninguem(vendas, modelo, monkeypatch):
    recebido, _ = modelo
    monkeypatch.setenv("LLM_MODE", "off")
    planilha = ler((CABECALHO + LINHA).encode(), "a.csv")
    assert pares(mapeamento.sugerir(vendas, planilha)) == {"dt_venda": "data_venda"}
    assert depara.sugerir(vendas, planilha, []) == []
    assert recebido == []


def test_nenhum_valor_de_celula_entra_no_prompt(vendas, modelo):
    recebido, _ = modelo
    planilha = ler((CABECALHO + LINHA * 3).encode(), "a.csv")
    depara.sugerir(vendas, planilha, mapeamento.sugerir(vendas, planilha))
    enviado = json.dumps(recebido, ensure_ascii=False, default=str)
    assert "Doc do comprador" in enviado
    assert [c for c in CANARIOS if c in enviado] == []


def test_trocar_os_valores_nao_muda_o_prompt(vendas, modelo):
    recebido, _ = modelo
    outra = "OUTRO;9;00000000000191;01/01/2026;1,00;Beltrano\n"
    for linha in (LINHA, outra):
        depara.sugerir(vendas, ler((CABECALHO + linha).encode(), "a.csv"), [])
    assert recebido[1] == recebido[3]


@pytest.mark.parametrize(
    "valor", ["12ABC34501DE35", "529.982.247-25", "05/11/2026", "1.234,56", "ana@x.com", "11 98765-4321"]
)
def test_arquivo_sem_cabecalho_nao_vai_para_o_modelo(vendas, modelo, valor):
    recebido, _ = modelo
    planilha = ler(f"Fulana;{valor};x\nBeltrana;2;y\n".encode(), "a.csv")
    with pytest.raises(cliente.LLMIndisponivel, match="cabeçalho"):
        depara.sugerir(vendas, planilha, [])
    assert recebido == []


def test_num_ctx_e_formato_vao_explicitos(vendas, modelo, monkeypatch):
    recebido, _ = modelo
    monkeypatch.setenv("OLLAMA_NUM_CTX", "2048")
    depara.sugerir(vendas, ler((CABECALHO + LINHA).encode(), "a.csv"), [])
    assert recebido[1]["options"] == {"num_ctx": 2048, "temperature": 0}
    assert recebido[1]["format"]["type"] == "object"


@pytest.mark.parametrize(
    "resposta",
    [
        "isto não é json",
        {"outra": "coisa"},
        {"sugestoes": [{"titulo": "coluna inventada", "coluna": "cnpj"}]},
        {"sugestoes": [{"titulo": "Doc do comprador", "coluna": "senha"}]},
        {"sugestoes": [{"titulo": "Quanto pagou", "coluna": "cnpj"}]},  # o conteúdo não é CNPJ
        {"sugestoes": [{"titulo": "Item", "coluna": "valor"}]},  # coluna que já tem dono
    ],
)
def test_resposta_ruim_do_modelo_e_descartada(vendas, modelo, resposta):
    modelo[1]["valor"] = resposta
    planilha = ler((CABECALHO + LINHA).encode(), "a.csv")
    try:
        assert depara.sugerir(vendas, planilha, []) == []
    except cliente.LLMIndisponivel as erro:
        assert "resposta" in str(erro)


def test_resposta_boa_vira_sugestao_marcada_como_do_modelo(vendas, modelo):
    modelo[1]["valor"] = {
        "sugestoes": [
            {"titulo": "Doc do comprador", "coluna": "cnpj"},
            {"titulo": "Quanto pagou", "coluna": "valor"},
        ]
    }
    planilha = ler((CABECALHO + LINHA).encode(), "a.csv")
    achadas = depara.sugerir(vendas, planilha, mapeamento.sugerir(vendas, planilha))
    assert pares(achadas) == {"Doc do comprador": "cnpj", "Quanto pagou": "valor"}
    assert {s.origem for s in achadas} == {"modelo"}


def test_cloud_exige_chave_e_avisa_no_log(vendas, modelo, monkeypatch, caplog):
    recebido, _ = modelo
    monkeypatch.setenv("LLM_MODE", "cloud")
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    planilha = ler((CABECALHO + LINHA).encode(), "a.csv")
    with pytest.raises(cliente.LLMIndisponivel, match="OLLAMA_API_KEY"):
        depara.sugerir(vendas, planilha, [])
    monkeypatch.setenv("OLLAMA_API_KEY", "chave-de-teste")
    depara.sugerir(vendas, planilha, [])
    assert "nuvem" in caplog.text
    assert "chave-de-teste" not in caplog.text
    assert recebido[0]["host"] == "https://ollama.com"


def test_modo_desconhecido_e_erro(monkeypatch):
    monkeypatch.setenv("LLM_MODE", "ligado")
    with pytest.raises(cliente.LLMIndisponivel, match="off, local ou cloud"):
        cliente.modo()


def test_aprovar_grava_o_apelido_e_o_arquivo_passa_a_entrar(pasta, samples):
    caminho = pasta / "contracts" / "vendas.yaml"
    antes = carregar(caminho)
    mapeamento.gravar_apelidos(caminho, {"CNPJ do Cliente": "cnpj", "dt_venda": "data_venda"})
    depois = carregar(caminho)
    assert (depois.versao, depois.colunas["cnpj"].apelidos) == (antes.versao + 1, ["CNPJ do Cliente"])
    assert "# acima disso, rejeita o lote inteiro" in caminho.read_text(encoding="utf-8")
    assert validar_arquivo(samples / "estrutura_quebrada.csv", depois).status == "ACEITO"


def test_apelido_que_estraga_o_contrato_nao_e_gravado(pasta):
    caminho = pasta / "contracts" / "vendas.yaml"
    antes = caminho.read_bytes()
    with pytest.raises(Exception, match="serve para duas colunas"):
        mapeamento.gravar_apelidos(caminho, {"valor": "cnpj"})
    assert caminho.read_bytes() == antes
