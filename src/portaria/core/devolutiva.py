"""O que volta para quem enviou: mensagem, relatório e CSV. Texto de modelo fixo, sem IA."""

import csv
import io
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, PackageLoader, StrictUndefined

from .banco import Banco
from .carga import LINHAS_DE_VOLTA, LINHAS_FORA, nome_seguro
from .validacao import Resultado

_LIMITE_MENSAGEM = 100
MENOS_LINHAS = "menos_linhas_na_chave"
OUTRA_PARCELA = "outra_parcela"
_INTERNOS = (LINHAS_DE_VOLTA, LINHAS_FORA, OUTRA_PARCELA)
STATUS = {
    "ACEITO": "Arquivo aceito",
    "COM_QUARENTENA": "Aceito em parte",
    "REJEITADO": "Arquivo recusado",
}


def _aberta(linha: dict) -> bool:
    return linha["voltou_em"] is None and not linha["retirada"] and linha["decidido_em"] is None


@dataclass(frozen=True)
class Falta:
    """Um período em que linhas de envios anteriores não vieram."""

    periodo: str
    vieram: int
    linhas: list[dict]
    por_mes: bool = False  # parcelas: a mesma chave pode estar no arquivo, em outro mês

    @property
    def para_escolher(self) -> list[dict]:
        """As que esperam resposta primeiro: em lista longa, são elas que precisam aparecer."""
        return sorted(self.linhas, key=lambda x: not _aberta(x))

    @property
    def faltaram(self) -> int:
        return len(self.linhas)

    @property
    def valor(self) -> int | None:
        valores = [x["valor"] for x in self.linhas if x["valor"] is not None]
        return sum(valores) if valores else None

    @property
    def voltaram(self) -> int:
        """Vieram em um envio mais novo, então é ele que vale."""
        return sum(x["voltou_em"] is not None for x in self.linhas)

    @property
    def retiradas(self) -> int:
        return sum(x["retirada"] for x in self.linhas if x["voltou_em"] is None)

    @property
    def abertas(self) -> int:
        """Continuam no total, esperando alguém decidir."""
        return len(self._abertas)

    @property
    def _abertas(self) -> list[dict]:
        return [x for x in self.linhas if _aberta(x)]

    @property
    def mantidas(self) -> int:
        """Alguém confirmou que não foram canceladas."""
        return self.faltaram - self.voltaram - self.retiradas - self.abertas

    @property
    def valor_aberto(self) -> int | None:
        valores = [x["valor"] for x in self._abertas if x["valor"] is not None]
        return sum(valores) if valores else None

    @property
    def decidida(self) -> bool:
        return not self.abertas

    @property
    def situacao(self) -> str:
        """O que aconteceu com as linhas, em uma frase que serve para todas ou para parte delas."""
        partes = []
        for n, uma, varias in (
            (self.retiradas, "foi retirada do total", "foram retiradas do total"),
            (self.mantidas, "foi confirmada e segue no total", "foram confirmadas e seguem no total"),
            (self.voltaram, "já voltou em outro envio", "já voltaram em outro envio"),
            (
                self.abertas,
                "continua no total até alguém decidir",
                "continuam no total até alguém decidir",
            ),
        ):
            if n == self.faltaram:
                frase = uma if n == 1 else varias
                return f"{frase[0].upper()}{frase[1:]}."
            if n:
                partes.append(f"{milhar(n)} {uma if n == 1 else varias}")
        return f"{'; '.join(partes)}."

    @property
    def parcial(self) -> bool:
        return 0 < self.vieram < self.faltaram - len(self.mudaram_de_mes)

    @property
    def mudaram_de_mes(self) -> list[dict]:
        """A mesma chave veio agora em outro mês: data corrigida, ou outra parcela."""
        return [x for x in self.linhas if x["veio_em"]]

    @property
    def mudaram_abertas(self) -> list[dict]:
        return [x for x in self._abertas if x["veio_em"]]


