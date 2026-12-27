"""Leitura segura de CSV e XLSX: tudo vira texto, com limites e sem executar nada."""

import csv
import hashlib
import io
import re
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.xml.functions import iterparse

from portaria.br.base import TextoData, TextoLogico, TextoNumerico

MAX_MB = 20
MAX_LINHAS = 500_000
MAX_COLUNAS = 500
MAX_DESCOMPACTADO = 400 * 1024 * 1024
_SEPARADORES = (";", ",", "\t", "|")
_ZIP = b"PK\x03\x04"
_CORROMPIDO = "O Excel está corrompido ou protegido por senha. Salve uma cópia e reenvie."
_FORMULA = re.compile(rb"<(?:[\w.-]{1,40}:)?f[\s>/]")  # alguns programas gravam com prefixo: <x:f>
_LETRA_UTF8 = re.compile(rb"[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}")
# Letra com acento lida no encoding errado vira duas: "ã" vira "Ã£", "É" vira "Ã‰", "º" vira "Âº". As que terminam em
# aspas ou marcador só valem se vier outra letra, para não acusar "MAÇÔ. O "\ufffd" é letra já perdida.
_EMBARALHADO = re.compile(
    "(?<=[a-z])[ÂÃ][\u0080-\u00bf]|[ÂÃ][\u0080-\u00bf](?=[a-z])|Â[ªº°§´]"
    "|Ã[\u0080-\u009f€‚ƒ„†‡ˆ‰Š‹ŒŽ˜™š›œžŸ]|Ã[‘“”•](?=[A-Za-z])|\ufffd"
)


class ErroLeitura(Exception):
    """Arquivo que não dá para ler com segurança. A mensagem é para quem enviou."""


class VariasAbas(ErroLeitura):
    def __init__(self, abas: list[str]):
        self.abas = abas
        super().__init__(
            f"O arquivo tem {len(abas)} abas com dados: {', '.join(abas)}. Deixe só a certa e reenvie, ou combine o "
            "nome da aba no contrato."
        )


@dataclass(frozen=True, slots=True)
class Linha:
    numero: int  # posição na planilha, com o cabeçalho incluído na contagem
    celulas: list[str]


@dataclass
class Planilha:
    nome: str
    sha256: str
    cabecalho: list[str]
    linhas: list[Linha]
    encoding: str = ""
    separador: str = ""
    aba: str = ""
    linhas_em_branco: int = field(default=0)
    avisos: list[tuple[str, str]] = field(default_factory=list)  # (regra, mensagem) sobre o arquivo todo


def ler_caminho(caminho: Path, max_mb: float = MAX_MB, **opcoes) -> Planilha:
    _conferir_tamanho(caminho.stat().st_size, max_mb)
    return ler(caminho.read_bytes(), caminho.name, max_mb=max_mb, **opcoes)


def ler(
    conteudo: bytes,
    nome: str,
    *,
    formatos: Iterable[str] = ("csv", "xlsx"),
    max_mb: float = MAX_MB,
    max_linhas: int = MAX_LINHAS,
    aba: str | None = None,
    tamanho: int | None = None,
) -> Planilha:
    """`tamanho`: o do arquivo inteiro, quando `conteudo` foi cortado por passar do limite."""
    _conferir_tamanho(tamanho or len(conteudo), max_mb)
    extensao = nome.rsplit(".", 1)[-1].lower() if "." in nome else ""
    if extensao == "xls":
        raise ErroLeitura("O formato .xls é antigo. Abra no Excel, salve como .xlsx e envie de novo.")
    if extensao not in formatos:
        raise ErroLeitura(f"Formato .{extensao} não é aceito aqui. Envie em: {', '.join(formatos)}.")
    planilha = Planilha(nome, hashlib.sha256(conteudo).hexdigest(), [], [])
    if extensao == "csv":
        registros = _registros_csv(conteudo, planilha)
    else:
        registros = _registros_xlsx(conteudo, aba, planilha)
    _montar(registros, planilha, max_linhas)
    return planilha


def _conferir_tamanho(tamanho: int, max_mb: float) -> None:
    if tamanho > max_mb * 1024 * 1024:
        real = f"{tamanho / 1024 / 1024:.1f}".replace(".", ",")
        raise ErroLeitura(
            f"O arquivo tem {real} MB e o limite deste contrato é {max_mb:g} MB. Divida e reenvie."
        )


