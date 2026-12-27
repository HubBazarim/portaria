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
from openpyxl.utils import get_column_letter

from portaria.br.base import TextoData, TextoNumerico

MAX_MB = 20
MAX_LINHAS = 500_000
MAX_COLUNAS = 500
MAX_DESCOMPACTADO = 400 * 1024 * 1024
_SEPARADORES = (";", ",", "\t", "|")
_ZIP = b"PK\x03\x04"


class ErroLeitura(Exception):
    """Arquivo que não dá para ler com segurança. A mensagem é para quem enviou."""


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
) -> Planilha:
    _conferir_tamanho(len(conteudo), max_mb)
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
    planilha.separador = _detectar_separador(texto)
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=planilha.separador, strict=True)
    try:
        yield from leitor
    except csv.Error as erro:
        raise ErroLeitura(
            f"Há aspas abertas ou mal fechadas perto da linha {leitor.line_num}. Corrija e reenvie."
        ) from erro


def _decodificar(conteudo: bytes) -> tuple[str, str]:
    if conteudo.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ErroLeitura("O arquivo está em UTF-16. No Excel, salve como 'CSV UTF-8' e reenvie.")
    if b"\0" in conteudo:
        raise ErroLeitura("O arquivo tem caracteres nulos e parece corrompido. Exporte de novo e reenvie.")
    try:
        return conteudo.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError:
        pass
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
        raise ErroLeitura(
            "O Excel está corrompido ou protegido por senha. Salve uma cópia e reenvie."
        ) from erro
    if aba and aba not in livro.sheetnames:
        raise ErroLeitura(f"A aba '{aba}' não existe. Abas do arquivo: {', '.join(livro.sheetnames)}.")
    folha = livro[aba] if aba else livro.worksheets[0]
    planilha.aba = folha.title
    if tem_formula:
        _recusar_formula_sem_valor(conteudo, folha)
    folha.reset_dimensions()  # a dimensão gravada no arquivo pode mentir e esconder linhas
    for linha in folha.iter_rows(values_only=True):
        yield [_texto(v) for v in linha]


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
                        if re.search(rb"<f[ >/]", fim + bloco):
                            return True
                        fim = bloco[-3:]
    return False


def _recusar_formula_sem_valor(conteudo: bytes, valores) -> None:
    """Fórmula nunca calculada chega vazia. Melhor recusar do que perder a célula em silêncio."""
    formulas = load_workbook(io.BytesIO(conteudo), read_only=True, keep_links=False)[valores.title]
    formulas.reset_dimensions()
    valores.reset_dimensions()
    pares = zip(formulas.iter_rows(values_only=True), valores.iter_rows(values_only=True), strict=False)
    for i, (com_formula, com_valor) in enumerate(pares, start=1):
        for j, (f, v) in enumerate(zip(com_formula, com_valor, strict=False), start=1):
            if v is None and f is not None:
                raise ErroLeitura(
                    f"A célula {get_column_letter(j)}{i} tem fórmula sem resultado salvo. "
                    "Abra no Excel, salve e reenvie."
                )


def _texto(valor) -> str:
    match valor:
        case None:
            return ""
        case str():
            return valor
        case bool():
            return "VERDADEIRO" if valor else "FALSO"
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
