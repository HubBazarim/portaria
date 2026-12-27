"""Contrato em YAML: o que o arquivo precisa ter para entrar."""

import re
import unicodedata
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from portaria.br.datas import FORMATOS

from .leitura import MAX_LINHAS, MAX_MB

Nome = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,49}$")]
NUMERICOS = {"inteiro", "dinheiro_br", "dinheiro_ponto"}
DINHEIRO = {"dinheiro_br", "dinheiro_ponto"}


class ErroContrato(Exception):
    """Contrato ausente ou mal escrito. A mensagem aponta o campo."""


def esconder(texto: str) -> str:
    """Só o fim de um valor sensível, para a pessoa se localizar."""
    return "***" + texto[-2:] if len(texto) > 6 else "***"


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Arquivo(_Modelo):
    formatos: list[Literal["csv", "xlsx"]] = Field(default=["csv", "xlsx"], min_length=1)
    aba: str | None = None
    max_mb: float = Field(default=MAX_MB, gt=0, le=200)
    max_linhas: int = Field(default=MAX_LINHAS, gt=0, le=2_000_000)


class Coluna(_Modelo):
    tipo: Literal["texto", "inteiro", "dinheiro_br", "dinheiro_ponto", "data", "cnpj", "cpf"]
    obrigatorio: bool = False
    min: Decimal | None = None
    max: Decimal | None = None
    formato: str | None = None
    valores: list[str] = []
    apelidos: list[str] = []
    sensivel: bool | None = None  # sem declarar, só CPF é sensível

    @property
    def mascarar(self) -> bool:
        return self.tipo == "cpf" if self.sensivel is None else self.sensivel

    @model_validator(mode="after")
    def _coerente(self):
        if (self.min is not None or self.max is not None) and self.tipo not in NUMERICOS:
            raise ValueError(f"min e max só valem para número, não para {self.tipo}")
        if self.tipo == "data" and self.formato not in FORMATOS:
            raise ValueError(f"declare o formato da data: {', '.join(FORMATOS)}")
        if self.tipo != "data" and self.formato is not None:
            raise ValueError("formato só vale para data")
        if self.valores and self.tipo != "texto":
            raise ValueError("valores só vale para texto")
        return self


class Periodo(_Modelo):
    coluna: str


class Politica(_Modelo):
    max_quarentena_pct: float = Field(default=5, ge=0, le=100)
    coluna_extra: Literal["avisar", "rejeitar"] = "avisar"
    chave_repetida: Literal["quarentena", "avisar"] = "quarentena"
    linha_ausente: Literal["avisar", "ignorar"] = "avisar"  # ignorar: cada arquivo traz só o que é novo


class Conciliacao(_Modelo):
    valor: str
    grupos: list[str] = []


class Chaves(_Modelo):
    """Colunas que descrevem o cliente, para achar o mesmo cadastro escrito de formas diferentes."""

    codigo: str
    cnpj: str
    nome: str
    municipio: str


class Cortina(_Modelo):
    """O que um agente de IA pode consultar, sempre somado. Sem esta seção, o contrato é invisível para ele."""

    metricas: list[str] = []
    dimensoes: list[str] = Field(min_length=1)


