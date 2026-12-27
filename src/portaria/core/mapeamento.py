"""De-para de colunas sem IA: nome parecido e conteúdo que serve. Só sugere; quem decide é você."""

from dataclasses import dataclass
from difflib import SequenceMatcher
from io import StringIO
from pathlib import Path

from ruamel.yaml import YAML

from portaria.br.base import ErroValor

from .contrato import Contrato, ErroContrato, ler_texto, normalizar
from .leitura import Planilha
from .validacao import conversor

_ABREVIACOES = {
    "dt": "data",
    "vl": "valor",
    "vlr": "valor",
    "val": "valor",
    "qtd": "quantidade",
    "qtde": "quantidade",
    "cod": "codigo",
    "nr": "numero",
    "num": "numero",
    "cli": "cliente",
    "vend": "vendedor",
    "ped": "pedido",
    "prod": "produto",
}
_VAZIAS = {"do", "da", "de", "dos", "das", "o", "a"}
_NOTA_MINIMA = 0.75
_AMOSTRA = 200


@dataclass(frozen=True)
class Sugestao:
    titulo: str  # como veio no arquivo
    coluna: str  # nome no contrato
    origem: str  # "similaridade" ou "modelo"


def pendencias(contrato: Contrato, planilha: Planilha) -> tuple[list[str], list[str]]:
    """(títulos do arquivo sem dono, colunas do contrato sem título)."""
    donos = {normalizar(r): nome for nome, c in contrato.colunas.items() for r in (nome, *c.apelidos)}
    achadas = {donos.get(normalizar(t)) for t in planilha.cabecalho}
    titulos = [t for t in planilha.cabecalho if t and normalizar(t) not in donos]
    return titulos, [nome for nome in contrato.colunas if nome not in achadas]


def conteudo_serve(contrato: Contrato, planilha: Planilha, titulo: str, coluna: str) -> bool:
    """Pelo menos 90% dos valores da amostra passam na regra da coluna. Roda aqui, sem sair da máquina."""
    posicao, converter = planilha.cabecalho.index(titulo), conversor(contrato.colunas[coluna])
    valores = [linha.celulas[posicao] for linha in planilha.linhas[:_AMOSTRA] if posicao < len(linha.celulas)]
    valores = [v if type(v) is not str else v.strip() for v in valores]
    valores = [v for v in valores if v]
    falhas = 0
    for v in valores:
        try:
            converter(v)
        except ErroValor:
            falhas += 1
    return bool(valores) and falhas <= len(valores) * 0.1


def _palavras(nome: str) -> list[str]:
    return [_ABREVIACOES.get(p, p) for p in normalizar(nome).split("_") if p not in _VAZIAS]


def nota(titulo: str, coluna: str) -> float:
    a, b = _palavras(titulo), _palavras(coluna)
    if a == b:
        return 1.0
    if (b and set(b) <= set(a)) or (a and set(a) <= set(b)):
        return 0.9
    return SequenceMatcher(None, "_".join(a), "_".join(b)).ratio()


def sugerir(contrato: Contrato, planilha: Planilha) -> list[Sugestao]:
    titulos, faltando = pendencias(contrato, planilha)
    notas = {
        (t, c): n
        for t in titulos
        for c in faltando
        if (n := nota(t, c)) >= _NOTA_MINIMA and conteudo_serve(contrato, planilha, t, c)
    }
    sugestoes = []
    for (titulo, coluna), n in notas.items():
        rivais = [m for (t, c), m in notas.items() if (t == titulo) != (c == coluna)]
        if all(n > m for m in rivais):  # empate não é sugestão, é dúvida
            sugestoes.append(Sugestao(titulo, coluna, "similaridade"))
    return sugestoes


def gravar_apelidos(caminho: Path, pares: dict[str, str]) -> Contrato:
    """Acrescenta os apelidos aprovados e sobe a versão. Mantém os comentários do arquivo."""
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 200
    original = caminho.read_text(encoding="utf-8")
    dados = yaml.load(original)
    for titulo, coluna in pares.items():
        dados["colunas"][coluna].setdefault("apelidos", []).append(titulo)
    dados["versao"] += 1
    saida = StringIO()
    yaml.dump(dados, saida)
    novo = ler_texto(saida.getvalue(), caminho.name)  # contrato inválido nunca chega ao disco
    antes = ler_texto(original, caminho.name)
    if novo.model_copy(update={"versao": 0, "colunas": {}}) != antes.model_copy(
        update={"versao": 0, "colunas": {}}
    ):
        raise ErroContrato("A gravação mudaria outras partes do contrato. Inclua o apelido à mão.")
    caminho.write_text(saida.getvalue(), encoding="utf-8", newline="\n")
    return novo