@dataclass
class Devolutiva:
    arquivo: str
    contrato: str
    versao: int
    remetente: str
    status: str
    recebidas: int
    aceitas: int
    quarentena: int
    recebido_em: str
    lote_id: int | None = None
    reenvio: bool = False
    estrutura: list[dict] = field(default_factory=list)
    erros: list[dict] = field(default_factory=list)
    avisos: list[dict] = field(default_factory=list)
    alertas: list[dict] = field(default_factory=list)
    ausentes: list[dict] = field(default_factory=list)
    encolheram: list[dict] = field(default_factory=list)  # chaves que vieram com menos linhas que antes
    vieram: dict[str, int] = field(default_factory=dict)  # período -> linhas aceitas neste lote
    internos: list[dict] = field(default_factory=list)  # para quem opera, não para quem enviou
    chave: str = ""  # nomes das colunas da chave
    por_mes: bool = False  # contrato de parcelas
    superadas: int = 0
    versao_anterior: int | None = None

    @property
    def titulo(self) -> str:
        """Mês fechado que mudou ou linha que faltou não pode aparecer só como "aceito"."""
        aceito = self.status == "ACEITO"
        return STATUS[self.status] + (", com ponto a confirmar" if aceito and self.a_confirmar else "")

    @property
    def totais_alterados(self) -> list[dict]:
        return [a for a in self.alertas if not a["grupo"]]

    @property
    def fechados(self) -> dict[str, list[dict]]:
        """Por período fechado, uma linha por grupo com quantidade e valor juntos. O total vem primeiro."""
        saida: dict[str, dict[str, dict]] = {}
        for a in self.alertas:
            vazio = {"grupo": a["grupo"], "linhas": None, "valor": None}
            linha = saida.setdefault(a["periodo"], {}).setdefault(a["grupo"], vazio)
            linha["valor" if a["metrica"] == "soma_centavos" else "linhas"] = a
        return {periodo: list(grupos.values()) for periodo, grupos in saida.items()}

    @property
    def divisoes_alteradas(self) -> dict[str, list[dict]]:
        """Período fechado em que o total é o mesmo, mas a divisão entre os grupos mudou."""
        com_total = {a["periodo"] for a in self.totais_alterados}
        saida: dict[str, list[dict]] = {}
        for a in self.alertas:
            if a["periodo"] not in com_total and a["metrica"] == "soma_centavos":
                saida.setdefault(a["periodo"], []).append(a)
        return saida

    @property
    def a_confirmar(self) -> bool:
        return bool(self.perguntas)

    @property
    def abertas(self) -> list[Falta]:
        return [f for f in self.faltas if f.abertas]

    @property
    def perguntas(self) -> list[str]:
        """O que quem enviou precisa responder. Cada item se explica sozinho e diz o que vale até a resposta."""
        saida = []
        decididas = {
            x["periodo"]
            for x in self.ausentes
            if x["retirada"] or (x["decidido_em"] and x["decidido_em"] >= self.recebido_em)
        }
        for periodo, grupos in self.fechados.items():
            if total := next((g for g in grupos if not g["grupo"]), None):
                partes = [
                    f"{nome} passou de {medida(a['antes'], a['metrica'])} para {medida(a['depois'], a['metrica'])}"
                    for nome, a in (("o total", total["valor"]), ("o número de linhas", total["linhas"]))
                    if a
                ]
                saida.append(
                    f"{_maiuscula(mes_por_extenso(periodo))} já estava fechado. Com este arquivo"
                    f"{' e a decisão sobre as linhas que faltaram' if periodo in decididas else ''}, {' e '.join(partes)}. "
                    "Já está valendo assim. Essa mudança era esperada?"
                )
        for periodo, grupos in self.divisoes_alteradas.items():
            partes = [
                f"{_plano(a['grupo'])} de {reais(a['antes'])} para {reais(a['depois'])}" for a in grupos[:6]
            ]
            saida.append(
                f"{_maiuscula(mes_por_extenso(periodo))} já estava fechado. O total é o mesmo, mas a divisão mudou: "
                f"{'; '.join(partes)}{'; e outros' if len(grupos) > 6 else ''}. Essa mudança era esperada?"
            )
        saida += [p for f in self.abertas for p in _perguntas_da_falta(f, self.chave)]
        saida += [
            f"{_plano(o['mensagem'])} Se faltou linha, reenvie o arquivo completo. Se está certo assim, confirme."
            for o in self.encolheram
        ]
        return saida

    @property
    def faltas(self) -> list[Falta]:
        por_mes: dict[str, list[dict]] = {}
        for a in self.ausentes:
            por_mes.setdefault(a["periodo"], []).append(a)
        return [Falta(mes, self.vieram.get(mes, 0), linhas, self.por_mes) for mes, linhas in por_mes.items()]


