"""Chave-mestra: une por CNPJ idêntico, agrupa por raiz e sugere por nome. Toda união pode ser desfeita."""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from itertools import combinations

from portaria.core.banco import Banco
from portaria.core.carga import visao
from portaria.core.contrato import Contrato

_SUFIXOS = {"ltda", "me", "epp", "sa", "eireli", "mei", "limitada"}
_PARECIDO = 0.9
_MAX_BLOCO = 500  # acima disso, comparar par a par fica lento e só o nome igual é usado
REGRAS = {  # da mais forte para a mais fraca; é a ordem da fila
    "nome_e_municipio": "mesmo nome e município",
    "nome_parecido": "nome parecido no mesmo município",
    "nome_igual_cnpj_diferente": "mesmo nome e município, mas CNPJs de empresas diferentes",
}


class ErroChaves(Exception):
    """Decisão que não dá para tomar. A mensagem diz por quê."""


@dataclass(frozen=True)
class Cliente:
    codigo: str
    cnpj: str
    nome: str
    municipio: str


@dataclass
class Rodada:
    clientes: int = 0
    unidos: int = 0
    novas: int = 0
    sem_municipio: int = 0
    grupos: dict[str, list[str]] = field(default_factory=dict)


# --- regras puras ------------------------------------------------------------------------------


def _simples(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"\bs\s*[/.]\s*a\b", "sa", sem_acento)).split())


def normalizar_nome(nome: str) -> str:
    """Sem acento, pontuação e tipo de empresa no fim (LTDA, ME, EPP, S/A)."""
    palavras = _simples(nome).split()
    fim = len(palavras)
    while fim and palavras[fim - 1] in _SUFIXOS:
        fim -= 1
    return " ".join(palavras[:fim] or palavras)


def raiz(elos: dict[str, str], chave: str) -> str:
    """Segue as uniões ativas até o cliente principal."""
    vistos = set()
    while chave in elos and chave not in vistos:
        vistos.add(chave)
        chave = elos[chave]
    return chave


def novo_elo(elos: dict[str, str], origem: str, mestre: str) -> tuple[str, str] | None:
    """Liga raiz com raiz: não troca elo existente e não forma ciclo. None se já são o mesmo."""
    de, para = raiz(elos, origem), raiz(elos, mestre)
    return None if de == para else (de, para)


def _candidatos(clientes: list[Cliente]) -> list[tuple[Cliente, Cliente, str, int]]:
    blocos: dict[str, list[tuple[Cliente, str]]] = defaultdict(list)
    for c in clientes:
        if c.municipio.strip():
            blocos[_simples(c.municipio)].append((c, normalizar_nome(c.nome)))
    saida = []
    for bloco in blocos.values():
        if len(bloco) <= _MAX_BLOCO:
            pares = combinations(bloco, 2)
        else:
            iguais = defaultdict(list)
            for item in bloco:
                iguais[item[1]].append(item)
            pares = (p for grupo in iguais.values() for p in combinations(grupo, 2))
        for (a, nome_a), (b, nome_b) in pares:
            if a.cnpj and b.cnpj and a.cnpj[:8] == b.cnpj[:8]:
                continue  # matriz e filial: agrupa, não funde
            nota = 1.0 if nome_a == nome_b else _semelhanca(nome_a, nome_b)
            if nota < _PARECIDO:
                continue
            if a.cnpj and b.cnpj:
                if nota < 1:
                    continue  # nome só parecido e CNPJ de outra empresa: não há motivo para perguntar
                regra = "nome_igual_cnpj_diferente"
            else:
                regra = "nome_e_municipio" if nota == 1 else "nome_parecido"
            saida.append((a, b, regra, round(nota * 100)))
    return saida


def _semelhanca(a: str, b: str) -> float:
    comparador = SequenceMatcher(None, a, b)
    return comparador.ratio() if comparador.real_quick_ratio() >= _PARECIDO else 0.0


def _principal(a: Cliente, b: Cliente) -> tuple[Cliente, Cliente]:
    """(origem, mestre): fica quem tem CNPJ; empate, o menor código."""
    mestre, origem = sorted((a, b), key=lambda c: (not c.cnpj, c.codigo))
    return origem, mestre


# --- banco -------------------------------------------------------------------------------------


