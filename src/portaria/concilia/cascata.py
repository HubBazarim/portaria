"""Conciliação: explica total_B - total_A chave a chave. O que sobrar aparece, nunca é escondido."""

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Set
from dataclasses import dataclass, field

from portaria.core.banco import Banco
from portaria.core.carga import chaves_retidas, coluna_fisica, colunas_novas, rotulo_chave, tabela
from portaria.core.contrato import Contrato
from portaria.core.devolutiva import reais, sinal

# A ordem é fixa: cada pedaço da diferença cai na primeira categoria que o explica.
CATEGORIAS = {
    "saiu": "estava no primeiro lote e não veio no segundo",
    "entrou": "só existe no segundo lote",
    "em quarentena": "veio nos dois lotes, mas em um deles está em quarentena",
    "duplicidade": "mesma linha repetida mais ou menos vezes",
    "valor alterado": "mesma chave, valor diferente",
    "fora do mês comparado": "a data entrou ou saiu do período comparado",
}
LinhaValor = tuple[object, int, str]  # (chave, centavos, mês)


class ErroConciliacao(Exception):
    """Comparação que não faz sentido. A mensagem diz por quê."""


@dataclass
class Passo:
    valor: int = 0
    chaves: int = 0


@dataclass(frozen=True)
class Detalhe:
    chave: str
    categoria: str
    valor: int


@dataclass
class Conciliacao:
    lote_a: dict
    lote_b: dict
    periodo: str | None
    total_a: int
    total_b: int
    passos: dict[str, Passo]
    detalhes: list[Detalhe] = field(default_factory=list)
    grupos: list[tuple[str, int, int]] = field(default_factory=list)

    @property
    def diferenca(self) -> int:
        return self.total_b - self.total_a

    @property
    def nao_explicado(self) -> int:
        return self.diferenca - sum(p.valor for p in self.passos.values())

    @property
    def grupos_mudados(self) -> list[tuple[str, int, int]]:
        return [g for g in self.grupos if g[1] != g[2]]

    @property
    def barras(self) -> list[dict]:
        """Barras flutuantes em % da largura. O zero é o total do primeiro lote."""
        passos = [(nome, p.valor, p.chaves) for nome, p in self.passos.items()]
        passos.append(("não explicado", self.nao_explicado, None))
        acumulado, posicoes = 0, []
        for _, valor, _ in passos:
            posicoes.append((acumulado, acumulado + valor))
            acumulado += valor
        limites = [0, *(x for par in posicoes for x in par)]
        menor, faixa = min(limites), (max(limites) - min(limites)) or 1
        return [
            {
                "nome": nome,
                "valor": valor,
                "chaves": chaves,
                "explicacao": CATEGORIAS.get(nome, "sobra que nenhuma categoria explica"),
                "esquerda": round((min(de, ate) - menor) * 100 / faixa, 2),
                "largura": round(abs(valor) * 100 / faixa, 2),
                "zero": round(-menor * 100 / faixa, 2),
            }
            for (nome, valor, chaves), (de, ate) in zip(passos, posicoes, strict=True)
        ]


def classificar(
    a: Iterable[LinhaValor],
    b: Iterable[LinhaValor],
    janela: str | None = None,
    detalhes: list[Detalhe] | None = None,
    retidas: tuple[Set, Set] = (frozenset(), frozenset()),
    rotulo: Callable[[object], str] = str,
) -> dict[str, Passo]:
    """Soma das categorias = total de b menos total de a, na janela (um mês, ou tudo).

    `retidas`: chaves que vieram em cada lote, mas ficaram em quarentena.
    """
    lados: tuple[dict, dict] = (defaultdict(list), defaultdict(list))
    for destino, linhas in zip(lados, (a, b), strict=True):
        for chave, valor, mes in linhas:
            destino[chave].append((valor, janela is None or mes == janela))
    passos = {nome: Passo() for nome in CATEGORIAS}

    def somar(categoria: str, chave, valor: int, contar: bool = False) -> None:
        if valor or contar:  # uma venda de valor zero que saiu também precisa aparecer
            passos[categoria].valor += valor
            passos[categoria].chaves += 1
            if detalhes is not None:
                detalhes.append(Detalhe(rotulo(chave), categoria, valor))

    for chave in lados[0].keys() | lados[1].keys():
        antes, depois = lados[0].get(chave, []), lados[1].get(chave, [])
        if not any(dentro for _, dentro in (*antes, *depois)):
            continue
        na_janela = sum(v for v, dentro in depois if dentro) - sum(v for v, dentro in antes if dentro)
        if not depois:
            somar("em quarentena" if chave in retidas[1] else "saiu", chave, na_janela, contar=True)
        elif not antes:
            somar("em quarentena" if chave in retidas[0] else "entrou", chave, na_janela, contar=True)
        else:
            # Primeiro o que mudou no valor da chave, em qualquer mês; o resto é mudança de mês.
            no_valor = sum(v for v, _ in depois) - sum(v for v, _ in antes)
            repetiu = _so_repeticao([v for v, _ in antes], [v for v, _ in depois])
            somar("duplicidade" if repetiu else "valor alterado", chave, no_valor, contar=repetiu)
            somar("fora do mês comparado", chave, na_janela - no_valor)
    return passos


