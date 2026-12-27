"""`portaria init`: infere um rascunho de contrato a partir de uma amostra, para você revisar."""

import re
from itertools import combinations

from portaria.br import cnpj, cpf, datas, decimal
from portaria.br.base import ErroValor, TextoData, TextoNumerico

from .contrato import ErroContrato, normalizar
from .leitura import Planilha

_AMOSTRA = 1000


def _falhas(valores: list[str], converter, *args) -> int:
    total = 0
    for v in valores:
        try:
            converter(v, *args)
        except ErroValor:
            total += 1
    return total


def _inteiro(texto: str) -> None:
    # Zero à esquerda é código, não quantidade.
    if not re.fullmatch(r"-?(0|[1-9][0-9]{0,17})", texto):
        raise ErroValor("inteiro_invalido", "")


def inferir_tipo(valores: list[str]) -> tuple[str, str | None, int]:
    """(tipo, formato, quantos valores não servem). Aceita até 5% de falha; na dúvida, texto."""
    candidatos = [("cnpj", None, cnpj.converter), ("cpf", None, cpf.converter)]
    candidatos += [("data", f, lambda v, f=f: datas.converter(v, f)) for f in datas.FORMATOS]
    candidatos.append(("inteiro", None, _inteiro))
    if any("," in v for v in valores) or all(isinstance(v, TextoNumerico) for v in valores):
        candidatos.append(("dinheiro_br", None, lambda v: decimal.converter_dinheiro(v, "br")))
    if any("." in v for v in valores):
        candidatos.append(("dinheiro_ponto", None, lambda v: decimal.converter_dinheiro(v, "ponto")))
    for tipo, formato, converter in candidatos if valores else []:
        falhas = _falhas(valores, converter)
        if falhas <= len(valores) * 0.05:
            return tipo, formato, falhas
    return "texto", None, 0


def _chave(colunas: dict[str, list[str]], cheias: list[str]) -> list[str]:
    """Menor combinação de até 3 colunas preenchidas que não se repete na amostra."""
    for tamanho in (1, 2, 3):
        for nomes in combinations(cheias[:12], tamanho):
            linhas = list(zip(*(colunas[n] for n in nomes), strict=True))
            if len(set(linhas)) == len(linhas):
                return list(nomes)
    return []


def gerar(planilha: Planilha, nome: str) -> str:
    colunas: dict[str, list[str]] = {}
    linhas_yaml = []
    cheias = []
    for i, titulo in enumerate(planilha.cabecalho):
        coluna = normalizar(titulo) or f"coluna_{i + 1}"
        apelido = ""
        if not coluna[0].isalpha():
            coluna = f"c_{coluna}"
            apelido = f", apelidos: [{normalizar(titulo)}]"
        coluna = coluna[:50].rstrip("_")
        if coluna in colunas:
            raise ErroContrato(f"A coluna '{titulo}' aparece mais de uma vez. Corrija a amostra antes.")
        celulas = [linha.celulas[i] if i < len(linha.celulas) else "" for linha in planilha.linhas[:_AMOSTRA]]
        celulas = [c if isinstance(c, TextoData | TextoNumerico) else c.strip() for c in celulas]
        colunas[coluna] = celulas
        preenchidas = [c for c in celulas if c]
        tipo, formato, falhas = inferir_tipo(preenchidas)
        extra = f', formato: "{formato}"' if formato else ""
        if preenchidas and len(preenchidas) == len(celulas):
            extra += ", obrigatorio: true"
            cheias.append(coluna)
        nota = f"  # {falhas} de {len(preenchidas)} valores da amostra não servem" if falhas else ""
        linhas_yaml.append((coluna, tipo, f"  {coluna}: {{ tipo: {tipo}{extra}{apelido} }}{nota}"))
    chave = _chave(colunas, [c for c in cheias if not _valor(linhas_yaml, c)])
    data = next((c for c, tipo, _ in linhas_yaml if tipo == "data"), None)
    dinheiro = next((c for c, tipo, _ in linhas_yaml if tipo.startswith("dinheiro")), None)
    formato = "csv" if planilha.separador else "xlsx"
    aba = f", aba: {_aspas(planilha.aba)}" if planilha.aba else ""
    return "\n".join(
        [
            f"# Rascunho inferido de {min(len(planilha.linhas), _AMOSTRA)} linhas. REVISE tudo antes de usar.",
            f"contrato: {nome}",
            "versao: 1",
            "remetente: preencher",
            f"arquivo: {{ formatos: [{formato}]{aba}, max_mb: 20 }}",
            f"chave: [{', '.join(chave)}]  # não se repete na amostra; confirme se é mesmo a chave",
            *([f"periodo: {{ coluna: {data} }}"] if data else []),
            "colunas:",
            *(texto for *_, texto in linhas_yaml),
            "politica:",
            "  max_quarentena_pct: 5",
            "  coluna_extra: avisar",
            *([f"conciliacao: {{ valor: {dinheiro}, grupos: [] }}"] if dinheiro else []),
            "",
        ]
    )


def _valor(linhas_yaml, coluna) -> bool:
    """Dinheiro e data não são bons candidatos a chave."""
    return any(c == coluna and tipo.startswith(("dinheiro", "data")) for c, tipo, _ in linhas_yaml)


def _aspas(texto: str) -> str:
    return "'" + texto.replace("'", "''") + "'"