def _montar(registros: Iterator[list[str]], planilha: Planilha, max_linhas: int) -> None:
    em_branco = 0
    for numero, celulas in enumerate(registros, start=1):
        if not any(c.strip() for c in celulas):
            em_branco += 1
            continue
        if not planilha.cabecalho:
            while not celulas[-1].strip():
                celulas.pop()
            if len(celulas) > MAX_COLUNAS:
                raise ErroLeitura(f"O cabeçalho tem {len(celulas)} colunas e o limite é {MAX_COLUNAS}.")
            planilha.cabecalho = [c.strip() for c in celulas]
            em_branco = 0
            continue
        if len(planilha.linhas) >= max_linhas:
            raise ErroLeitura(f"O arquivo tem mais de {max_linhas} linhas, que é o limite. Divida e reenvie.")
        # Em branco só conta quando há dados depois: sobra no fim do arquivo não interessa.
        planilha.linhas_em_branco += em_branco
        em_branco = 0
        planilha.linhas.append(Linha(numero, celulas))
    if not planilha.cabecalho:
        raise ErroLeitura("O arquivo está vazio.")


# --- CSV ---------------------------------------------------------------------------------------


def _registros_csv(conteudo: bytes, planilha: Planilha) -> Iterator[list[str]]:
    if conteudo.startswith(_ZIP):
        raise ErroLeitura("O arquivo é um Excel com nome de .csv. Renomeie para .xlsx ou exporte como CSV.")
    texto, planilha.encoding = _decodificar(conteudo)
    if achado := _EMBARALHADO.search(texto):
        _acento_trocado(planilha, achado[0], texto.count("\n", 0, achado.start()) + 1)
    planilha.separador = _detectar_separador(texto)
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=planilha.separador, strict=True)
    try:
        yield from leitor
    except csv.Error as erro:
        raise ErroLeitura(
            f"Há aspas abertas ou mal fechadas perto da linha {leitor.line_num}. Corrija e reenvie."
        ) from erro


def _acento_trocado(planilha: Planilha, como: str, linha: int) -> None:
    mensagem = (
        f"Há acentos trocados, como '{como}' perto da linha {linha}. O arquivo pode ter sido aberto e salvo "
        "com a codificação errada. Confira na origem."
    )
    planilha.avisos.append(("acento_embaralhado", mensagem))


def _decodificar(conteudo: bytes) -> tuple[str, str]:
    if conteudo.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ErroLeitura("O arquivo está em UTF-16. No Excel, salve como 'CSV UTF-8' e reenvie.")
    if b"\0" in conteudo:
        raise ErroLeitura("O arquivo tem caracteres nulos e parece corrompido. Exporte de novo e reenvie.")
    try:
        return conteudo.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError as erro:
        estragados = conteudo.decode("utf-8", "replace").count("\ufffd")
        if len(_LETRA_UTF8.findall(conteudo)) > estragados:  # é UTF-8 com defeito, não outro encoding
            linha = conteudo.count(b"\n", 0, erro.start) + 1
            raise ErroLeitura(
                f"O arquivo está em UTF-8, mas tem caracteres estragados; o primeiro fica perto da linha {linha}. "
                "Exporte de novo e reenvie."
            ) from erro
    # latin-1 aceita qualquer byte. Na faixa 80-9F ele só produz caractere de controle: ali o
    # arquivo é o cp1252 do Windows, que tem aspas curvas, travessão e euro nessas posições.
    if re.search(rb"[\x80-\x9f]", conteudo):
        try:
            return conteudo.decode("cp1252"), "cp1252"
        except UnicodeDecodeError:
            pass
    return conteudo.decode("latin-1"), "latin-1"


def _detectar_separador(texto: str) -> str:
    """Escolhe o separador que divide mais linhas da amostra no mesmo número de colunas do cabeçalho."""

    def nota(separador: str) -> tuple[float, int]:
        linhas = []
        try:
            for linha in csv.reader(io.StringIO(texto, newline=""), delimiter=separador):
                if linha:
                    linhas.append(len(linha))
                if len(linhas) == 50:
                    break
        except csv.Error:
            return 0, 0
        if not linhas or linhas[0] < 2:
            return 0, 0
        return sum(n == linhas[0] for n in linhas) / len(linhas), linhas[0]

    return max(_SEPARADORES, key=nota)


# --- XLSX --------------------------------------------------------------------------------------


