"""Fase 2: contrato, validação e quarentena, conferidos contra o gabarito."""

import ast
import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from portaria.core.contrato import Contrato, ErroContrato, carregar, ler_texto
from portaria.core.validacao import validar_arquivo, validar_conteudo
from tests.conftest import RAIZ

GABARITO = json.loads((RAIZ / "samples" / "gabarito.json").read_text(encoding="utf-8"))

MINIMO = """
contrato: teste
versao: 1
remetente: alguem
chave: [id]
colunas:
  id: {{ tipo: texto, obrigatorio: true }}
  x: {{ {x} }}
politica: {{ max_quarentena_pct: 100, {politica} }}
"""


def contrato(x="tipo: texto", politica="coluna_extra: avisar") -> Contrato:
    return ler_texto(MINIMO.format(x=x, politica=politica))


def marcas(ocorrencias, com_linha=True):
    return sorted((o.linha, o.coluna, o.regra) if com_linha else (o.regra, o.coluna) for o in ocorrencias)


def conferir(nome):
    return validar_arquivo(
        RAIZ / "samples" / nome, carregar(RAIZ / "contracts" / f"{GABARITO[nome]['contrato']}.yaml")
    )


def regras_do_codigo() -> set[str]:
    """Todo nome de regra escrito em core/ e br/, lido do próprio código."""
    achadas = set()
    for caminho in [*(RAIZ / "src/portaria/core").glob("*.py"), *(RAIZ / "src/portaria/br").glob("*.py")]:
        for no in ast.walk(ast.parse(caminho.read_text(encoding="utf-8"))):
            if not isinstance(no, ast.Call):
                continue
            chamada = getattr(no.func, "id", getattr(no.func, "attr", ""))
            posicao = {"ErroValor": 0, "Aviso": 0, "anotar": 1, "Ocorrencia": 2}.get(chamada)
            argumentos = no.args[0].elts if ast.unparse(no.func) == "planilha.avisos.append" else no.args
            if ast.unparse(no.func) == "planilha.avisos.append":
                posicao = 0
            if posicao is not None and len(argumentos) > posicao:
                valor = argumentos[posicao]
                if isinstance(valor, ast.Constant) and isinstance(valor.value, str):
                    achadas.add(valor.value)
    return achadas


def test_toda_regra_do_codigo_tem_erro_plantado_no_gabarito():
    fichas = [f[tipo] for f in GABARITO.values() for tipo in ("erros", "avisos", "estrutura")]
    plantadas = {o["regra"] for lista in fichas for o in lista}
    assert len(regras_do_codigo()) > 30  # se a busca quebrar, o teste não pode passar vazio
    assert regras_do_codigo() - plantadas == set()


@pytest.mark.parametrize("nome", GABARITO)
def test_encontra_todos_os_erros_do_gabarito_e_nenhum_a_mais(nome):
    esperado, r = GABARITO[nome], conferir(nome)
    assert marcas(r.erros) == sorted((e["linha"], e["coluna"], e["regra"]) for e in esperado["erros"])
    assert marcas(r.avisos) == sorted((e["linha"], e["coluna"], e["regra"]) for e in esperado["avisos"])
    assert marcas(r.estrutura, False) == sorted((e["regra"], e["coluna"]) for e in esperado["estrutura"])
    assert r.status == esperado["status"]
    assert r.recebidas == esperado["linhas_recebidas"]
    assert r.recebidas == r.aceitas + r.quarentena
    if r.status != "REJEITADO":
        assert r.quarentena == esperado["linhas_em_quarentena"]


def test_toda_ocorrencia_explica_o_que_corrigir():
    for nome in GABARITO:
        r = conferir(nome)
        assert all(o.mensagem.endswith(".") for o in [*r.erros, *r.avisos, *r.estrutura])


@settings(max_examples=80, deadline=None)
@given(st.lists(st.tuples(st.sampled_from("abcde"), st.sampled_from(["", "1", "2", "x", "-1"])), max_size=12))
def test_a_conta_sempre_fecha(linhas):
    csv = "id;x\n" + "".join(f"{a};{b}\n" for a, b in linhas)
    for politica in ("chave_repetida: quarentena", "chave_repetida: avisar"):
        r = validar_conteudo(
            csv.encode(), "a.csv", contrato("tipo: inteiro, obrigatorio: true, min: 0", politica)
        )
        assert r.recebidas == r.aceitas + r.quarentena == len(linhas)
        assert r.aceitas == len(r.linhas)


def test_acima_da_politica_o_lote_inteiro_e_rejeitado():
    c = ler_texto(
        MINIMO.format(x="tipo: inteiro", politica="coluna_extra: avisar").replace("pct: 100", "pct: 5")
    )
    r = validar_conteudo(b"id;x\n" + b"".join(b"%d;1\n" % i for i in range(9)) + b"z;ruim\n", "a.csv", c)
    assert (r.status, r.aceitas, r.quarentena, r.linhas_com_erro) == ("REJEITADO", 0, 10, 1)
    assert r.linhas == []
    assert [o.regra for o in r.estrutura] == ["quarentena_acima_do_limite"]


