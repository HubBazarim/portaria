"""O que a demonstração faz com cada planilha. Usa a Portaria de verdade, em um banco que some no fim."""

import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from portaria import servico
from portaria.cartorio import ausencias
from portaria.cartorio.registro import fechar
from portaria.core import devolutiva, mapeamento
from portaria.core.banco import Banco
from portaria.core.carga import coluna_fisica, visao
from portaria.core.contrato import Contrato, carregar, esconder
from portaria.core.leitura import ErroLeitura, Planilha, ler
from portaria.core.validacao import validar_conteudo

AQUI = Path(__file__).parent
PLANILHAS, CONTRATOS = AQUI / "planilhas", AQUI / "contratos"
MAX_ARQUIVO = 1024 * 1024


@dataclass(frozen=True)
class Caso:
    id: str
    arquivo: str
    contrato: str
    quem: str
    recado: str
    assunto: str
    fechado: str = ""  # mês que já estava fechado quando este arquivo chegou
    antes: str = ""  # arquivo que tinha entrado primeiro

    @property
    def caminho(self) -> Path:
        return PLANILHAS / self.arquivo


CASOS = {
    c.id: c
    for c in (
        Caso(
            "cafe",
            "cafe_vendas_outubro.xlsx",
            "vendas_cafe",
            "Comercial, Serra Alta Cafés",
            "Segue outubro. Conferi duas vezes, pode subir.",
            "Vendas de café",
        ),
        Caso(
            "fretes",
            "fretes_setembro.csv",
            "fretes",
            "Logística, Bazar Pitanga",
            "Fretes de setembro, direto do sistema.",
            "Fretes de setembro",
        ),
        Caso(
            "reenvio",
            "fretes_setembro_reenvio.csv",
            "fretes",
            "Logística, Bazar Pitanga",
            "Ajustei uma coisinha em setembro. Troca pelo anterior?",
            "Fretes, segunda versão",
            fechado="2026-09",
            antes="fretes_setembro.csv",
        ),
        Caso(
            "reembolsos",
            "reembolsos_novembro.csv",
            "reembolsos",
            "RH, Ateliê Nove",
            "Reembolsos da equipe. Teve um jantar meio caro.",
            "Reembolsos da equipe",
        ),
        Caso(
            "contas",
            "fornecedores_dezembro.xlsx",
            "contas_a_pagar",
            "Compras, Clínica Manacá",
            "Trocamos de sistema. Os títulos mudaram um pouquinho.",
            "Contas a pagar",
        ),
    )
}


@dataclass
class LinhaRetida:
    numero: int
    celulas: list[tuple[str, str, bool]]  # título, valor como veio, tem erro
    motivos: list[str]


@dataclass
class Visita:
    """Tudo o que a página mostra sobre uma conferência."""

    caso: Caso
    d: devolutiva.Devolutiva
    mensagem: str
    situacoes: list[tuple[int, str]] = field(default_factory=list)  # número da linha, entrou ou parou
    retidas: list[LinhaRetida] = field(default_factory=list)
    sugestoes: list[mapeamento.Sugestao] = field(default_factory=list)
    aceitou: bool = False
    total: int | None = None
    fechado: int | None = None
    proprio: bool = False  # arquivo enviado pela pessoa


def _planilha(conteudo: bytes, nome: str, c: Contrato) -> Planilha | None:
    regras = c.arquivo
    try:
        return ler(
            conteudo,
            nome,
            max_mb=regras.max_mb,
            formatos=regras.formatos,
            aba=regras.aba,
            max_linhas=regras.max_linhas,
        )
    except ErroLeitura:
        return None  # a validação já explica o motivo


def _total(banco: Banco, c: Contrato) -> int | None:
    if not banco.colunas(visao(c.contrato)):
        return None
    coluna = coluna_fisica(c, c.conciliacao.valor)  # nome do contrato, só [a-z0-9_]
    return banco.consultar(f"SELECT SUM({coluna}) AS total FROM {visao(c.contrato)}")[0]["total"]  # noqa: S608


def _retidas(d: devolutiva.Devolutiva, planilha: Planilha, c: Contrato) -> list[LinhaRetida]:
    donos = {mapeamento.normalizar(r): nome for nome, x in c.colunas.items() for r in (nome, *x.apelidos)}
    nomes = [donos.get(mapeamento.normalizar(t)) for t in planilha.cabecalho]
    linhas = {x.numero: x.celulas for x in planilha.linhas}
    saida: dict[int, LinhaRetida] = {}
    ruins: dict[int, set[str]] = {}
    for o in d.erros:
        ruins.setdefault(o["linha"], set()).add(o["coluna"])
    for o in d.erros:
        n = o["linha"]
        if n not in saida:
            celulas = []
            for titulo, nome, valor in zip(planilha.cabecalho, nomes, linhas.get(n, []), strict=False):
                escondido = (
                    esconder(str(valor)) if nome and valor and c.colunas[nome].mascarar else str(valor)
                )
                celulas.append((titulo, escondido, nome in ruins[n]))
            saida[n] = LinhaRetida(n, celulas, [])
        saida[n].motivos.append(o["mensagem"])
    return list(saida.values())


def conferir(
    caso: Caso,
    conteudo: bytes | None = None,
    nome: str = "",
    *,
    aceitar: bool = False,
    retirar: list[tuple[int, int]] | None = None,
) -> Visita:
    """Confere um arquivo do começo ao fim. Nada fica guardado: o banco vive em uma pasta temporária."""
    proprio = conteudo is not None
    conteudo, nome = (conteudo, nome) if proprio else (caso.caminho.read_bytes(), caso.arquivo)
    with tempfile.TemporaryDirectory(prefix="portaria-") as pasta:
        receita = Path(pasta) / f"{caso.contrato}.yaml"
        shutil.copyfile(CONTRATOS / receita.name, receita)
        c = carregar(receita)
        planilha = _planilha(conteudo, nome, c)
        sugestoes = mapeamento.sugerir(c, planilha) if planilha else []
        if aceitar and sugestoes:
            c = mapeamento.gravar_apelidos(receita, {s.titulo: s.coluna for s in sugestoes})
        with Banco(str(Path(pasta) / "demo.db")) as banco:
            fechado = None
            if caso.antes:
                primeiro = (PLANILHAS / caso.antes).read_bytes()
                servico.receber(banco, validar_conteudo(primeiro, caso.antes, c))
                fechar(banco, c, caso.fechado)
                fechado = _total(banco, c)
            d = servico.receber(banco, validar_conteudo(conteudo, nome, c, len(conteudo))).devolutiva
            if retirar is not None:  # a pessoa respondeu: a marcada sai, e a não marcada fica
                sumiram = {(x["lote_origem"], x["linha"]) for x in d.ausentes}
                for linhas, sai in ((sumiram & set(retirar), True), (sumiram - set(retirar), False)):
                    if linhas:
                        ausencias.decidir(banco, c, d.lote_id, retirar=sai, linhas=linhas)
            d = devolutiva.do_banco(banco, d.lote_id)
            visita = Visita(
                caso,
                d,
                devolutiva.mensagem(d),
                sugestoes=[] if aceitar else sugestoes,
                aceitou=aceitar and bool(sugestoes),
                total=_total(banco, c),
                fechado=fechado,
                proprio=proprio,
            )
    if planilha:
        paradas = {o["linha"] for o in d.erros}
        recusado = d.status == "REJEITADO"
        visita.situacoes = [
            (x.numero, "parou" if recusado or x.numero in paradas else "entrou") for x in planilha.linhas
        ]
        visita.retidas = _retidas(d, planilha, c)
    return visita