def _so_repeticao(antes: list[int], depois: list[int]) -> bool:
    """Os valores são os mesmos; só mudou quantas vezes aparecem."""
    return Counter(antes) != Counter(depois) and set(antes) == set(depois)


def comparar(banco: Banco, contrato: Contrato, a: int, b: int, periodo: str | None = None) -> Conciliacao:
    _conferir_contrato(contrato, periodo)
    lote_a, lote_b = _lote(banco, contrato, a), _lote(banco, contrato, b)
    _conferir_colunas(banco, contrato)
    detalhes: list[Detalhe] = []
    passos = classificar(
        _linhas(banco, contrato, a),
        _linhas(banco, contrato, b),
        periodo,
        detalhes,
        (chaves_retidas(banco, a), chaves_retidas(banco, b)),
        lambda chave: rotulo_chave(contrato, chave),
    )
    detalhes.sort(key=lambda d: (-abs(d.valor), d.chave, d.categoria))
    # Os totais vêm de outra consulta, de propósito: se a classificação errar, a sobra aparece.
    return Conciliacao(
        lote_a,
        lote_b,
        periodo,
        _total(banco, contrato, a, periodo),
        _total(banco, contrato, b, periodo),
        passos,
        detalhes,
        _por_grupo(banco, contrato, a, b, periodo),
    )


def _conferir_contrato(contrato: Contrato, periodo: str | None = None) -> None:
    if not contrato.conciliacao:
        raise ErroConciliacao(f"O contrato {contrato.contrato} não declara conciliacao (qual coluna somar).")
    if not contrato.chave:
        raise ErroConciliacao(
            f"O contrato {contrato.contrato} não declara chave. Sem ela não há como parear linhas."
        )
    if periodo is not None:
        if not contrato.periodo:
            raise ErroConciliacao(f"O contrato {contrato.contrato} não declara periodo.")
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", periodo):
            raise ErroConciliacao(f"Período '{periodo}' inválido. Use AAAA-MM, como 2027-01.")


def _conferir_colunas(banco: Banco, contrato: Contrato) -> None:
    usadas = [*contrato.chave, contrato.conciliacao.valor, *contrato.conciliacao.grupos]
    usadas += [contrato.periodo.coluna] if contrato.periodo else []
    if novas := colunas_novas(banco, contrato, usadas):
        raise ErroConciliacao(
            f"A coluna '{novas[0]}' é nova no contrato e os lotes gravados não a têm. Carregue um arquivo com ela "
            "antes de comparar."
        )


def _lote(banco: Banco, contrato: Contrato, lote_id: int) -> dict:
    achado = banco.consultar("SELECT * FROM lote WHERE id = ?", (lote_id,))
    if not achado:
        raise ErroConciliacao(f"Lote {lote_id} não existe. Veja os números em: portaria historico.")
    if achado[0]["contrato"] != contrato.contrato:
        raise ErroConciliacao(
            f"O lote {lote_id} é do contrato {achado[0]['contrato']}, não de {contrato.contrato}."
        )
    if achado[0]["status"] == "REJEITADO":
        raise ErroConciliacao(f"O lote {lote_id} foi recusado e não tem linhas para comparar.")
    return achado[0]


def _mes(contrato: Contrato) -> str:
    return f"COALESCE(substr(\"{contrato.periodo.coluna}\", 1, 7), '')" if contrato.periodo else "''"


def _valor(contrato: Contrato) -> str:
    return f'COALESCE("{coluna_fisica(contrato, contrato.conciliacao.valor)}", 0)'


def _linhas(banco: Banco, contrato: Contrato, lote_id: int) -> list[LinhaValor]:
    chave = ", ".join(f'"{coluna_fisica(contrato, c)}" AS k{i}' for i, c in enumerate(contrato.chave))
    linhas = banco.executar(
        f'SELECT {_valor(contrato)} AS v, {_mes(contrato)} AS m, {chave} FROM "{tabela(contrato.contrato)}" '
        "WHERE _lote_id = ?",
        (lote_id,),
    )
    nomes = [f"k{i}" for i in range(len(contrato.chave))]
    return [(tuple(str(x[n]) for n in nomes), x["v"], x["m"]) for x in linhas]


def _filtro(contrato: Contrato, periodo: str | None) -> tuple[str, tuple]:
    return (f" AND {_mes(contrato)} = ?", (periodo,)) if periodo else ("", ())


def _total(banco: Banco, contrato: Contrato, lote_id: int, periodo: str | None) -> int:
    filtro, valores = _filtro(contrato, periodo)
    soma = banco.consultar(
        f'SELECT COALESCE(SUM({_valor(contrato)}), 0) AS s FROM "{tabela(contrato.contrato)}" '
        f"WHERE _lote_id = ?{filtro}",
        (lote_id, *valores),
    )
    return int(soma[0]["s"])