def de_resultado(r: Resultado) -> Devolutiva:
    """Prévia, sem gravar."""

    def linhas(itens):
        return [{c: getattr(o, c) for c in ("linha", "coluna", "regra", "valor", "mensagem")} for o in itens]

    return Devolutiva(
        arquivo=nome_seguro(r.arquivo),
        contrato=r.contrato.contrato,
        versao=r.contrato.versao,
        remetente=r.contrato.remetente,
        status=r.status,
        recebidas=r.recebidas,
        aceitas=r.aceitas,
        quarentena=r.quarentena,
        recebido_em=datetime.now().astimezone().isoformat(timespec="seconds"),
        estrutura=linhas(o for o in r.estrutura if o.grave),
        erros=linhas(r.erros),
        avisos=linhas([*(o for o in r.estrutura if not o.grave), *r.avisos]),
    )


def do_banco(banco: Banco, lote_id: int) -> Devolutiva | None:
    lote = banco.consultar("SELECT * FROM lote WHERE id = ?", (lote_id,))
    if not lote:
        return None
    campos = "linha, coluna, regra, valor, mensagem"
    itens = {
        nome: banco.consultar(
            f"SELECT {campos} FROM {nome} WHERE lote_id = ? ORDER BY linha, coluna", (lote_id,)
        )
        for nome in ("quarentena", "aviso")
    }
    dados = lote[0]
    base = banco.consultar("SELECT base FROM base_total WHERE contrato = ?", (dados["contrato"],))
    regra = json.loads(base[0]["base"]) if base else None
    return Devolutiva(
        arquivo=dados["arquivo"],
        contrato=dados["contrato"],
        versao=dados["versao"],
        remetente=dados["remetente"],
        status=dados["status"],
        recebidas=dados["linhas_recebidas"],
        aceitas=dados["aceitas"],
        quarentena=dados["quarentena"],
        recebido_em=dados["recebido_em"],
        lote_id=lote_id,
        estrutura=[o for o in itens["quarentena"] if o["linha"] is None],
        erros=[o for o in itens["quarentena"] if o["linha"] is not None],
        avisos=sorted(
            (o for o in itens["aviso"] if o["regra"] not in (MENOS_LINHAS, *_INTERNOS)),
            key=lambda o: (o["linha"] or 0, o["coluna"]),
        ),
        encolheram=[o for o in itens["aviso"] if o["regra"] == MENOS_LINHAS],
        internos=[o for o in itens["aviso"] if o["regra"] in _INTERNOS],
        chave=" / ".join(regra["chave"]) if regra else "",
        por_mes=bool(regra and regra["por_mes"]),
        alertas=banco.consultar(
            "SELECT periodo, grupo, metrica, fechado, antes, depois FROM alerta WHERE lote_id = ? "
            "ORDER BY periodo, grupo, metrica",
            (lote_id,),
        ),
        ausentes=[
            x | {"item": i}  # o número que a pessoa digita em --item; a ordem não muda depois da carga
            for i, x in enumerate(
                banco.consultar(
                    "SELECT periodo, chave, valor, retirada, voltou_em, decidido_em, veio_em, erro_em, lote_origem, "
                    "linha FROM ausencia WHERE lote_id = ? ORDER BY periodo, lote_origem, linha",
                    (lote_id,),
                ),
                1,
            )
        ],
        vieram={
            x["periodo"]: x["valor"]
            for x in banco.consultar(
                "SELECT periodo, valor FROM registro_lote WHERE lote_id = ? AND grupo = '' AND metrica = 'linhas'",
                (lote_id,),
            )
        },
    )


