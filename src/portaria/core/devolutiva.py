"""O que volta para quem enviou: mensagem, relatório e CSV. Texto de modelo fixo, sem IA."""

import csv
import io
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, PackageLoader, StrictUndefined

from .banco import Banco
from .carga import nome_seguro
from .validacao import Resultado

_LIMITE_MENSAGEM = 100
MENOS_LINHAS = "menos_linhas_na_chave"
STATUS = {
    "ACEITO": "Arquivo aceito",
    "COM_QUARENTENA": "Aceito em parte",
    "REJEITADO": "Arquivo recusado",
}


@dataclass(frozen=True)
class Falta:
    """Um período em que linhas de envios anteriores não vieram."""

    periodo: str
    vieram: int
    linhas: list[dict]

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
        return self.faltaram - self.voltaram - self.retiradas

    @property
    def decidida(self) -> bool:
        return not self.abertas

    @property
    def situacao(self) -> str:
        """O que aconteceu com as linhas, em uma frase que serve para todas ou para parte delas."""
        partes = []
        for n, uma, varias in (
            (self.retiradas, "foi retirada do total", "foram retiradas do total"),
            (self.voltaram, "já voltou em outro envio", "já voltaram em outro envio"),
            (
                self.abertas,
                "continua no total até alguém confirmar o cancelamento",
                "continuam no total até alguém confirmar o cancelamento",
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
        return self.faltaram > self.vieram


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
        return bool(self.totais_alterados or self.divisoes_alteradas or self.faltas or self.encolheram)

    @property
    def faltas(self) -> list[Falta]:
        por_mes: dict[str, list[dict]] = {}
        for a in self.ausentes:
            por_mes.setdefault(a["periodo"], []).append(a)
        return [Falta(mes, self.vieram.get(mes, 0), linhas) for mes, linhas in por_mes.items()]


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
            (o for o in itens["aviso"] if o["regra"] != MENOS_LINHAS),
            key=lambda o: (o["linha"] or 0, o["coluna"]),
        ),
        encolheram=[o for o in itens["aviso"] if o["regra"] == MENOS_LINHAS],
        alertas=banco.consultar(
            "SELECT periodo, grupo, metrica, fechado, antes, depois FROM alerta WHERE lote_id = ? "
            "ORDER BY periodo, grupo, metrica",
            (lote_id,),
        ),
        ausentes=banco.consultar(
            "SELECT periodo, chave, valor, retirada, voltou_em FROM ausencia WHERE lote_id = ? "
            "ORDER BY periodo, lote_origem, linha",
            (lote_id,),
        ),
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
    }
    return env


def falta_em_texto(f: Falta) -> str:
    """A mesma frase no terminal e na mensagem para quem enviou."""
    uma, n = f.faltaram == 1, milhar(f.faltaram)
    quais = ", ".join(_plano(x["chave"]) for x in f.linhas[:5]) + (" e outras" if f.faltaram > 5 else "")
    valor = f" ({reais(f.valor)})" if f.valor is not None else ""
    frase = (
        f"{f.periodo}: " * bool(f.periodo)
        + (f"{n} linha que veio antes não está" if uma else f"{n} linhas que vieram antes não estão")
        + f" neste arquivo{valor}: {quais}."
    )
    if f.parcial and f.abertas:
        frase += f" Parece que o arquivo veio incompleto: trouxe {milhar(f.vieram)}."
    return f"{frase} {f.situacao}"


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