def _agora() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _clientes(banco: Banco, contrato: Contrato) -> list[Cliente]:
    regras = contrato.chaves
    if not regras:
        raise ErroChaves(
            f"O contrato {contrato.contrato} não declara chaves (codigo, cnpj, nome, municipio)."
        )
    origem = visao(contrato.contrato)
    if not banco.colunas(origem):
        raise ErroChaves(f"Nenhum lote de {contrato.contrato} foi gravado ainda.")
    colunas = ", ".join(
        f'CAST("{getattr(regras, campo)}" AS TEXT) AS {campo}'
        for campo in ("codigo", "cnpj", "nome", "municipio")
    )
    linhas = banco.consultar(f'SELECT {colunas} FROM "{origem}" ORDER BY 1')
    return [Cliente(x["codigo"], x["cnpj"] or "", x["nome"] or "", x["municipio"] or "") for x in linhas]


def _elos(banco: Banco, contrato: Contrato) -> dict[str, str]:
    linhas = banco.consultar(
        "SELECT chave_origem, chave_mestre FROM de_para WHERE contrato = ? AND ativo = 1",
        (contrato.contrato,),
    )
    return {x["chave_origem"]: x["chave_mestre"] for x in linhas}


def mestres(banco: Banco, contrato: Contrato) -> dict[str, str]:
    """Quem foi unido a quem, já resolvido até o cliente principal."""
    elos = _elos(banco, contrato)
    return {chave: raiz(elos, chave) for chave in elos}


def _publicar(banco: Banco, contrato: Contrato) -> None:
    """Refaz `chave_final`, a tabela pronta para o Power BI juntar."""
    banco.executar("DELETE FROM chave_final WHERE contrato = ?", (contrato.contrato,))
    banco.varios(
        "INSERT INTO chave_final (contrato, chave_origem, chave_mestre) VALUES (?, ?, ?)",
        [(contrato.contrato, *par) for par in mestres(banco, contrato).items()],
    )


def _unir(
    banco: Banco, contrato: Contrato, elo: tuple[str, str], regra: str, por: str, sugestao: int | None
) -> int:
    return banco.executar(
        "INSERT INTO de_para (contrato, chave_origem, chave_mestre, regra, decidido_por, decidido_em, ativo, "
        "sugestao_id) VALUES (?, ?, ?, ?, ?, ?, 1, ?) RETURNING id",
        (contrato.contrato, *elo, regra, por, _agora(), sugestao),
    ).fetchone()["id"]


def sugerir(banco: Banco, contrato: Contrato) -> Rodada:
    """Une CNPJs idênticos e põe na fila os nomes parecidos que ainda não foram decididos."""
    clientes = _clientes(banco, contrato)
    rodada = Rodada(len(clientes), sem_municipio=sum(not c.municipio.strip() for c in clientes))
    por_cnpj, por_raiz = defaultdict(list), defaultdict(list)
    for c in clientes:
        if c.cnpj:
            por_cnpj[c.cnpj].append(c.codigo)
            por_raiz[c.cnpj[:8]].append(c)
    rodada.grupos = {
        r: sorted(c.codigo for c in grupo)
        for r, grupo in por_raiz.items()
        if len({c.cnpj for c in grupo}) > 1
    }
    with banco.transacao():
        elos = _elos(banco, contrato)
        desfeitas = {
            (x["chave_origem"], x["chave_mestre"])
            for x in banco.consultar(
                "SELECT chave_origem, chave_mestre FROM de_para WHERE contrato = ? AND ativo = 0",
                (contrato.contrato,),
            )
        }
        for codigos in por_cnpj.values():
            for codigo in codigos[1:]:
                elo = novo_elo(elos, codigo, codigos[0])
                if elo and elo not in desfeitas:  # quem desfez uma união não quer que ela volte sozinha
                    _unir(banco, contrato, elo, "cnpj_identico", "regra", None)
                    elos[elo[0]] = elo[1]
                    rodada.unidos += 1
        conhecidas = {
            frozenset((x["origem"], x["mestre"]))
            for x in banco.consultar(
                "SELECT origem, mestre FROM sugestao WHERE contrato = ?", (contrato.contrato,)
            )
        }
        principais = [c for c in clientes if raiz(elos, c.codigo) == c.codigo]
        for a, b, regra, nota in _candidatos(principais):
            origem, mestre = _principal(a, b)
            if frozenset((a.codigo, b.codigo)) in conhecidas:
                continue
            banco.executar(
                "INSERT INTO sugestao (contrato, origem, mestre, regra, nota, status, criada_em) "
                "VALUES (?, ?, ?, ?, ?, 'pendente', ?)",
                (contrato.contrato, origem.codigo, mestre.codigo, regra, nota, _agora()),
            )
            rodada.novas += 1
        _publicar(banco, contrato)
    return rodada


