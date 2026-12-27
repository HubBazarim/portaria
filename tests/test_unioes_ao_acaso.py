"""Sequências de decisões sorteadas, com o CNPJ mudando no meio. O que nunca pode acontecer, em nenhuma ordem."""

import random
from itertools import combinations

import pytest

from portaria.chaves import unificacao as u
from portaria.core.banco import Banco
from portaria.core.contrato import carregar
from portaria.core.validacao import validar_conteudo
from portaria.servico import receber
from tests.conftest import RAIZ
from tests.test_chaves import MATRIZ, OUTRA
from tests.test_unioes_encadeadas import FILIAL, publicado

CLIENTES = carregar(RAIZ / "contracts" / "clientes.yaml")


def filiais(x, y):
    return bool(x and y and x != y and x[:8] == y[:8])


def conferir_sequencia(caminho, semente):
    r = random.Random(semente)  # noqa: S311 - sorteio de teste
    codigos = "ABCDEF"[: r.randint(3, 6)]
    cnpj = {c: r.choice([MATRIZ, MATRIZ, FILIAL, OUTRA, "", ""]) for c in codigos}
    nome = {c: r.choice(["Padaria Sol", "Padaria Sol", "Loja Boa"]) for c in codigos}
    separados = set()
    with Banco(str(caminho)) as banco:

        def cadastrar():
            linhas = "".join(f"{c};{cnpj[c]};{nome[c]};Itu\n" for c in codigos)
            dados = f"codigo;cnpj;razao_social;municipio\n{linhas}".encode()
            receber(banco, validar_conteudo(dados, "c.csv", CLIENTES), de_novo=True)

        def conferir(rodada=None):
            mestre = u.mestres(banco, CLIENTES)
            assert publicado(banco) == mestre
            juntos = {
                frozenset(par)
                for par in combinations(codigos, 2)
                if len({mestre.get(c, c) for c in par}) == 1
            }
            assert not juntos & separados
            if rodada:
                avisados = {frozenset((x["a"], x["b"])) for x in rodada.a_rever}
                assert {par for par in juntos if filiais(*(cnpj[c] for c in par))} <= avisados
                for d in u.decisoes(banco, CLIENTES):
                    a, b = cnpj[d["chave_origem"]], cnpj[d["chave_mestre"]]
                    assert not (d["ativo"] and d["decidido_por"] == "regra" and a and b and a != b)

        cadastrar()
        conferir(u.sugerir(banco, CLIENTES))
        for _ in range(r.randint(6, 16)):
            fila, ativas = (
                u.pendentes(banco, CLIENTES),
                [d for d in u.decisoes(banco, CLIENTES) if d["ativo"]],
            )
            separacoes, sorte = u.separacoes(banco, CLIENTES), r.random()
            assert {frozenset((s["origem"], s["mestre"])) for s in separacoes} == separados
            if sorte < 0.45 and fila:
                s, sim = r.choice(fila), r.random() < 0.85
                par = frozenset((s["origem"], s["mestre"]))
                u.decidir(banco, CLIENTES, s["id"], unir=sim, por="x")
                separados = separados - {par} if sim else separados | {par}
            elif sorte < 0.52 and ativas:
                d = r.choice(ativas)
                separados = separados | {frozenset((d["chave_origem"], d["chave_mestre"]))}
                if u.desfazer(banco, CLIENTES, d["id"])["ainda_juntos"]:
                    return  # outra união ainda liga os dois; a tela avisa, e daqui em diante a conta é outra
            elif sorte < 0.6 and separacoes:
                s = r.choice(separacoes)
                u.reabrir(banco, CLIENTES, s["id"])
                separados = separados - {frozenset((s["origem"], s["mestre"]))}
            elif sorte < 0.65:
                conferir(u.sugerir(banco, CLIENTES))
            else:
                cnpj[r.choice(codigos)] = r.choice([MATRIZ, MATRIZ, FILIAL, FILIAL, OUTRA])
                cadastrar()
                conferir(u.sugerir(banco, CLIENTES))
            conferir()
        for s in u.separacoes(banco, CLIENTES):  # sem beco: reabrindo tudo, só matriz e filial seguram a fila
            u.reabrir(banco, CLIENTES, s["id"])
        assert u.separacoes(banco, CLIENTES) == []
        if not any(filiais(x, y) for x, y in combinations(cnpj.values(), 2)):
            assert u.bloqueadas(banco, CLIENTES) == 0


@pytest.mark.parametrize("semente", range(25))
def test_sequencia_sorteada(tmp_path, semente):
    conferir_sequencia(tmp_path / "s.db", semente)
