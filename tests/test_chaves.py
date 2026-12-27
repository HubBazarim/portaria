"""Fase 7: mesmo cliente escrito de formas diferentes. Só o CNPJ idêntico une sozinho."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from portaria.chaves import unificacao
from portaria.chaves.unificacao import (
    ErroChaves,
    decidir,
    desfazer,
    mestres,
    normalizar_nome,
    pendentes,
    sugerir,
)
from portaria.core.contrato import carregar
from portaria.core.validacao import validar_arquivo, validar_conteudo
from portaria.servico import receber
from tests.conftest import RAIZ

MATRIZ, FILIAL, OUTRA = "12ABC34501DE35", "12ABC34502DE??", "00000000E08G12"


@pytest.fixture
def clientes():
    return carregar(RAIZ / "contracts" / "clientes.yaml")


@pytest.fixture
def cadastrar(banco, clientes):
    def _cadastrar(*linhas):
        texto = "codigo;cnpj;razao_social;municipio\n" + "\n".join(";".join(x) for x in linhas) + "\n"
        r = receber(banco, validar_conteudo(texto.encode(), "c.csv", clientes))
        assert r.devolutiva.status == "ACEITO", r.devolutiva.erros

    return _cadastrar


def pares(banco, clientes):
    return {(s["origem"], s["mestre"], s["regra"]) for s in pendentes(banco, clientes)}


@pytest.mark.parametrize(
    "nome",
    [
        "Padaria São João Ltda",
        "PADARIA SAO JOAO LTDA.",
        "Padaria São João ME",
        "padaria  são joão - EPP",
        "Padaria São João S/A",
    ],
)
def test_nome_normalizado(nome):
    assert normalizar_nome(nome) == "padaria sao joao"


def test_nome_que_e_so_sufixo_nao_vira_vazio():
    assert normalizar_nome("ME Ltda") == "me ltda"
    assert normalizar_nome("M&E Peças") == "m e pecas"


def test_cnpj_identico_une_sozinho(banco, clientes, cadastrar):
    cadastrar(("A", OUTRA, "Um", "Santos"), ("C", MATRIZ, "Dois", "Santos"), ("B", MATRIZ, "Tres", "Itu"))
    r = sugerir(banco, clientes)
    assert (r.unidos, r.novas) == (1, 0)
    assert mestres(banco, clientes) == {"C": "B"}
    linha = banco.consultar("SELECT regra, decidido_por, ativo FROM de_para")[0]
    assert (linha["regra"], linha["decidido_por"], bool(linha["ativo"])) == ("cnpj_identico", "regra", True)
    assert sugerir(banco, clientes).unidos == 0  # rodar de novo não repete


def test_matriz_e_filial_agrupam_sem_fundir(banco, clientes, cadastrar):
    from portaria.amostras import com_dv

    filial = com_dv("12ABC34502DE")  # mesma raiz de 8 posições, outra ordem
    assert filial[:8] == MATRIZ[:8]
    cadastrar(("A", MATRIZ, "Loja Boa Ltda", "Santos"), ("B", filial, "Loja Boa Ltda", "Santos"))
    r = sugerir(banco, clientes)
    assert (r.unidos, r.novas, r.grupos) == (0, 0, {"12ABC345": ["A", "B"]})
    assert mestres(banco, clientes) == {}


def test_nome_e_municipio_geram_sugestao_e_nao_uniao(banco, clientes, cadastrar):
    cadastrar(
        ("A", MATRIZ, "Padaria São João Ltda", "São Paulo"),
        ("B", "", "PADARIA SAO JOAO ME", "SAO PAULO"),
        ("C", "", "Padaria São Joao", "Santos"),
        ("D", "", "Padaria Sao Joaoo", "São Paulo"),
        ("E", OUTRA, "Padaria São João", "São Paulo"),
        ("F", "", "Padaria São João", ""),
    )
    r = sugerir(banco, clientes)
    assert (r.unidos, mestres(banco, clientes)) == (0, {})
    achados = pares(banco, clientes)
    assert ("B", "A", "nome_e_municipio") in achados
    assert ("D", "A", "nome_parecido") in achados
    assert ("E", "A", "nome_igual_cnpj_diferente") in achados
    assert not any("C" in p[:2] or "F" in p[:2] for p in achados)
    assert (
        pendentes(banco, clientes)[-1]["regra"] == "nome_igual_cnpj_diferente"
    )  # a mais fraca vai para o fim


def test_aprovar_recusar_e_nao_perguntar_de_novo(banco, clientes, cadastrar):
    cadastrar(
        ("A", MATRIZ, "Um Dois", "Itu"),
        ("B", "", "UM DOIS LTDA", "Itu"),
        ("C", "", "Tres", "Itu"),
        ("D", "", "TRES", "Itu"),
    )
    sugerir(banco, clientes)
    fila = {s["origem"]: s["id"] for s in pendentes(banco, clientes)}
    decidir(banco, clientes, fila["B"], unir=True, por="analista")
    decidir(banco, clientes, fila["D"], unir=False, por="analista")
    assert mestres(banco, clientes) == {"B": "A"}
    assert sugerir(banco, clientes).novas == 0
    assert pendentes(banco, clientes) == []
    with pytest.raises(ErroChaves, match="já foi decidida"):
        decidir(banco, clientes, fila["B"], unir=True, por="analista")
    with pytest.raises(ErroChaves, match="não existe"):
        decidir(banco, clientes, 999, unir=True, por="analista")


def test_desfazer_restaura_e_uniao_desfeita_nao_volta_sozinha(banco, clientes, cadastrar):
    cadastrar(("A", MATRIZ, "Um", "Itu"), ("B", MATRIZ, "Dois", "Itu"), ("C", "", "Um Ltda", "Itu"))
    sugerir(banco, clientes)
    antes = mestres(banco, clientes)
    decisao = decidir(banco, clientes, pendentes(banco, clientes)[0]["id"], unir=True, por="analista")
    assert mestres(banco, clientes) == {"B": "A", "C": "A"}
    desfazer(banco, clientes, decisao)
    assert mestres(banco, clientes) == antes == {"B": "A"}
    assert len(pendentes(banco, clientes)) == 1
    automatica = banco.consultar("SELECT id FROM de_para WHERE regra = 'cnpj_identico'")[0]["id"]
    desfazer(banco, clientes, automatica)
    assert mestres(banco, clientes) == {}
    assert sugerir(banco, clientes).unidos == 0
    with pytest.raises(ErroChaves, match="já foi desfeita"):
        desfazer(banco, clientes, automatica)


@given(st.lists(st.tuples(st.sampled_from("ABCDEF"), st.sampled_from("ABCDEF")), max_size=12))
def test_uniao_nunca_forma_ciclo_e_desfazer_a_ultima_volta_ao_estado_anterior(unioes):
    elos: dict[str, str] = {}
    for a, b in unioes:
        antes = {x: unificacao.raiz(elos, x) for x in "ABCDEF"}
        elo = unificacao.novo_elo(elos, a, b)
        if elo is None:
            assert antes[a] == antes[b]
            continue
        elos[elo[0]] = elo[1]
        depois = {x: unificacao.raiz(elos, x) for x in "ABCDEF"}
        assert depois[a] == depois[b]
        del elos[elo[0]]
        assert {x: unificacao.raiz(elos, x) for x in "ABCDEF"} == antes
        elos[elo[0]] = elo[1]


def test_precisao_no_cadastro_rotulado(banco, clientes, samples, gabarito):
    receber(banco, validar_arquivo(samples / "clientes.csv", clientes))
    r = sugerir(banco, clientes)
    m = unificacao.medir(banco, clientes, gabarito["clientes.csv"]["mesmo_cliente"])
    assert m["cnpj_identico"].precisao == 1.0  # o que une sozinho não pode errar
    assert m["nome_e_municipio"].precisao == 1.0
    # Números publicados no README: se mudarem, a regra mudou e o README precisa mudar junto.
    assert (m["nome_parecido"].certas, m["nome_parecido"].total) == (17, 31)
    assert (m["nome_igual_cnpj_diferente"].certas, m["nome_igual_cnpj_diferente"].total) == (0, 14)
    assert (m["cobertura"].certas, m["cobertura"].total) == (45, 56)
    assert r.grupos.keys() == set(gabarito["clientes.csv"]["mesma_raiz"])