def _data_br(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime("%d/%m/%Y às %H:%M")


_MESES = [
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
]


def mes_por_extenso(periodo: str) -> str:
    """2026-10 -> outubro de 2026. Outro formato passa como veio."""
    ano, _, mes = periodo.partition("-")
    return f"{_MESES[int(mes) - 1]} de {ano}" if mes.isdecimal() and 1 <= int(mes) <= 12 else periodo


def milhar(numero: int) -> str:
    return f"{numero:,}".replace(",", ".")


def reais(centavos: int) -> str:
    sinal = "-" if centavos < 0 else ""
    return f"{sinal}R$ {milhar(abs(centavos) // 100)},{abs(centavos) % 100:02d}"


def sinal(centavos: int) -> str:
    return ("+" if centavos > 0 else "") + reais(centavos)


def medida(valor: int, metrica: str) -> str:
    return reais(valor) if metrica == "soma_centavos" else milhar(valor)


def _plano(texto: str) -> str:
    """Uma linha só: valor recebido não pode quebrar o desenho da mensagem."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(texto)).split())


def ambiente(html: bool) -> Environment:
    env = Environment(
        loader=PackageLoader("portaria", "modelos"),
        autoescape=html,  # noqa: S701 - só a mensagem em texto puro fica sem escape
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters |= {
        "data_br": _data_br,
        "mes": mes_por_extenso,
        "milhar": milhar,
        "plano": _plano,
        "reais": reais,
        "sinal": sinal,
        "medida": medida,
        "falta": falta_em_texto,
        "quantas": quantas,
    }
    return env


def falta_em_texto(f: Falta) -> str:
    """A mesma frase no terminal e na mensagem para quem enviou."""
    quais = ", ".join(map(_com_erro, f.linhas[:5])) + (" e outras" if f.faltaram > 5 else "")
    valor = f" ({reais(f.valor)})" if f.valor is not None else ""
    frase = f"{f.periodo}: " * bool(f.periodo) + _nao_vieram(f, f.faltaram) + f"{valor}: {quais}."
    if f.parcial and f.abertas:
        frase += f" Parece que o arquivo veio incompleto: trouxe {milhar(f.vieram)}."
    if f.mudaram_abertas:
        frase += f" {_mudou_de_mes(f.mudaram_abertas)}."
    return f"{frase} {f.situacao}"


def _nao_vieram(f: Falta, n: int) -> str:
    if f.por_mes:
        return quantas(
            n,
            "linha que veio antes neste mês não veio agora",
            "linhas que vieram antes neste mês não vieram agora",
        )
    return quantas(n, "linha que veio antes não está", "linhas que vieram antes não estão") + " neste arquivo"


def _com_erro(linha: dict) -> str:
    """A chave. Se ela veio em outro mês, mas ficou em quarentena, diz onde."""
    onde = f" (veio em {mes_por_extenso(linha['erro_em'])}, com erro)" if linha["erro_em"] else ""
    return _plano(linha["chave"]) + onde


def _mudou_de_mes(linhas: list[dict]) -> str:
    quais = [f"{_plano(x['chave'])} agora veio em {mes_por_extenso(x['veio_em'])}" for x in linhas[:5]]
    return "; ".join(quais) + ("; e outras" if len(linhas) > 5 else "")


def _maiuscula(frase: str) -> str:
    return frase[:1].upper() + frase[1:]


def _perguntas_da_falta(f: Falta, chave: str) -> list[str]:
    """Só o que ainda espera resposta. O que já voltou, ou já foi decidido, não é problema de quem enviou."""
    saida = []
    mes = f"{_maiuscula(mes_por_extenso(f.periodo))}: " if f.periodo else ""
    nome = f" ({chave})" if chave else ""

    def resumo(linhas: list[dict]) -> tuple[str, str]:
        quais = ", ".join(map(_com_erro, linhas[:10]))
        quais += f" e mais {milhar(len(linhas) - 10)}" if len(linhas) > 10 else ""
        valores = [x["valor"] for x in linhas if x["valor"] is not None]
        return quais, f", no valor de {reais(sum(valores))}" if valores else ""

    if linhas := [x for x in f._abertas if not x["veio_em"]]:
        uma, (quais, valor) = len(linhas) == 1, resumo(linhas)
        incompleto = f"Faltou mais do que veio ({milhar(f.vieram)}): confira se este é o arquivo certo. "
        saida.append(
            f"{mes}{_nao_vieram(f, len(linhas))}{valor}{nome}: {quais}. {incompleto if f.parcial else ''}"
            + (
                "Ela foi cancelada ou faltou por engano? Até a sua resposta, ela continua no total."
                if uma
                else "Elas foram canceladas ou faltaram por engano? Até a sua resposta, elas continuam no total."
            )
        )
    if linhas := [x for x in f._abertas if x["veio_em"]]:
        n = quantas(
            len(linhas),
            "linha que veio antes neste mês agora veio",
            "linhas que vieram antes neste mês agora vieram",
        )
        saida.append(
            f"{mes}{n} em outro mês{resumo(linhas)[1]}{nome}: {_mudou_de_mes(linhas)}. A data foi corrigida ou são duas "
            "parcelas? Até a sua resposta, contam os dois meses."
        )
    return saida


def quantas(numero: int, uma: str, varias: str) -> str:
    return f"{milhar(numero)} {uma if numero == 1 else varias}"


def mensagem(d: Devolutiva) -> str:
    return ambiente(html=False).get_template("mensagem.txt.j2").render(d=d, limite=_LIMITE_MENSAGEM)


def relatorio_html(d: Devolutiva) -> str:
    return ambiente(html=True).get_template("relatorio.html.j2").render(d=d)


def neutralizar(texto: str) -> str:
    """Impede que o Excel execute como fórmula um texto vindo de fora."""
    return "'" + texto if texto.lstrip()[:1] in ("=", "+", "-", "@") or texto[:1] in ("\t", "\r") else texto


def quarentena_csv(d: Devolutiva) -> str:
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";", lineterminator="\r\n")
    escritor.writerow(["linha", "coluna", "valor recebido", "regra", "o que corrigir"])
    for o in [*d.estrutura, *d.erros]:
        campos = (o["linha"] or "", o["coluna"], o["valor"], o["regra"], o["mensagem"])
        escritor.writerow([neutralizar(str(c)) for c in campos])
    return "\ufeff" + saida.getvalue()


def salvar(d: Devolutiva, pasta: Path) -> list[Path]:
    """Grava os três arquivos. O nome vem do número do lote, nunca do arquivo recebido."""
    pasta.mkdir(parents=True, exist_ok=True)
    base = f"lote_{d.lote_id:05d}"
    conteudos = {f"{base}.txt": mensagem(d), f"{base}.html": relatorio_html(d)}
    if d.erros or d.estrutura:
        conteudos[f"{base}_quarentena.csv"] = quarentena_csv(d)
    for nome, conteudo in conteudos.items():
        (pasta / nome).write_text(conteudo, encoding="utf-8", newline="")
    return [pasta / nome for nome in conteudos]
