"""Chave-mestra: une por CNPJ idêntico, agrupa por raiz e sugere por nome. Toda união pode ser desfeita.

O banco guarda os pares decididos, nunca o resultado. Os grupos são calculados a partir dos pares em vigor: por
isso, a ordem das decisões não importa. Desfazer uma união separa o par, e reabrir a separação devolve a pergunta.
"""

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from itertools import combinations

from portaria.core.banco import Banco
from portaria.core.carga import colunas_novas, visao
from portaria.core.contrato import Contrato

_SUFIXOS = {"ltda", "me", "epp", "sa", "eireli", "mei", "limitada"}
_PARECIDO = 0.9
_MAX_BLOCO = 500  # acima disso, comparar par a par fica lento e só o nome igual é usado
REGRAS = {  # a ordem da fila: primeiro o que mexeu em uma união, depois da pista mais forte para a mais fraca
    "cnpj_mudou": "estavam unidos pelo mesmo CNPJ, e agora os CNPJs são diferentes",
    "cnpj_identico": "mesmo CNPJ, mas alguém já separou cadastros deste CNPJ",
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
    municipios_grandes: int = 0  # neles só o nome igual é comparado
    desligadas: int = 0  # uniões automáticas cujo CNPJ mudou
    a_rever: list[dict] = field(default_factory=list)  # uniões de pessoas que os CNPJs de hoje contradizem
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


def agrupar(pares: Iterable[tuple[str, str]]) -> dict[str, set[str]]:
    """Cada código aponta para o conjunto de todos os que estão ligados a ele, mesmo por meio de outros."""
    grupo: dict[str, set[str]] = {}
    for a, b in pares:
        junto = grupo.get(a, {a}) | grupo.get(b, {b})
        for codigo in junto:
            grupo[codigo] = junto
    return grupo


class Mapa:
    """As decisões em vigor: quem está junto e quem não pode ficar junto."""

    def __init__(self, clientes: list[Cliente], pares: Iterable[tuple[str, str]], separados: set[frozenset]):
        self._cnpj = {c.codigo: c.cnpj for c in clientes}
        self._separados = separados
        self.grupo = agrupar(pares)

    def de(self, codigo: str) -> set[str]:
        return self.grupo.get(codigo, {codigo})

    def mestre(self, codigo: str) -> str:
        """Fica quem ainda está no cadastro e tem CNPJ; empate, o menor código."""
        return min(self.de(codigo), key=lambda c: (c not in self._cnpj, not self._cnpj.get(c), c))

    def juntar(self, a: str, b: str) -> None:
        junto = self.de(a) | self.de(b)
        for codigo in junto:
            self.grupo[codigo] = junto

    def filiais(self, a: str, b: str) -> bool:
        x, y = self._cnpj.get(a), self._cnpj.get(b)
        return bool(x and y and x != y and x[:8] == y[:8])

    def conflito(self, a: str, b: str) -> tuple[str, str] | None:
        """O par que não pode ficar junto e ficaria, se a e b fossem unidos."""
        proprio = frozenset((a, b))
        for x in sorted(self.de(a)):
            for y in sorted(self.de(b)):
                par = frozenset((x, y))
                if self.filiais(x, y) or (par in self._separados and par != proprio):
                    return tuple(sorted(par))
        return None

    def em_duvida(self, codigos: list[str]) -> bool:
        """Alguém já separou cadastros deste conjunto, ou dos que vêm junto com eles."""
        todos = sorted(set().union(*(self.de(c) for c in codigos)))
        return any(
            self.filiais(x, y) or frozenset((x, y)) in self._separados for x, y in combinations(todos, 2)
        )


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
    if novas := colunas_novas(banco, contrato, (regras.codigo, regras.cnpj, regras.nome, regras.municipio)):
        raise ErroChaves(f"A coluna '{novas[0]}' é nova no contrato. Carregue um arquivo com ela antes.")
    colunas = ", ".join(
        f'CAST("{getattr(regras, campo)}" AS TEXT) AS {campo}'
        for campo in ("codigo", "cnpj", "nome", "municipio")
    )
    linhas = banco.consultar(f'SELECT {colunas} FROM "{origem}" ORDER BY 1')
    return [Cliente(x["codigo"], x["cnpj"] or "", x["nome"] or "", x["municipio"] or "") for x in linhas]


def _mapa(banco: Banco, contrato: Contrato, clientes: list[Cliente] | None = None) -> Mapa:
    pares = banco.consultar(
        "SELECT chave_origem AS a, chave_mestre AS b, ativo FROM de_para WHERE contrato = ? "
        "AND (ativo = 1 OR separa = 1) ORDER BY id",
        (contrato.contrato,),
    )
    ativos = [(x["a"], x["b"]) for x in pares if x["ativo"]]
    separados = {frozenset((x["a"], x["b"])) for x in pares} - {frozenset(par) for par in ativos}
    separados |= {frozenset((x["origem"], x["mestre"])) for x in recusas(banco, contrato)}
    return Mapa(_clientes(banco, contrato) if clientes is None else clientes, ativos, separados)


def mestres(banco: Banco, contrato: Contrato) -> dict[str, str]:
    """Quem foi unido a quem, já resolvido até o cliente principal."""
    mapa = _mapa(banco, contrato)
    return {codigo: m for codigo in sorted(mapa.grupo) if (m := mapa.mestre(codigo)) != codigo}


def publicar(banco: Banco, contrato: Contrato) -> None:
    """Refaz `chave_final` depois de uma carga: cliente que saiu do cadastro não pode ser o principal."""
    r = contrato.chaves
    if r and not colunas_novas(banco, contrato, (r.codigo, r.cnpj, r.nome, r.municipio)):
        _publicar(banco, contrato)


def _publicar(banco: Banco, contrato: Contrato) -> None:
    """Refaz `chave_final`, a tabela pronta para o Power BI juntar."""
    banco.executar("DELETE FROM chave_final WHERE contrato = ?", (contrato.contrato,))
    banco.varios(
        "INSERT INTO chave_final (contrato, chave_origem, chave_mestre) VALUES (?, ?, ?)",
        [(contrato.contrato, *par) for par in mestres(banco, contrato).items()],
    )


def _unir(
    banco: Banco, contrato: Contrato, par: tuple[str, str], regra: str, por: str, sugestao: int | None
) -> int:
    return banco.executar(
        "INSERT INTO de_para (contrato, chave_origem, chave_mestre, regra, decidido_por, decidido_em, ativo, "
        "sugestao_id) VALUES (?, ?, ?, ?, ?, ?, 1, ?) RETURNING id",
        (contrato.contrato, *par, regra, por, _agora(), sugestao),
    ).fetchone()["id"]


def _propor(banco: Banco, contrato: Contrato, origem: str, mestre: str, regra: str, nota: int) -> None:
    banco.executar(
        "INSERT INTO sugestao (contrato, origem, mestre, regra, nota, status, criada_em) "
        "VALUES (?, ?, ?, ?, ?, 'pendente', ?)",
        (contrato.contrato, origem, mestre, regra, nota, _agora()),
    )


def _conhecidas(banco: Banco, contrato: Contrato) -> dict[frozenset, int]:
    linhas = banco.consultar(
        "SELECT id, origem, mestre FROM sugestao WHERE contrato = ?", (contrato.contrato,)
    )
    return {frozenset((x["origem"], x["mestre"])): x["id"] for x in linhas}


def sugerir(banco: Banco, contrato: Contrato) -> Rodada:
    """Une CNPJs idênticos e põe na fila os nomes parecidos que ainda não foram decididos."""
    clientes = _clientes(banco, contrato)
    rodada = Rodada(len(clientes), sem_municipio=sum(not c.municipio.strip() for c in clientes))
    por_municipio = Counter(_simples(c.municipio) for c in clientes if c.municipio.strip())
    rodada.municipios_grandes = sum(n > _MAX_BLOCO for n in por_municipio.values())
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
    with banco.transacao(contrato.contrato):
        rodada.desligadas = _desligar_cnpj_mudou(banco, contrato, clientes)
        mapa, conhecidas = _mapa(banco, contrato, clientes), _conhecidas(banco, contrato)
        for codigos in por_cnpj.values():
            if len(codigos) == 1:
                continue
            duvida = mapa.em_duvida(codigos)
            separados = codigos[:1]  # um de cada grupo que ainda não está junto
            for codigo in codigos[1:]:
                if any(codigo in mapa.de(outro) for outro in separados):
                    continue
                if not duvida:
                    _unir(banco, contrato, (codigo, codigos[0]), "cnpj_identico", "regra", None)
                    mapa.juntar(codigo, codigos[0])
                    rodada.unidos += 1
                    continue
                for outro in separados:
                    if frozenset((codigo, outro)) not in conhecidas:  # quem separou uma vez decide de novo
                        _propor(banco, contrato, codigo, outro, "cnpj_identico", 100)
                        rodada.novas += 1
                separados.append(codigo)
        for a, b, regra, nota in _candidatos([c for c in clientes if mapa.mestre(c.codigo) == c.codigo]):
            origem, mestre = _principal(a, b)
            if frozenset((a.codigo, b.codigo)) in conhecidas or mapa.conflito(a.codigo, b.codigo):
                continue
            _propor(banco, contrato, origem.codigo, mestre.codigo, regra, nota)
            rodada.novas += 1
        rodada.a_rever = _a_rever(banco, contrato, mapa, clientes)
        _publicar(banco, contrato)
    return rodada


def _ativas(banco: Banco, contrato: Contrato) -> list[dict]:
    return banco.consultar(
        "SELECT id, chave_origem AS a, chave_mestre AS b, regra, decidido_por, sugestao_id FROM de_para "
        "WHERE contrato = ? AND ativo = 1 ORDER BY id",
        (contrato.contrato,),
    )


def _desligar_cnpj_mudou(banco: Banco, contrato: Contrato, clientes: list[Cliente]) -> int:
    """A regra uniu porque o CNPJ era o mesmo. Se deixou de ser, ela desliga a união e uma pessoa decide."""
    dados, conhecidas, desligadas = {c.codigo: c for c in clientes}, _conhecidas(banco, contrato), 0
    for u in _ativas(banco, contrato):
        a, b = dados.get(u["a"]), dados.get(u["b"])
        automatica = u["regra"] == "cnpj_identico" and u["sugestao_id"] is None
        if not automatica or not a or not b or not a.cnpj or not b.cnpj or a.cnpj == b.cnpj:
            continue  # CNPJ que ficou vazio não contradiz a união
        # Ninguém disse que são clientes diferentes, então isto não conta como separação.
        banco.executar("UPDATE de_para SET ativo = 0, separa = 0 WHERE id = ?", (u["id"],))
        desligadas += 1
        nomes = normalizar_nome(a.nome), normalizar_nome(b.nome)
        nota = round(SequenceMatcher(None, *nomes).ratio() * 100)
        if numero := conhecidas.get(frozenset((a.codigo, b.codigo))):
            banco.executar(
                "UPDATE sugestao SET status = 'pendente', regra = 'cnpj_mudou', nota = ? WHERE id = ?",
                (nota, numero),
            )
        else:
            _propor(banco, contrato, a.codigo, b.codigo, "cnpj_mudou", nota)
    return desligadas


def _a_rever(banco: Banco, contrato: Contrato, mapa: Mapa, clientes: list[Cliente]) -> list[dict]:
    """Uniões que uma pessoa aprovou sem ver a contradição, porque o CNPJ veio ou mudou depois."""
    cnpj, ativas = {c.codigo: c.cnpj for c in clientes}, _ativas(banco, contrato)
    saida: dict[tuple[str, str], dict] = {}
    for grupo in {tuple(sorted(g)) for g in mapa.grupo.values()}:
        for a, b in combinations(grupo, 2):
            if mapa.filiais(a, b):
                numeros = [u["id"] for u in ativas if u["a"] in grupo]
                saida[a, b] = {"a": a, "b": b, "filiais": True, "unioes": numeros}
    for u in ativas:
        a, b = sorted((u["a"], u["b"]))
        sabia = u["regra"] in ("nome_igual_cnpj_diferente", "cnpj_mudou")
        if not sabia and cnpj.get(a) and cnpj.get(b) and cnpj[a] != cnpj[b]:
            saida.setdefault((a, b), {"a": a, "b": b, "filiais": False, "unioes": [u["id"]]})
    return [saida[par] for par in sorted(saida)]


def _fila(banco: Banco, contrato: Contrato) -> tuple[list[dict], int]:
    """(o que dá para decidir agora, quantas juntariam cadastros que não podem ficar juntos)."""
    clientes = _clientes(banco, contrato)
    dados, mapa = {c.codigo: c for c in clientes}, _mapa(banco, contrato, clientes)
    livres, presas = [], 0
    for s in banco.consultar(
        "SELECT id, origem, mestre, regra, nota FROM sugestao WHERE contrato = ? AND status = 'pendente' "
        "ORDER BY id",
        (contrato.contrato,),
    ):
        a, b = s["origem"], s["mestre"]
        if a not in dados or b not in dados or b in mapa.de(a):
            continue
        if mapa.conflito(a, b):
            presas += 1
            continue
        junto = sorted((mapa.de(a) | mapa.de(b)) - {a, b})
        livres.append(s | {"cliente_origem": dados[a], "cliente_mestre": dados[b], "junto": junto})
    return sorted(livres, key=lambda s: (list(REGRAS).index(s["regra"]), -s["nota"], s["id"])), presas


def pendentes(banco: Banco, contrato: Contrato) -> list[dict]:
    """Fila de revisão, da pista mais forte para a mais fraca, com os dois cadastros lado a lado."""
    return _fila(banco, contrato)[0]


def bloqueadas(banco: Banco, contrato: Contrato) -> int:
    """Sugestões fora da fila porque juntariam, por tabela, cadastros que alguém separou."""
    return _fila(banco, contrato)[1]


def _sugestao(banco: Banco, contrato: Contrato, sugestao_id: int) -> dict:
    s = banco.consultar(
        "SELECT * FROM sugestao WHERE id = ? AND contrato = ?", (sugestao_id, contrato.contrato)
    )
    if not s:
        raise ErroChaves(f"Sugestão {sugestao_id} não existe em {contrato.contrato}.")
    return s[0]


def decidir(banco: Banco, contrato: Contrato, sugestao_id: int, *, unir: bool, por: str) -> int | None:
    """Aprova ou recusa. Devolve o número da união, para poder desfazer."""
    with banco.transacao(contrato.contrato):
        s = _sugestao(banco, contrato, sugestao_id)
        a, b = s["origem"], s["mestre"]
        if s["status"] == "recusada":
            raise ErroChaves(
                f"Sugestão {sugestao_id} já foi recusada. Para voltar atrás: "
                f"portaria chaves reabrir {contrato.contrato} {sugestao_id}"
            )
        if s["status"] != "pendente":
            raise ErroChaves(f"Sugestão {sugestao_id} já foi decidida. Para voltar atrás, desfaça a união.")
        mapa = _mapa(banco, contrato)
        if unir and (par := mapa.conflito(a, b)):
            x, y = par
            if mapa.filiais(x, y):
                motivo = "são matriz e filial (mesma raiz de CNPJ) e não se fundem."
            else:
                motivo = "alguém já separou. Se mudou de ideia, volte atrás nessa separação primeiro"
                numero = _conhecidas(banco, contrato).get(frozenset(par))
                motivo += f": portaria chaves reabrir {contrato.contrato} {numero}" if numero else "."
            raise ErroChaves(f"Unir {a} e {b} juntaria {x} e {y}, que {motivo}")
        if not unir and b in mapa.de(a):
            numeros = ", ".join(map(str, _que_ligam(banco, contrato, mapa.de(a))))
            raise ErroChaves(
                f"{a} e {b} já estão juntos por outras uniões ({numeros}). Desfaça uma delas antes."
            )
        banco.executar(
            "UPDATE sugestao SET status = ? WHERE id = ?", ("aprovada" if unir else "recusada", sugestao_id)
        )
        decisao = _unir(banco, contrato, (a, b), s["regra"], por, sugestao_id) if unir else None
        _publicar(banco, contrato)
    return decisao


def reabrir(banco: Banco, contrato: Contrato, sugestao_id: int) -> dict:
    """Volta atrás em uma separação, venha ela de um "não" ou de uma união desfeita. O par volta a ser só pergunta."""
    with banco.transacao(contrato.contrato):
        s = _sugestao(banco, contrato, sugestao_id)
        if sugestao_id not in {x["id"] for x in separacoes(banco, contrato)}:
            raise ErroChaves(f"Sugestão {sugestao_id} não separa ninguém, então não há o que reabrir.")
        banco.executar("UPDATE sugestao SET status = 'pendente' WHERE id = ?", (sugestao_id,))
        a, b = s["origem"], s["mestre"]
        banco.executar(
            "UPDATE de_para SET separa = 0 WHERE contrato = ? AND ativo = 0 "
            "AND ((chave_origem = ? AND chave_mestre = ?) OR (chave_origem = ? AND chave_mestre = ?))",
            (contrato.contrato, a, b, b, a),
        )
    return s


def separacoes(banco: Banco, contrato: Contrato) -> list[dict]:
    """Os pares que não podem ficar juntos: recusados, ou unidos e depois desfeitos."""
    unioes = banco.consultar(
        "SELECT chave_origem AS a, chave_mestre AS b, ativo FROM de_para WHERE contrato = ? "
        "AND (ativo = 1 OR separa = 1)",
        (contrato.contrato,),
    )
    ativas = {frozenset((x["a"], x["b"])) for x in unioes if x["ativo"]}
    desfeitas = {frozenset((x["a"], x["b"])) for x in unioes} - ativas
    sugestoes = banco.consultar(
        "SELECT id, origem, mestre, regra, status FROM sugestao WHERE contrato = ? AND status <> 'aprovada' "
        "ORDER BY id DESC",
        (contrato.contrato,),
    )
    return [
        s | {"desfeita": s["status"] != "recusada"}
        for s in sugestoes
        if s["status"] == "recusada" or frozenset((s["origem"], s["mestre"])) in desfeitas
    ]


def _que_ligam(banco: Banco, contrato: Contrato, grupo: set[str]) -> list[int]:
    ativas = banco.consultar(
        "SELECT id, chave_origem FROM de_para WHERE contrato = ? AND ativo = 1 ORDER BY id",
        (contrato.contrato,),
    )
    return [d["id"] for d in ativas if d["chave_origem"] in grupo]


def desfazer(banco: Banco, contrato: Contrato, decisao_id: int) -> dict:
    """Desliga uma união. O registro fica, inativo, e o par volta para a fila, separado até alguém decidir de novo.

    `ainda_juntos`: outras uniões em vigor que continuam ligando os dois, se houver.
    """
    with banco.transacao(contrato.contrato):
        d = banco.consultar(
            "SELECT * FROM de_para WHERE id = ? AND contrato = ?", (decisao_id, contrato.contrato)
        )
        if not d:
            raise ErroChaves(f"União {decisao_id} não existe em {contrato.contrato}.")
        if not d[0]["ativo"]:
            raise ErroChaves(f"União {decisao_id} já foi desfeita.")
        a, b, regra = d[0]["chave_origem"], d[0]["chave_mestre"], d[0]["regra"]
        banco.executar("UPDATE de_para SET ativo = 0, separa = 1 WHERE id = ?", (decisao_id,))
        sugestao = d[0]["sugestao_id"] or _conhecidas(banco, contrato).get(frozenset((a, b)))
        if sugestao:
            banco.executar("UPDATE sugestao SET status = 'pendente' WHERE id = ?", (sugestao,))
        else:
            _propor(banco, contrato, a, b, regra, 100)
        grupo = _mapa(banco, contrato).de(a)
        _publicar(banco, contrato)
        return d[0] | {"ainda_juntos": _que_ligam(banco, contrato, grupo) if b in grupo else []}


def recusas(banco: Banco, contrato: Contrato) -> list[dict]:
    return banco.consultar(
        "SELECT id, origem, mestre, regra FROM sugestao WHERE contrato = ? AND status = 'recusada' ORDER BY id DESC",
        (contrato.contrato,),
    )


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
    propostas = [
        (d["chave_origem"], d["chave_mestre"], d["regra"]) for d in decisoes(banco, contrato) if d["ativo"]
    ]
    ligacoes = [(a, b) for a, b, _ in propostas]
    propostas += [(s["origem"], s["mestre"], s["regra"]) for s in pendentes(banco, contrato)]
    for a, b, regra in propostas:
        certa = a in dono and dono[a] == dono.get(b)
        medidas[regra].total += 1
        medidas[regra].certas += certa
        if certa:
            ligacoes.append((a, b))
    juntos = agrupar(ligacoes)
    for grupo in mesmo_cliente:
        for codigo in grupo[1:]:
            medidas["cobertura"].total += 1
            medidas["cobertura"].certas += grupo[0] in juntos.get(codigo, ())
    return dict(medidas)
