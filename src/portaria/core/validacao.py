"""Valida a estrutura e cada linha. Nada é corrigido em silêncio e a conta sempre fecha."""

import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from portaria.br import cnpj, cpf, datas, decimal
from portaria.br.base import Aviso, Convertido, ErroValor, TextoData, TextoLogico, TextoNumerico

from .contrato import DINHEIRO, Coluna, Contrato, esconder, normalizar
from .leitura import ErroLeitura, Linha, Planilha, ler, ler_caminho

ERROS_EXCEL = frozenset(
    [
        "#N/A",
        "#N/D",
        "#REF!",
        "#VALUE!",
        "#VALOR!",
        "#DIV/0!",
        "#NAME?",
        "#NOME?",
        "#NUM!",
        "#NÚM!",
        "#NULL!",
        "#NULO!",
    ]
)
_MAX_BANCO = 2**63 - 1
_MUDOU_NO_EXCEL = {  # em coluna de texto, o que o Excel mostra pode não ser o que a pessoa digitou
    TextoNumerico: Aviso(
        "texto_veio_como_numero", "O Excel guardou como número; zeros à esquerda podem ter se perdido."
    ),
    TextoData: Aviso(
        "texto_veio_como_data", "O Excel guardou como data. Um código como 3-5 vira data sozinho: confira."
    ),
    TextoLogico: Aviso(
        "texto_veio_como_logico", "O Excel guardou como verdadeiro ou falso, e não como texto. Confira."
    ),
}


@dataclass(frozen=True, slots=True)
class Ocorrencia:
    linha: int | None
    coluna: str
    regra: str
    valor: str
    mensagem: str
    grave: bool = True


@dataclass(frozen=True, slots=True)
class LinhaAceita:
    numero: int
    valores: tuple


@dataclass
class Resultado:
    contrato: Contrato
    arquivo: str
    sha256: str = ""
    encoding: str = ""
    separador: str = ""
    aba: str = ""
    cabecalho: list[str] = field(default_factory=list)
    recebidas: int = 0
    linhas_em_branco: int = 0
    linhas_com_erro: int = 0
    valor_retido: int | None = None  # centavos legíveis das linhas em quarentena; pista para a conciliação
    chaves_retidas: Counter[tuple] = field(default_factory=Counter)  # das linhas em quarentena, como texto
    meses_retidos: Counter[tuple] = field(
        default_factory=Counter
    )  # (chave, mês); mês None quando a data não foi lida
    linhas: list[LinhaAceita] = field(default_factory=list)
    erros: list[Ocorrencia] = field(default_factory=list)
    avisos: list[Ocorrencia] = field(default_factory=list)
    estrutura: list[Ocorrencia] = field(default_factory=list)

    @property
    def status(self) -> str:
        if any(o.grave for o in self.estrutura):
            return "REJEITADO"
        return "COM_QUARENTENA" if self.linhas_com_erro else "ACEITO"

    @property
    def aceitas(self) -> int:
        return 0 if self.status == "REJEITADO" else self.recebidas - self.linhas_com_erro

    @property
    def quarentena(self) -> int:
        """No lote rejeitado, todas as linhas ficam retidas."""
        return self.recebidas - self.aceitas


def validar_arquivo(caminho: Path, contrato: Contrato) -> Resultado:
    return _validar(contrato, caminho.name, lambda opcoes: ler_caminho(caminho, **opcoes))


def validar_conteudo(conteudo: bytes, nome: str, contrato: Contrato, tamanho: int | None = None) -> Resultado:
    return _validar(contrato, nome, lambda opcoes: ler(conteudo, nome, tamanho=tamanho, **opcoes))