def _por_grupo(
    banco: Banco, contrato: Contrato, a: int, b: int, periodo: str | None
) -> list[tuple[str, int, int]]:
    filtro, valores = _filtro(contrato, periodo)
    saida = []
    for grupo in contrato.conciliacao.grupos:
        coluna = f"COALESCE(CAST(\"{coluna_fisica(contrato, grupo)}\" AS TEXT), '(vazio)')"
        somas: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for i, lote_id in enumerate((a, b)):
            for x in banco.consultar(
                f'SELECT {coluna} AS g, SUM({_valor(contrato)}) AS s FROM "{tabela(contrato.contrato)}" '
                f"WHERE _lote_id = ?{filtro} GROUP BY 1",
                (lote_id, *valores),
            ):
                somas[x["g"]][i] = int(x["s"])
        saida += [(f"{grupo}: {nome}", *par) for nome, par in sorted(somas.items())]
    return saida


def em_quarentena(lote: dict) -> str:
    """'2 linhas em quarentena (R$ 10,00)', ou vazio. O total comparado não inclui essas linhas."""
    n, valor = lote["quarentena"], lote["valor_retido"]
    if not n:
        return ""
    return f"{n} linha{'s' * (n > 1)} em quarentena" + (f" ({reais(valor)})" if valor is not None else "")


def texto(c: Conciliacao) -> str:
    onde = f" em {c.periodo}" if c.periodo else ""
    fora_a, fora_b = (f", fora {q}" if (q := em_quarentena(x)) else "" for x in (c.lote_a, c.lote_b))
    linhas = [f"Lote {c.lote_a['id']} ({c.lote_a['arquivo']}){onde}: {reais(c.total_a)}{fora_a}"]
    for nome, p in c.passos.items():
        chaves = "1 chave" if p.chaves == 1 else f"{p.chaves} chaves"
        linhas.append(f"  {nome}: {sinal(p.valor)} ({chaves})")
    linhas.append(f"  não explicado: {sinal(c.nao_explicado)}")
    linhas.append(f"Lote {c.lote_b['id']} ({c.lote_b['arquivo']}){onde}: {reais(c.total_b)}{fora_b}")
    linhas.append(f"Diferença: {sinal(c.diferenca)}")
    return "\n".join(linhas)


# --- contra um total informado -----------------------------------------------------------------


@dataclass(frozen=True)
class ContraTotal:
    lote: dict
    total_lote: int
    informado: int
    hipoteses: list[str]

    @property
    def diferenca(self) -> int:
        return self.informado - self.total_lote


def comparar_total(banco: Banco, contrato: Contrato, lote_id: int, informado: int) -> ContraTotal:
    """Sem o detalhe do outro lado não há explicação, só a diferença e pistas para investigar."""
    _conferir_contrato(contrato)
    lote = _lote(banco, contrato, lote_id)
    _conferir_colunas(banco, contrato)
    total = _total(banco, contrato, lote_id, None)
    diferenca, pistas = informado - total, []
    if diferenca == 0:
        return ContraTotal(lote, total, informado, [])
    if lote["quarentena"] and lote["valor_retido"] == diferenca:
        pistas.append(f"é o valor exato das {lote['quarentena']} linhas em quarentena")
    iguais = banco.consultar(
        f'SELECT _linha FROM "{tabela(contrato.contrato)}" WHERE _lote_id = ? AND {_valor(contrato)} = ? '
        "ORDER BY _linha LIMIT 4",
        (lote_id, abs(diferenca)),
    )
    if iguais:
        onde = ", ".join(f"linha {x['_linha']}" for x in iguais[:3]) + (
            " e outras" if len(iguais) > 3 else ""
        )
        motivo = (
            "pode estar faltando uma igual"
            if diferenca > 0
            else "ela pode não ter sido somada no total informado"
        )
        pistas.append(f"é o valor exato de {onde}: {motivo}")
    for periodo in banco.consultar(
        "SELECT periodo FROM registro_lote WHERE lote_id = ? AND grupo = '' AND metrica = 'soma_centavos' "
        "AND valor = ? ORDER BY periodo",
        (lote_id, informado),
    ):
        pistas.append(f"o total informado é o do período {periodo['periodo']}, não o do lote todo")
    if diferenca % 9 == 0:
        pistas.append(
            "é múltipla de 9 centavos, comum quando dois algarismos trocam de lugar (pista fraca: 1 em 9)"
        )
    return ContraTotal(lote, total, informado, pistas)


def texto_total(c: ContraTotal) -> str:
    linhas = [
        f"Lote {c.lote['id']} ({c.lote['arquivo']}): {reais(c.total_lote)}",
        f"Total informado: {reais(c.informado)}",
        f"Diferença: {sinal(c.diferenca)}",
    ]
    if c.hipoteses:
        linhas += ["Hipóteses, não conclusões. A diferença:", *(f"  - {h}" for h in c.hipoteses)]
    elif c.diferenca:
        linhas.append("Nenhuma hipótese simples se encaixa. Peça o detalhe a quem informou o total.")
    return "\n".join(linhas)