def _registros_xlsx(conteudo: bytes, aba: str | None, planilha: Planilha) -> Iterator[list[str]]:
    if not conteudo.startswith(_ZIP):
        raise ErroLeitura("O arquivo não é um Excel válido. Abra no Excel, salve como .xlsx e reenvie.")
    try:
        tem_formula = _inspecionar_zip(conteudo)
        livro = load_workbook(io.BytesIO(conteudo), read_only=True, data_only=True, keep_links=False)
    except ErroLeitura:
        raise
    except Exception as erro:
        raise ErroLeitura(_CORROMPIDO) from erro
    if aba and aba not in livro.sheetnames:
        raise ErroLeitura(f"A aba '{aba}' não existe. Abas do arquivo: {', '.join(livro.sheetnames)}.")
    try:  # o XML de cada aba só é lido aqui
        folha = livro[aba] if aba else _escolher_aba(livro, planilha)
        planilha.aba = folha.title
        if tem_formula:
            _recusar_formula_sem_valor(conteudo, folha)
        folha.reset_dimensions()  # a dimensão gravada no arquivo pode mentir e esconder linhas
        avisado = False
        for numero, linha in enumerate(folha.iter_rows(values_only=True), start=1):
            celulas = [_texto(v) for v in linha]
            if not avisado and (achado := _EMBARALHADO.search("\n".join(celulas))):
                _acento_trocado(planilha, achado[0], numero)
                avisado = True
            yield celulas
    except ErroLeitura:
        raise
    except Exception as erro:
        raise ErroLeitura(_CORROMPIDO) from erro


def _escolher_aba(livro, planilha: Planilha):
    """Sem aba no contrato, só há uma escolha segura: a única aba visível com dados."""

    def tem_dados(folha) -> bool:
        folha.reset_dimensions()
        return any(v not in (None, "") for linha in folha.iter_rows(values_only=True) for v in linha)

    com_dados = [f for f in livro.worksheets if tem_dados(f)]
    visiveis = [f for f in com_dados if f.sheet_state == "visible"]
    if len(visiveis) > 1:
        raise VariasAbas([f.title for f in visiveis])
    if not visiveis:
        raise ErroLeitura("O arquivo não tem dados em nenhuma aba visível.")
    if ocultas := [f.title for f in com_dados if f.sheet_state != "visible"]:
        mensagem = f"Há dados em aba oculta, que não foi lida: {', '.join(ocultas)}."
        planilha.avisos.append(("aba_oculta_ignorada", mensagem))
    return visiveis[0]


def _inspecionar_zip(conteudo: bytes) -> bool:
    """Confere o tamanho descompactado e diz se alguma aba tem fórmula."""
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_DESCOMPACTADO:
            raise ErroLeitura("A planilha descompactada passa do limite de segurança.")
        for info in z.infolist():
            if info.filename.startswith("xl/worksheets/"):
                with z.open(info) as parte:
                    fim = b""
                    while bloco := parte.read(1 << 20):
                        if _FORMULA.search(fim + bloco):
                            return True
                        fim = bloco[-64:]
    return False


def _recusar_formula_sem_valor(conteudo: bytes, folha) -> None:
    """Fórmula nunca calculada chega vazia. Melhor recusar do que perder a célula em silêncio.

    O XML diz a diferença: resultado vazio de verdade tem t="str" e <v></v>; sem cálculo, falta o valor.
    """
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z, z.open(folha._worksheet_path) as parte:
        for _, elemento in iterparse(parte):
            nome = elemento.tag.rpartition("}")[2]
            if nome == "row":
                elemento.clear()
            elif nome == "c":
                filhos = {f.tag.rpartition("}")[2]: f for f in elemento}
                valor = filhos.get("v")
                calculada = valor is not None and (valor.text or elemento.get("t") == "str")
                if "f" in filhos and not calculada:
                    raise ErroLeitura(
                        f"A célula {elemento.get('r', '(sem endereço)')} tem fórmula sem resultado salvo. "
                        "Abra no Excel, salve e reenvie."
                    )


def _texto(valor) -> str:
    match valor:
        case None:
            return ""
        case str():
            return valor
        case bool():
            return TextoLogico("VERDADEIRO" if valor else "FALSO")
        case int():
            return TextoNumerico(valor)
        case float():
            if valor.is_integer() and abs(valor) < 2**53:
                return TextoNumerico(int(valor))
            return TextoNumerico(format(Decimal(repr(valor)), "f"))
        case datetime():
            meia_noite = (valor.hour, valor.minute, valor.second, valor.microsecond) == (0, 0, 0, 0)
            return TextoData(valor.date().isoformat() if meia_noite else valor.isoformat(timespec="seconds"))
        case date():
            return TextoData(valor.isoformat())
        case _:
            return str(valor)