def _validar(contrato: Contrato, nome: str, abrir: Callable[[dict], Planilha]) -> Resultado:
    resultado = Resultado(contrato, nome)
    regras = contrato.arquivo
    try:
        planilha = abrir(
            {
                "formatos": regras.formatos,
                "max_mb": regras.max_mb,
                "max_linhas": regras.max_linhas,
                "aba": regras.aba,
            }
        )
    except ErroLeitura as erro:
        resultado.estrutura.append(Ocorrencia(None, "", "leitura", "", str(erro)))
        return resultado
    resultado.sha256 = planilha.sha256
    resultado.encoding, resultado.separador = planilha.encoding, planilha.separador
    resultado.aba, resultado.cabecalho = planilha.aba, planilha.cabecalho
    resultado.recebidas, resultado.linhas_em_branco = len(planilha.linhas), planilha.linhas_em_branco

    resultado.estrutura += [Ocorrencia(None, "", regra, "", texto, False) for regra, texto in planilha.avisos]
    posicoes = _conferir_estrutura(planilha, contrato, resultado)
    if not planilha.linhas:
        resultado.estrutura.append(
            Ocorrencia(
                None, "", "sem_linhas", "", "O arquivo só tem o cabeçalho. Confira se exportou os dados."
            )
        )
    if resultado.status == "REJEITADO":
        return resultado

    _conferir_linhas(planilha, contrato, posicoes, resultado)
    _conferir_chave(contrato, resultado)
    ruins = {o.linha for o in resultado.erros}
    resultado.linhas_com_erro = len(ruins)
    resultado.erros.sort(key=lambda o: o.linha)
    resultado.avisos.sort(key=lambda o: o.linha)
    indices = [list(contrato.colunas).index(c) for c in contrato.chave]
    retidas = [
        (tuple(str(x.valores[i]) for i in indices), x.valores)
        for x in resultado.linhas
        if x.numero in ruins and all(x.valores[i] is not None for i in indices)
    ]
    resultado.chaves_retidas = Counter(chave for chave, _ in retidas)
    if contrato.periodo:
        i = list(contrato.colunas).index(contrato.periodo.coluna)
        resultado.meses_retidos = Counter((c, str(v[i])[:7] if v[i] else None) for c, v in retidas)
    if contrato.conciliacao:
        i = list(contrato.colunas).index(contrato.conciliacao.valor)
        resultado.valor_retido = sum(x.valores[i] or 0 for x in resultado.linhas if x.numero in ruins)
    limite = contrato.politica.max_quarentena_pct
    if len(ruins) * 100 > limite * resultado.recebidas:
        pct = f"{len(ruins) * 100 / resultado.recebidas:.1f}".replace(".", ",")
        resultado.estrutura.append(
            Ocorrencia(
                None,
                "",
                "quarentena_acima_do_limite",
                "",
                f"{len(ruins)} de {resultado.recebidas} linhas têm problema ({pct}%) e o limite é {limite:g}%. "
                "O arquivo inteiro foi recusado: corrija as linhas listadas e reenvie.",
            )
        )
        resultado.linhas = []
    else:
        resultado.linhas = [linha for linha in resultado.linhas if linha.numero not in ruins]
    return resultado


# --- estrutura ---------------------------------------------------------------------------------


def _conferir_estrutura(planilha: Planilha, contrato: Contrato, resultado: Resultado) -> dict[str, int]:
    """Liga cada coluna do contrato à posição no arquivo, por nome e depois por apelido."""
    donos = {normalizar(r): nome for nome, c in contrato.colunas.items() for r in (nome, *c.apelidos)}
    posicoes: dict[str, int] = {}

    def anotar(coluna, regra, mensagem, grave=True):
        resultado.estrutura.append(Ocorrencia(None, coluna, regra, "", mensagem, grave))

    estranhos: list[str] = []
    for i, titulo in enumerate(planilha.cabecalho):
        nome = donos.get(normalizar(titulo))
        if nome is None:
            grave = contrato.politica.coluna_extra == "rejeitar"
            estranhos.append(titulo) if titulo else None
            rotulo = titulo or f"(coluna {i + 1}, sem nome)"
            fim = "Remova e reenvie." if grave else "O conteúdo dela não é usado."
            anotar(rotulo, "coluna_extra", f"A coluna '{rotulo}' não faz parte do combinado. {fim}", grave)
        elif nome in posicoes:
            anotar(nome, "coluna_repetida", f"A coluna '{nome}' aparece mais de uma vez. Deixe só uma.")
        else:
            posicoes[nome] = i
    for nome, coluna in contrato.colunas.items():
        if nome in posicoes:
            continue
        if coluna.obrigatorio:
            como = "Inclua a coluna, ou corrija o título, e reenvie."
            if estranhos:
                lista = ", ".join(f"'{t}'" for t in estranhos[:5]) + (
                    " e outros" if len(estranhos) > 5 else ""
                )
                como = (
                    f"O arquivo tem títulos que não reconhecemos: {lista}. Se um deles é esta coluna, troque o título "
                    f"para '{nome}' e mantenha os dados."
                )
            anotar(nome, "coluna_faltando", f"Falta a coluna '{nome}'. {como}")
        else:
            anotar(
                nome, "coluna_opcional_ausente", f"A coluna opcional '{nome}' não veio; ficou vazia.", False
            )
    return posicoes