def pendentes(banco: Banco, contrato: Contrato) -> list[dict]:
    """Fila de revisão, da pista mais forte para a mais fraca, com os dois cadastros lado a lado."""
    dados = {c.codigo: c for c in _clientes(banco, contrato)}
    elos = _elos(banco, contrato)
    fila = banco.consultar(
        "SELECT id, origem, mestre, regra, nota FROM sugestao WHERE contrato = ? AND status = 'pendente' ORDER BY id",
        (contrato.contrato,),
    )
    fila = [
        s | {"cliente_origem": dados[s["origem"]], "cliente_mestre": dados[s["mestre"]]}
        for s in fila
        if s["origem"] in dados
        and s["mestre"] in dados
        and raiz(elos, s["origem"]) != raiz(elos, s["mestre"])
    ]
    return sorted(fila, key=lambda s: (list(REGRAS).index(s["regra"]), -s["nota"], s["id"]))


def decidir(banco: Banco, contrato: Contrato, sugestao_id: int, *, unir: bool, por: str) -> int | None:
    """Aprova ou recusa. Devolve o número da união, para poder desfazer."""
    with banco.transacao():
        s = banco.consultar(
            "SELECT * FROM sugestao WHERE id = ? AND contrato = ?", (sugestao_id, contrato.contrato)
        )
        if not s:
            raise ErroChaves(f"Sugestão {sugestao_id} não existe em {contrato.contrato}.")
        if s[0]["status"] != "pendente":
            raise ErroChaves(f"Sugestão {sugestao_id} já foi decidida. Para voltar atrás, desfaça a união.")
        banco.executar(
            "UPDATE sugestao SET status = ? WHERE id = ?", ("aprovada" if unir else "recusada", sugestao_id)
        )
        elo = novo_elo(_elos(banco, contrato), s[0]["origem"], s[0]["mestre"]) if unir else None
        decisao = _unir(banco, contrato, elo, s[0]["regra"], por, sugestao_id) if elo else None
        _publicar(banco, contrato)
    return decisao


def desfazer(banco: Banco, contrato: Contrato, decisao_id: int) -> dict:
    """Desliga uma união. O registro fica, inativo, e a sugestão volta para a fila."""
    with banco.transacao():
        d = banco.consultar(
            "SELECT * FROM de_para WHERE id = ? AND contrato = ?", (decisao_id, contrato.contrato)
        )
        if not d:
            raise ErroChaves(f"União {decisao_id} não existe em {contrato.contrato}.")
        if not d[0]["ativo"]:
            raise ErroChaves(f"União {decisao_id} já foi desfeita.")
        banco.executar("UPDATE de_para SET ativo = 0 WHERE id = ?", (decisao_id,))
        if d[0]["sugestao_id"]:
            banco.executar("UPDATE sugestao SET status = 'pendente' WHERE id = ?", (d[0]["sugestao_id"],))
        _publicar(banco, contrato)
    return d[0]


def decisoes(banco: Banco, contrato: Contrato) -> list[dict]:
    return banco.consultar(
        "SELECT * FROM de_para WHERE contrato = ? ORDER BY decidido_em DESC, id DESC", (contrato.contrato,)
    )


# --- medição -----------------------------------------------------------------------------------


@dataclass
class Medida:
    certas: int = 0
    total: int = 0

    @property
    def precisao(self) -> float:
        return self.certas / self.total if self.total else 1.0


def medir(banco: Banco, contrato: Contrato, mesmo_cliente: list[list[str]]) -> dict[str, Medida]:
    """Compara uniões e sugestões com o rótulo. `cobertura` = pares verdadeiros achados por alguma regra."""
    dono = {codigo: i for i, grupo in enumerate(mesmo_cliente) for codigo in grupo}
    medidas: dict[str, Medida] = defaultdict(Medida)
    elos = _elos(banco, contrato)
    ligacoes = dict(elos)
    propostas = [
        (d["chave_origem"], d["chave_mestre"], d["regra"]) for d in decisoes(banco, contrato) if d["ativo"]
    ]
    propostas += [(s["origem"], s["mestre"], s["regra"]) for s in pendentes(banco, contrato)]
    for a, b, regra in propostas:
        certa = a in dono and dono[a] == dono.get(b)
        medidas[regra].total += 1
        medidas[regra].certas += certa
        if certa and (elo := novo_elo(ligacoes, a, b)):
            ligacoes[elo[0]] = elo[1]
    for grupo in mesmo_cliente:
        for codigo in grupo[1:]:
            medidas["cobertura"].total += 1
            medidas["cobertura"].certas += raiz(ligacoes, codigo) == raiz(ligacoes, grupo[0])
    return dict(medidas)