class Contrato(_Modelo):
    contrato: Nome
    versao: int = Field(ge=1)
    remetente: str
    arquivo: Arquivo = Arquivo()
    chave: list[str] = []
    periodo: Periodo | None = None
    colunas: dict[Nome, Coluna] = Field(min_length=1)
    politica: Politica = Politica()
    conciliacao: Conciliacao | None = None
    chaves: Chaves | None = None
    cortina: Cortina | None = None

    @model_validator(mode="after")
    def _referencias(self):
        for nome in self.chave:
            if not self._coluna(nome, "chave").obrigatorio:
                raise ValueError(f"a coluna '{nome}' faz parte da chave e precisa de obrigatorio: true")
        if self.periodo and self._coluna(self.periodo.coluna, "periodo").tipo != "data":
            raise ValueError(f"periodo.coluna precisa ser do tipo data, e '{self.periodo.coluna}' não é")
        if self.conciliacao:
            if self._coluna(self.conciliacao.valor, "conciliacao").tipo not in DINHEIRO:
                raise ValueError(
                    f"conciliacao.valor precisa ser dinheiro, e '{self.conciliacao.valor}' não é"
                )
            for grupo in self.conciliacao.grupos:
                if self._coluna(grupo, "conciliacao.grupos").mascarar:
                    raise ValueError(
                        f"conciliacao.grupos não aceita '{grupo}': é sensível e sairia nos relatórios"
                    )
        if self.chaves:
            if self.chave != [self.chaves.codigo]:
                raise ValueError("chaves.codigo precisa ser a única coluna de chave")
            if self._coluna(self.chaves.cnpj, "chaves").tipo != "cnpj":
                raise ValueError(f"chaves.cnpj precisa ser do tipo cnpj, e '{self.chaves.cnpj}' não é")
            for nome in (self.chaves.nome, self.chaves.municipio):
                self._coluna(nome, "chaves")
        if self.cortina:
            if not self.chave:
                raise ValueError(
                    "cortina precisa de chave: sem ela, a mesma linha reenviada parece um grupo grande"
                )
            if self.politica.chave_repetida == "avisar":
                raise ValueError(
                    "cortina não combina com chave_repetida: avisar, que conta a mesma linha várias vezes"
                )
            for nome in self.cortina.metricas:
                if self._coluna(nome, "cortina").tipo not in {"inteiro", *DINHEIRO} or nome in self.chave:
                    raise ValueError(
                        f"cortina.metricas aceita dinheiro ou inteiro fora da chave, não '{nome}'"
                    )
            for nome in self.cortina.dimensoes:
                if (
                    self._coluna(nome, "cortina").tipo not in {"texto", "inteiro", "data"}
                    or nome in self.chave
                ):
                    raise ValueError(f"cortina.dimensoes não aceita '{nome}': chave, documento ou dinheiro")
                if self.colunas[nome].mascarar:
                    raise ValueError(f"cortina.dimensoes não aceita '{nome}': é sensível")
        for nome, coluna in self.colunas.items():
            if coluna.tipo in DINHEIRO and f"{nome}_centavos" in self.colunas:
                raise ValueError(
                    f"'{nome}_centavos' é o nome que o banco usa para '{nome}'. Renomeie uma delas"
                )
        donos: dict[str, str] = {}
        for nome, coluna in self.colunas.items():
            for rotulo in {normalizar(r) for r in (nome, *coluna.apelidos)}:
                if not rotulo:
                    raise ValueError(
                        f"um apelido de '{nome}' não tem letra nem número e casaria com título vazio"
                    )
                if donos.setdefault(rotulo, nome) != nome:
                    raise ValueError(f"o nome '{rotulo}' serve para duas colunas: {donos[rotulo]} e {nome}")
        return self

    def _coluna(self, nome: str, onde: str) -> Coluna:
        if nome not in self.colunas:
            raise ValueError(f"{onde} cita a coluna '{nome}', que não está em colunas")
        return self.colunas[nome]


def normalizar(texto: str) -> str:
    """'Preço (R$)' e 'preco_r' são o mesmo nome de coluna."""
    # NFKD separa o acento da letra; os sinais º e ª viram 'o' e 'a'.
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", sem_acento.lower()).strip("_")


def ler_texto(texto: str, origem: str = "contrato") -> Contrato:
    try:
        dados = YAML(typ="safe", pure=True).load(texto)
    except YAMLError as erro:
        marca = getattr(erro, "problem_mark", None)
        onde = f" perto da linha {marca.line + 1}" if marca else ""
        raise ErroContrato(f"{origem}: o YAML está mal formado{onde}.") from erro
    if not isinstance(dados, dict):
        raise ErroContrato(f"{origem}: o YAML está vazio ou não é um contrato.")
    try:
        return Contrato.model_validate(dados)
    except ValidationError as erro:
        problemas = [
            f"  {'.'.join(str(p) for p in e['loc'] if p != '[key]') or 'contrato'}: "
            f"{e['msg'].removeprefix('Value error, ')}"
            for e in erro.errors()
        ]
        raise ErroContrato("\n".join([f"{origem} tem problemas:", *problemas])) from erro


def carregar(caminho: Path) -> Contrato:
    try:
        texto = caminho.read_text(encoding="utf-8")
    except UnicodeDecodeError as erro:
        raise ErroContrato(
            f"{caminho.name} não está em UTF-8. Salve de novo com a codificação UTF-8."
        ) from erro
    except OSError as erro:
        raise ErroContrato(f"Não consegui abrir o contrato {caminho.name}.") from erro
    return ler_texto(texto, caminho.name)


def localizar(referencia: str, pasta: Path) -> Path:
    """Acha o contrato pelo nome do arquivo ou pelo campo `contrato`. Nunca aceita caminho."""
    existentes = sorted(pasta.glob("*.yaml"))
    for caminho in existentes:
        if caminho.stem == referencia:
            return caminho
    for caminho in existentes:
        try:
            if carregar(caminho).contrato == referencia:
                return caminho
        except ErroContrato:
            continue
    nomes = ", ".join(c.stem for c in existentes) or "nenhum"
    raise ErroContrato(f"Contrato '{referencia}' não encontrado em {pasta}. Disponíveis: {nomes}.")