# --- linhas ------------------------------------------------------------------------------------


def _conferir_linhas(planilha: Planilha, contrato: Contrato, posicoes: dict[str, int], r: Resultado) -> None:
    plano = [(nome, posicoes.get(nome), c, conversor(c)) for nome, c in contrato.colunas.items()]
    largura = len(planilha.cabecalho)
    for linha in planilha.linhas:
        if problema := _largura(linha, largura, bool(planilha.separador)):
            r.erros.append(problema)
            continue
        valores = []
        for nome, posicao, coluna, converter in plano:
            bruto = "" if posicao is None or posicao >= len(linha.celulas) else linha.celulas[posicao]
            texto = bruto if isinstance(bruto, TextoNumerico | TextoData | TextoLogico) else bruto.strip()
            valor = None
            try:
                if not texto:
                    if coluna.obrigatorio:
                        raise ErroValor("obrigatorio_vazio", f"A coluna '{nome}' é obrigatória. Preencha.")
                else:
                    if texto in ERROS_EXCEL:
                        raise ErroValor(
                            "erro_excel",
                            "A célula tem um erro de fórmula do Excel. Corrija a fórmula na planilha.",
                        )
                    convertido = converter(texto)
                    valor, avisos = convertido.valor, convertido.avisos
                    if coluna.tipo == "texto" and texto != bruto:
                        avisos = (
                            *avisos,
                            Aviso("espacos_removidos", "Espaços no começo ou no fim foram removidos."),
                        )
                    for aviso in avisos:
                        r.avisos.append(
                            Ocorrencia(
                                linha.numero,
                                nome,
                                aviso.regra,
                                _mostrar(bruto, coluna),
                                aviso.mensagem,
                                False,
                            )
                        )
            except ErroValor as erro:
                r.erros.append(
                    Ocorrencia(linha.numero, nome, erro.regra, _mostrar(bruto, coluna), erro.mensagem)
                )
            valores.append(valor)
        r.linhas.append(LinhaAceita(linha.numero, tuple(valores)))


def _largura(linha: Linha, largura: int, veio_de_csv: bool) -> Ocorrencia | None:
    tem = len(linha.celulas)
    # No Excel, célula vazia no fim da linha não é gravada. No CSV, faltar separador é erro.
    if tem < largura and veio_de_csv:
        mensagem = f"A linha tem {tem} colunas e o cabeçalho tem {largura}. Falta uma coluna ou um separador de colunas."
        return Ocorrencia(linha.numero, "", "colunas_a_menos", "", mensagem)
    if any(c.strip() for c in linha.celulas[largura:]):
        mensagem = f"A linha tem {tem} colunas e o cabeçalho tem {largura}. Veja se algum texto tem um separador de colunas no meio."
        return Ocorrencia(linha.numero, "", "colunas_a_mais", "", mensagem)
    return None


def _mostrar(bruto: str, coluna: Coluna) -> str:
    texto = bruto.strip()
    if coluna.mascarar and texto:
        return esconder(texto)
    return texto[:200]


