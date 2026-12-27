"""Uniões que se encadeiam: desfazer X é nunca ter aprovado X, e um "não" vale também por meio de terceiros."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from portaria.amostras import com_dv
from portaria.chaves.unificacao import (
    ErroChaves,
    agrupar,
    bloqueadas,
    decidir,
    decisoes,
    desfazer,
    mestres,
    pendentes,
    reabrir,
    sugerir,
)
from tests.test_chaves import MATRIZ, OUTRA, cadastrar, clientes  # noqa: F401

FILIAL = com_dv("12ABC34502DE")


@pytest.fixture
def fila(banco, clientes):  # noqa: F811
    return lambda: {frozenset((s["origem"], s["mestre"])): s["id"] for s in pendentes(banco, clientes)}


@pytest.fixture
def unir(banco, clientes, fila):  # noqa: F811
    return lambda par, sim=True: decidir(banco, clientes, fila()[frozenset(par)], unir=sim, por="analista")


def tres_iguais(cadastrar):  # noqa: F811
    cadastrar(*((codigo, "", "Padaria Sol", "Itu") for codigo in "ABC"))


def publicado(banco):
    return {x["chave_origem"]: x["chave_mestre"] for x in banco.consultar("SELECT * FROM chave_final")}


def test_desfazer_a_primeira_de_duas_unioes_mantem_a_segunda(banco, clientes, cadastrar, unir, fila):  # noqa: F811
    tres_iguais(cadastrar)
    sugerir(banco, clientes)
    primeira = unir("CA")
    unir("CB")
    assert publicado(banco) == {"B": "A", "C": "A"}
    desfazer(banco, clientes, primeira)
    assert publicado(banco) == {"C": "B"}  # só o que a pessoa aprovou e não desfez
    assert set(fila()) == {frozenset("CA")}  # B=A juntaria C e A, que acabaram de ser separados
    assert bloqueadas(banco, clientes) == 1
    assert [(d["chave_origem"], d["chave_mestre"]) for d in decisoes(banco, clientes)] == [
        ("C", "B"),
        ("C", "A"),
    ]


@given(st.lists(st.sampled_from(["AB", "BC", "CD", "AD", "BD", "EA"]), unique=True), st.data())
def test_desfazer_em_qualquer_ordem_e_nunca_ter_aprovado(pares, data):
    """Os grupos dependem só dos pares em vigor, nunca da ordem em que foram aprovados."""
    fora = data.draw(st.sampled_from([*pares, None]))
    ficam = [p for p in pares if p != fora]
    esperado = agrupar(ficam)
    assert agrupar(data.draw(st.permutations(ficam))) == esperado
    for codigo, grupo in esperado.items():
        assert all(esperado[outro] == grupo for outro in grupo) and codigo in grupo


def test_uniao_por_cnpj_desfeita_nao_volta_por_meio_de_cadastro_novo(banco, clientes, cadastrar, unir, fila):  # noqa: F811
    cadastrar(("B", MATRIZ, "Um", "Itu"), ("C", MATRIZ, "Dois", "Itu"))
    sugerir(banco, clientes)
    desfazer(banco, clientes, decisoes(banco, clientes)[0]["id"])
    assert set(fila()) == {frozenset("CB")}  # volta para a fila: dá para mudar de ideia
    cadastrar(("A", MATRIZ, "Tres", "Itu"))
    r = sugerir(banco, clientes)
    assert (r.unidos, mestres(banco, clientes)) == (0, {})  # com dúvida no CNPJ, quem decide é a pessoa
    assert set(fila()) == {frozenset("CB"), frozenset("BA"), frozenset("CA")}
    unir("BA")
    assert mestres(banco, clientes) == {"B": "A"}
    assert sugerir(banco, clientes).unidos == 0
    assert mestres(banco, clientes) == {"B": "A"}


def test_uniao_desfeita_nao_volta_quando_o_principal_e_unido_a_outro(banco, clientes, cadastrar, unir):  # noqa: F811
    cadastrar(
        ("B", MATRIZ, "Loja Azul", "Itu"),
        ("C", MATRIZ, "Outra", "Itu"),
        ("A", OUTRA, "Loja Azul Ltda", "Itu"),
    )
    sugerir(banco, clientes)
    desfazer(banco, clientes, decisoes(banco, clientes)[0]["id"])
    unir("BA")
    assert sugerir(banco, clientes).unidos == 0
    assert mestres(banco, clientes) == {"B": "A"}


def test_recusa_vale_por_meio_de_terceiro(banco, clientes, cadastrar, unir, fila):  # noqa: F811
    tres_iguais(cadastrar)
    sugerir(banco, clientes)
    c_a = fila()[frozenset("CA")]
    unir("CB", sim=False)
    unir("BA")
    assert fila() == {}
    assert bloqueadas(banco, clientes) == 1
    with pytest.raises(ErroChaves, match="B e C"):
        decidir(banco, clientes, c_a, unir=True, por="analista")
    assert mestres(banco, clientes) == {"B": "A"}


def test_matriz_e_filial_nao_se_fundem_por_meio_de_cadastro_sem_cnpj(banco, clientes, cadastrar, unir, fila):  # noqa: F811
    cadastrar(
        ("A", MATRIZ, "Loja Boa", "Itu"), ("B", "", "Loja Boa", "Itu"), ("C", FILIAL, "Loja Boa", "Itu")
    )
    sugerir(banco, clientes)
    b_c = fila()[frozenset("BC")]
    unir("BA")
    with pytest.raises(ErroChaves, match="matriz e filial"):
        decidir(banco, clientes, b_c, unir=True, por="analista")
    assert mestres(banco, clientes) == {"B": "A"}


def test_recusa_por_engano_pode_ser_reaberta(banco, clientes, cadastrar, unir, fila):  # noqa: F811
    tres_iguais(cadastrar)
    sugerir(banco, clientes)
    numero = fila()[frozenset("CB")]
    unir("CB", sim=False)
    with pytest.raises(ErroChaves, match="reabrir"):
        decidir(banco, clientes, numero, unir=True, por="analista")
    reabrir(banco, clientes, numero)
    unir("CB")
    assert mestres(banco, clientes) == {"C": "B"}
    with pytest.raises(ErroChaves, match="não foi recusada"):
        reabrir(banco, clientes, numero)


def test_aprovar_quem_ja_esta_junto_conta_como_decisao(banco, clientes, cadastrar, unir, fila):  # noqa: F811
    """Sem guardar o par, desfazer outra união apagaria uma aprovação que a pessoa deu."""
    tres_iguais(cadastrar)
    sugerir(banco, clientes)
    c_b = fila()[frozenset("CB")]
    unir("BA")
    c_a = unir("CA")
    assert decidir(banco, clientes, c_b, unir=True, por="analista")
    desfeita = desfazer(banco, clientes, c_a)
    assert mestres(banco, clientes) == {"B": "A", "C": "A"}
    assert len(desfeita["ainda_juntos"]) == 2  # a tela avisa que B=A e C=B ainda ligam os dois


def test_banco_antigo_recupera_o_par_que_a_pessoa_aprovou(destino, clientes):  # noqa: F811
    """Até a v1.4 o banco guardava as raízes do momento, e não o par da decisão."""
    from portaria.core.banco import Banco

    with Banco(destino) as antigo:
        antigo.executar("DROP INDEX de_para_par_ativo")
        antigo.executar(
            "CREATE UNIQUE INDEX de_para_um_ativo ON de_para (contrato, chave_origem) WHERE ativo = 1"
        )
        for origem, mestre in (("C", "A"), ("C", "B")):
            antigo.executar(
                "INSERT INTO sugestao (contrato, origem, mestre, regra, nota, status, criada_em) "
                "VALUES ('clientes', ?, ?, 'nome_e_municipio', 100, 'aprovada', '')",
                (origem, mestre),
            )
        for sugestao, (origem, mestre) in enumerate((("C", "A"), ("A", "B")), start=1):
            antigo.executar(
                "INSERT INTO de_para (contrato, chave_origem, chave_mestre, regra, decidido_por, decidido_em, "
                "ativo, sugestao_id) VALUES ('clientes', ?, ?, 'nome_e_municipio', 'x', '', 1, ?)",
                (origem, mestre, sugestao),
            )
    with Banco(destino) as novo:
        pares = novo.consultar("SELECT chave_origem, chave_mestre FROM de_para ORDER BY id")
        assert [tuple(p.values()) for p in pares] == [("C", "A"), ("C", "B")]
