"""Linha de comando. Saída: 0 tudo aceito, 1 há quarentena, 2 lote rejeitado, 3 erro de uso."""

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated

import typer

from portaria import config
from portaria.core import rascunho
from portaria.core.contrato import Contrato, ErroContrato, carregar, ler_texto, localizar, normalizar
from portaria.core.leitura import ErroLeitura, ler_caminho
from portaria.core.validacao import Resultado, validar_arquivo

app = typer.Typer(
    help="Portaria: confere arquivos antes de entrarem no banco.", no_args_is_help=True, add_completion=False
)
CODIGOS = {"ACEITO": 0, "COM_QUARENTENA": 1, "REJEITADO": 2}

ArquivoArg = Annotated[Path, typer.Argument(help="CSV ou XLSX recebido.")]
ContratoOpt = Annotated[str, typer.Option("-c", "--contrato", help="Nome do contrato em contracts/.")]


class ErroUso(Exception):
    """Pedido que não dá para atender. Sai com código 3."""


def _abrir(referencia: str) -> tuple[Path, Contrato]:
    caminho = localizar(referencia, config.pasta_contratos())
    return caminho, carregar(caminho)


def _existe(arquivo: Path) -> Path:
    if not arquivo.is_file():
        raise ErroUso(f"Arquivo não encontrado: {arquivo}")
    return arquivo


@app.command()
def init(
    amostra: ArquivoArg,
    nome: Annotated[str | None, typer.Option(help="Nome do contrato. Padrão: nome do arquivo.")] = None,
    aba: Annotated[str | None, typer.Option(help="Aba do Excel. Padrão: a primeira.")] = None,
) -> None:
    """Cria um rascunho de contrato a partir de uma amostra, para você revisar."""
    nome = normalizar(nome or _existe(amostra).stem)
    destino = config.pasta_contratos() / f"{nome}.yaml"
    if destino.exists():
        raise ErroUso(f"{destino} já existe. Escolha outro nome com --nome.")
    texto = rascunho.gerar(ler_caminho(_existe(amostra), aba=aba), nome)
    ler_texto(texto, destino.name)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto, encoding="utf-8", newline="\n")
    typer.echo(f"Rascunho criado em {destino}. Revise tipos, chave e limites antes de usar.")


@app.command()
def check(
    arquivo: ArquivoArg,
    contrato: ContratoOpt,
    mostrar: Annotated[int, typer.Option(help="Quantos problemas listar.")] = 20,
) -> None:
    """Valida o arquivo e mostra o que passaria. Não grava nada."""
    _, c = _abrir(contrato)
    resultado = validar_arquivo(_existe(arquivo), c)
    _resumo(resultado, mostrar)
    raise typer.Exit(CODIGOS[resultado.status])


def _resumo(r: Resultado, mostrar: int) -> None:
    origem = f"encoding {r.encoding}, separador {r.separador!r}" if r.separador else f"aba {r.aba!r}"
    typer.echo(f"{r.arquivo} | contrato {r.contrato.contrato} v{r.contrato.versao} | {origem}")
    typer.echo(f"{r.status}: {r.recebidas} recebidas = {r.aceitas} aceitas + {r.quarentena} em quarentena")
    if r.linhas_em_branco:
        typer.echo(f"{r.linhas_em_branco} linhas em branco no meio do arquivo não contam como recebidas.")
    for o in r.estrutura:
        typer.echo(f"  [{'erro' if o.grave else 'aviso'}] {o.mensagem}")
    for titulo, itens in (("Problemas", r.erros), ("Avisos", r.avisos)):
        if itens:
            typer.echo(f"{titulo}: {len(itens)}")
            for o in itens[:mostrar]:
                valor = f" ({o.valor!r})" if o.valor else ""
                typer.echo(f"  linha {o.linha}, {o.coluna or 'linha toda'}{valor}: {o.mensagem}")
            if len(itens) > mostrar:
                typer.echo(f"  ... e mais {len(itens) - mostrar}. Use --mostrar para ver mais.")


def main(argumentos: Sequence[str] | None = None) -> None:
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(errors="replace")  # terminal antigo do Windows não tem todos os acentos
    config.carregar_env()
    # O typer sairia com 2 em erro de digitação, e 2 aqui significa lote rejeitado.
    erro_do_typer = typer.BadParameter.__mro__[1]
    try:
        codigo = app(args=argumentos, prog_name="portaria", standalone_mode=False) or 0
    except erro_do_typer as erro:
        typer.echo(f"Erro de uso: {erro.format_message()}\nVeja: portaria --help", err=True)
        codigo = 3
    except (ErroUso, ErroContrato, ErroLeitura) as erro:
        typer.echo(str(erro), err=True)
        codigo = 3
    except typer.Abort:
        typer.echo("Cancelado.", err=True)
        codigo = 3
    sys.exit(codigo)


if __name__ == "__main__":
    main()