def conversor(coluna: Coluna) -> Callable[[str], Convertido]:
    """Função que converte e confere um valor, conforme a coluna do contrato."""
    match coluna.tipo:
        case "cnpj":
            return cnpj.converter
        case "cpf":
            return cpf.converter
        case "data":
            return lambda texto: datas.converter(texto, coluna.formato)
        case "texto":
            return lambda texto: _texto(texto, coluna)
        case "inteiro":
            return lambda texto: _faixa(_inteiro(texto), coluna)
        case tipo:
            formato = tipo.removeprefix("dinheiro_")
            return lambda texto: _faixa(decimal.converter_dinheiro(texto, formato), coluna)


def _texto(texto: str, coluna: Coluna) -> Convertido:
    if coluna.valores and texto not in coluna.valores:
        raise ErroValor("valor_fora_da_lista", f"Use um destes valores: {', '.join(coluna.valores)}.")
    for tipo, aviso in _MUDOU_NO_EXCEL.items():
        if isinstance(texto, tipo):
            return Convertido(str(texto), (aviso,))
    return Convertido(str(texto))


def _inteiro(texto: str) -> Convertido:
    if not re.fullmatch(r"-?[0-9]{1,19}", texto) or abs(int(texto)) > _MAX_BANCO:
        raise ErroValor("inteiro_invalido", "Use um número inteiro, só com algarismos.")
    return Convertido(int(texto))


def _faixa(convertido: Convertido, coluna: Coluna) -> Convertido:
    valor: Any = convertido.valor
    em_centavos = coluna.tipo in DINHEIRO
    if abs(valor) > _MAX_BANCO:
        raise ErroValor("dinheiro_formato", "O valor é grande demais para ser real. Confira a vírgula.")
    escala = 100 if em_centavos else 1
    if coluna.min is not None and valor < coluna.min * escala:
        raise ErroValor("abaixo_do_minimo", f"O mínimo combinado é {_numero(coluna.min)}.")
    if coluna.max is not None and valor > coluna.max * escala:
        raise ErroValor("acima_do_maximo", f"O máximo combinado é {_numero(coluna.max)}.")
    return convertido


def _numero(valor) -> str:
    return f"{valor}".replace(".", ",")


# --- chave -------------------------------------------------------------------------------------


def _conferir_chave(contrato: Contrato, r: Resultado) -> None:
    if not contrato.chave:
        return
    nomes = list(contrato.colunas)
    indices = [nomes.index(c) for c in contrato.chave]
    rotulo = "+".join(contrato.chave)
    ruins = {o.linha for o in r.erros}
    grupos: dict[tuple, list[LinhaAceita]] = defaultdict(list)
    for linha in r.linhas:
        if linha.numero not in ruins:
            grupos[tuple(linha.valores[i] for i in indices)].append(linha)
    for linhas in grupos.values():
        if len(linhas) == 1:
            continue
        primeira = linhas[0]
        if contrato.politica.chave_repetida == "avisar":
            for linha in linhas[1:]:
                mensagem = (
                    f"Mesmo {' + '.join(contrato.chave)} da linha {primeira.numero}; as duas foram aceitas."
                )
                r.avisos.append(Ocorrencia(linha.numero, rotulo, "chave_repetida", "", mensagem, False))
        elif all(linha.valores == primeira.valores for linha in linhas):
            for linha in linhas[1:]:
                mensagem = f"É cópia da linha {primeira.numero}, que já entrou. Apague esta."
                r.erros.append(Ocorrencia(linha.numero, rotulo, "linha_repetida", "", mensagem))
        else:
            for linha in linhas:
                outras = ", ".join(str(o.numero) for o in linhas if o is not linha)
                mensagem = f"Mesmo {' + '.join(contrato.chave)} da linha {outras}, com dados diferentes. Deixe só a correta."
                r.erros.append(Ocorrencia(linha.numero, rotulo, "chave_conflitante", "", mensagem))