def test_so_cabecalho_ou_arquivo_ilegivel_e_rejeitado_com_motivo(vendas):
    r = validar_conteudo(b"pedido_id;item;cnpj;data_venda;valor;vendedor\n", "a.csv", vendas)
    assert (r.status, [o.regra for o in r.estrutura]) == ("REJEITADO", ["sem_linhas"])
    r = validar_conteudo(b"", "a.csv", vendas)
    assert (r.status, [o.regra for o in r.estrutura]) == ("REJEITADO", ["leitura"])


def test_coluna_extra_repetida_e_opcional_ausente():
    r = validar_conteudo(b"id;x;y\n1;2;3\n", "a.csv", contrato(politica="coluna_extra: rejeitar"))
    assert (r.status, marcas(r.estrutura, False)) == ("REJEITADO", [("coluna_extra", "y")])
    r = validar_conteudo(b"id;x;X\n1;2;3\n", "a.csv", contrato())
    assert (r.status, marcas(r.estrutura, False)) == ("REJEITADO", [("coluna_repetida", "x")])
    r = validar_conteudo(b"id\n1\n", "a.csv", contrato())
    assert (r.status, marcas(r.estrutura, False)) == ("ACEITO", [("coluna_opcional_ausente", "x")])
    assert r.linhas[0].valores == ("1", None)


@pytest.mark.parametrize(
    ("x", "valor", "regra"),
    [
        ("tipo: cpf", "52998224724", "cpf_invalido"),
        ("tipo: dinheiro_ponto", "1.234,56", "dinheiro_formato"),
        ("tipo: dinheiro_br, max: 10.50", "10,51", "acima_do_maximo"),
        ("tipo: inteiro", "9223372036854775808", "inteiro_invalido"),
        ("tipo: inteiro", "1.000", "inteiro_invalido"),
        ("tipo: dinheiro_br", "99999999999999999999,00", "dinheiro_formato"),
        ("tipo: texto, valores: [SP, RJ]", "sp", "valor_fora_da_lista"),
        ("tipo: texto", "#VALOR!", "erro_excel"),
    ],
)
def test_regras_que_o_contrato_de_vendas_nao_exercita(x, valor, regra):
    r = validar_conteudo(f'id;x\n1;"{valor}"\n'.encode(), "a.csv", contrato(x))
    assert [o.regra for o in r.erros] == [regra]


def test_valor_sensivel_sai_mascarado_na_quarentena():
    r = validar_conteudo(b"id;x\n1;52998224724\n", "a.csv", contrato("tipo: cpf"))
    assert r.erros[0].valor == "***24"
    r = validar_conteudo(b"id;x\n1;segredo\n", "a.csv", contrato("tipo: inteiro, sensivel: true"))
    assert "segredo" not in repr(r.erros)


def test_politica_que_aceita_chave_repetida_avisa():
    r = validar_conteudo(b"id;x\n1;a\n1;a\n1;b\n", "a.csv", contrato(politica="chave_repetida: avisar"))
    assert (r.status, r.aceitas, [o.regra for o in r.avisos]) == ("ACEITO", 3, ["chave_repetida"] * 2)


@pytest.mark.parametrize(
    ("trecho", "troca", "mensagem"),
    [
        ("tipo: texto, apelidos", "tipo: textão, apelidos", "vendedor.tipo"),
        ("chave: [pedido_id, item]", "chave: [pedido, item]", "pedido"),
        ("chave: [pedido_id, item]", "chave: [vendedor]", "obrigatorio"),
        ("coluna: data_venda", "coluna: valor", "data"),
        ("versao: 1", "versao: 1\nversoa: 2", "versoa"),
        ('["representante"]', '["CNPJ"]', "cnpj"),
        ("contrato: vendas_mensais", "contrato: ../fora", "contrato"),
        ("valor: valor, grupos", "valor: vendedor, grupos", "vendedor"),
        ("tipo: texto, apelidos", "tipo: texto, min: 1, apelidos", "min"),
        ("politica:", "politica: [", "YAML"),
    ],
)
def test_contrato_errado_diz_onde_esta_o_erro(tmp_path, trecho, troca, mensagem):
    from portaria.amostras import Path

    texto = (Path(__file__).parents[1] / "contracts" / "vendas.yaml").read_text(encoding="utf-8")
    assert trecho in texto
    alvo = tmp_path / "c.yaml"
    alvo.write_text(texto.replace(trecho, troca), encoding="utf-8")
    with pytest.raises(ErroContrato, match=mensagem):
        carregar(alvo)


def test_apelido_so_com_simbolo_e_recusado():
    with pytest.raises(ErroContrato, match="título vazio"):
        contrato("tipo: texto, apelidos: ['#']")
