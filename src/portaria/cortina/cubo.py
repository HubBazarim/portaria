"""O que pode sair do banco: somas de grupos com 10 ou mais registros, e mais nada.

O cubo mais detalhado (todas as dimensões juntas) é calculado uma vez, e as células pequenas são
descartadas ali. Toda resposta é soma das células que sobraram. Por isso, subtrair uma resposta de
outra nunca isola um grupo menor: ele não entrou em nenhuma das duas.
"""

import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from portaria.core.banco import Banco
from portaria.core.carga import coluna_fisica, colunas_novas, visao
from portaria.core.contrato import DINHEIRO, Contrato

MINIMO = 10
_MAX_ROTULO = 60


class ErroCortina(Exception):
    """Pedido fora do permitido. A mensagem não repete o que o agente mandou."""


@dataclass(frozen=True)
class Bruta:
    rotulos: tuple[str, ...]
    registros: int
    somas: dict[str, tuple[int, int]]  # métrica -> (quantos têm valor, soma)


@dataclass(frozen=True)
class Cubo:
    dimensoes: tuple[str, ...]
    tipos: dict[str, str]  # métrica -> tipo da coluna
    celulas: tuple[Bruta, ...]
    parcial: bool
    meses: frozenset[str] = frozenset()  # dimensões de data, sempre reduzidas ao mês

    @property
    def metricas(self) -> list[str]:
        return ["registros", *(f"{op}_{coluna}" for coluna in self.tipos for op in ("soma", "media"))]

    @property
    def registros(self) -> int:
        return sum(c.registros for c in self.celulas)

    def em_reais(self, coluna: str) -> bool:
        return self.tipos.get(coluna) in DINHEIRO

    def valores(self, dimensao: str) -> list[str]:
        i = self.dimensoes.index(dimensao)
        return sorted({c.rotulos[i] for c in self.celulas})


def limpar_rotulo(texto: str) -> str:
    """O rótulo veio de uma planilha: tira controles e corta o tamanho."""
    visivel = "".join(" " if unicodedata.category(c).startswith("C") else c for c in texto)
    return " ".join(visivel.split())[:_MAX_ROTULO].strip() or "(vazio)"


def liberar(
    dimensoes: tuple[str, ...],
    tipos: dict[str, str],
    brutas: list[Bruta],
    meses: frozenset[str] = frozenset(),
) -> Cubo:
    """Junta rótulos que ficaram iguais depois da limpeza e descarta o que tem menos de MINIMO."""
    juntas: dict[tuple[str, ...], list[Bruta]] = defaultdict(list)
    for b in brutas:
        juntas[tuple(limpar_rotulo(r) for r in b.rotulos)].append(b)
    celulas, parcial = [], False
    for rotulos, partes in sorted(juntas.items()):
        registros = sum(p.registros for p in partes)
        if registros < MINIMO:
            parcial = True
            continue
        somas = {}
        for coluna in tipos:
            com_valor = sum(p.somas[coluna][0] for p in partes)
            if com_valor >= MINIMO:  # um valor solitário entre vazios também é um grupo pequeno
                somas[coluna] = (com_valor, sum(p.somas[coluna][1] for p in partes))
            elif com_valor:
                parcial = True
        celulas.append(Bruta(rotulos, registros, somas))
    return Cubo(dimensoes, tipos, tuple(celulas), parcial, meses)


def montar(banco: Banco, contrato: Contrato) -> Cubo:
    """Única consulta aos dados. Os nomes vêm do contrato; nada que o agente escreve chega aqui."""
    regras = contrato.cortina
    # Coluna nova no contrato, ainda sem dado gravado, não é oferecida: responder 0,00 seria inventar.
    novas = set(colunas_novas(banco, contrato, [*regras.dimensoes, *regras.metricas]))
    dimensoes = tuple(d for d in regras.dimensoes if d not in novas)
    tipos = {m: contrato.colunas[m].tipo for m in regras.metricas if m not in novas}
    meses = frozenset(d for d in dimensoes if contrato.colunas[d].tipo == "data")
    partes = []
    for i, d in enumerate(dimensoes):
        texto = f'CAST("{d}" AS TEXT)'
        if d in meses:  # na visão do PostgreSQL a data é DATE; no SQLite é texto ISO
            texto = f"to_char(\"{d}\", 'YYYY-MM')" if banco.postgres else f'substr("{d}", 1, 7)'
        partes.append(f"COALESCE({texto}, '') AS d{i}")
    for i, m in enumerate(tipos):
        coluna = f'"{coluna_fisica(contrato, m)}"'
        partes.append(f"COUNT({coluna}) AS n{i}, COALESCE(SUM({coluna}), 0) AS s{i}")
    grupos = ", ".join(str(i + 1) for i in range(len(dimensoes)))
    linhas = banco.consultar(
        f'SELECT {", ".join(partes)}, COUNT(*) AS n FROM "{visao(contrato.contrato)}" GROUP BY {grupos}'
    )
    return liberar(
        dimensoes,
        tipos,
        [
            Bruta(
                tuple(x[f"d{i}"] for i in range(len(dimensoes))),
                int(x["n"]),
                {m: (int(x[f"n{i}"]), int(x[f"s{i}"])) for i, m in enumerate(tipos)},
            )
            for x in linhas
        ],
        meses,
    )


def agregar(cubo: Cubo, metrica: str, por: list[str], filtros: dict[str, str]) -> list[dict]:
    if metrica not in cubo.metricas:
        raise ErroCortina(f"Métrica não permitida. Use uma destas: {', '.join(cubo.metricas)}.")
    if len(set(por)) != len(por) or not {*por, *filtros} <= set(cubo.dimensoes):
        raise ErroCortina(f"Dimensão repetida ou não permitida. Use destas: {', '.join(cubo.dimensoes)}.")
    operacao, _, coluna = metrica.partition("_")
    posicao = {d: i for i, d in enumerate(cubo.dimensoes)}
    escolhas = {posicao[d]: limpar_rotulo(v) for d, v in filtros.items()}
    grupos: dict[tuple[str, ...], list[int]] = defaultdict(lambda: [0, 0, 0])
    for c in cubo.celulas:
        if any(c.rotulos[i] != v for i, v in escolhas.items()) or (coluna and coluna not in c.somas):
            continue
        g = grupos[tuple(c.rotulos[posicao[d]] for d in por)]
        com_valor, soma = c.somas[coluna] if coluna else (c.registros, c.registros)
        for i, parcela in enumerate((c.registros, com_valor, soma)):
            g[i] += parcela
    casas = Decimal("0.01")
    saida = []
    for rotulos, (registros, com_valor, soma) in sorted(grupos.items()):
        valor = Decimal(soma) / 100 if cubo.em_reais(coluna) else Decimal(soma)
        if operacao == "media":
            valor = (valor / com_valor).quantize(casas)
        elif cubo.em_reais(coluna):
            valor = valor.quantize(casas)
        saida.append(
            {"grupo": dict(zip(por, rotulos, strict=True)), "registros": registros, "valor": f"{valor:f}"}
        )
    return saida
