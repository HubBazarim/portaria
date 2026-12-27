"""Página local de upload e relatórios. `portaria serve` só atende em 127.0.0.1."""

from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from portaria import config, servico
from portaria.cartorio import ausencias
from portaria.concilia.cascata import ErroConciliacao, comparar
from portaria.core import devolutiva
from portaria.core.banco import Banco, ErroBanco
from portaria.core.carga import historico
from portaria.core.contrato import ErroContrato, localizar
from portaria.core.contrato import carregar as abrir_contrato
from portaria.core.validacao import validar_conteudo

HOSTS = ["127.0.0.1", "localhost"]
MAX_CORPO = 201 * 1024 * 1024  # um pouco acima do maior max_mb que um contrato aceita
_CABECALHOS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
    "base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    # Com "no-referrer" o navegador manda "Origin: null" nos formulários, e a proteção abaixo os recusaria.
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}


NumeroLote = Annotated[int, Field(le=2**63 - 1)]  # o maior inteiro que o SQLite aceita


def criar_app() -> FastAPI:
    app = FastAPI(title="Portaria", docs_url=None, redoc_url=None, openapi_url=None)
    modelos = devolutiva.ambiente(html=True)

    @app.middleware("http")
    async def proteger(pedido: Request, seguir):
        """Outro site aberto no navegador não pode enviar arquivo para cá."""
        if pedido.method == "POST":
            origem = pedido.headers.get("origin")
            if origem and urlsplit(origem).netloc != pedido.headers.get("host"):
                return PlainTextResponse("Pedido vindo de outro site.", 403)
            tamanho = pedido.headers.get("content-length", "")
            if not tamanho.isdigit():
                return PlainTextResponse("Informe o tamanho do envio.", 411)
            if int(tamanho) > MAX_CORPO:
                return PlainTextResponse("Arquivo grande demais.", 413)
        resposta = await seguir(pedido)
        resposta.headers.update(_CABECALHOS)
        return resposta

    # Por fora de tudo: recusa nome de host estranho (ataque de DNS rebinding).
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)

    @app.exception_handler(ErroBanco)
    async def banco_fora(_: Request, erro: ErroBanco):
        return PlainTextResponse(str(erro), 503)

    @app.exception_handler(Exception)
    async def inesperado(_: Request, erro: Exception):
        return PlainTextResponse(
            f"Erro inesperado ({type(erro).__name__}). Veja o terminal da Portaria.", 500
        )

    def pagina_inicial(erro: str = "", codigo: int = 200) -> HTMLResponse:
        with Banco(config.banco()) as banco:
            lotes = historico(banco, limite=20)
        contratos = sorted(p.stem for p in config.pasta_contratos().glob("*.yaml"))
        html = modelos.get_template("inicio.html.j2").render(
            contratos=contratos, lotes=lotes, erro=erro, situacoes=devolutiva.STATUS
        )
        return HTMLResponse(html, codigo)

    def relatorio(d: devolutiva.Devolutiva) -> HTMLResponse:
        return HTMLResponse(modelos.get_template("relatorio.html.j2").render(d=d, web=True))

    def buscar(lote_id: int) -> devolutiva.Devolutiva:
        with Banco(config.banco()) as banco:
            d = devolutiva.do_banco(banco, lote_id)
        if d is None:
            raise HTTPException(404, "Lote não encontrado.")
        return d

    @app.get("/")
    def inicio():
        return pagina_inicial()

    @app.post("/enviar")
    def enviar(
        contrato: Annotated[str, Form()],
        acao: Annotated[Literal["conferir", "gravar"], Form()],
        arquivo: Annotated[UploadFile, File()],
        de_novo: Annotated[bool, Form()] = False,
    ):
        try:
            c = abrir_contrato(localizar(contrato, config.pasta_contratos()))
        except ErroContrato as erro:
            return pagina_inicial(str(erro), 400)
        if not arquivo.filename:
            return pagina_inicial("Escolha um arquivo antes de enviar.", 400)
        # Lê um byte além do limite: basta para o validador recusar sem guardar o resto.
        conteudo = arquivo.file.read(int(c.arquivo.max_mb * 1024 * 1024) + 1)
        resultado = validar_conteudo(conteudo, arquivo.filename, c, arquivo.size)
        if acao == "conferir":
            return relatorio(devolutiva.de_resultado(resultado))
        with Banco(config.banco()) as banco:
            return relatorio(servico.receber(banco, resultado, de_novo=de_novo).devolutiva)

    @app.get("/comparar")
    def comparar_lotes(a: NumeroLote, b: NumeroLote, periodo: str = ""):
        try:
            with Banco(config.banco()) as banco:
                contrato = servico.contrato_do_lote(banco, a, config.pasta_contratos())
                c = comparar(banco, contrato, a, b, periodo or None)
        except (ErroConciliacao, ErroContrato) as erro:
            return pagina_inicial(str(erro), 400)
        return HTMLResponse(modelos.get_template("conciliacao.html.j2").render(c=c, web=True))

    @app.get("/lotes/{lote_id}")
    def lote(lote_id: NumeroLote):
        return relatorio(buscar(lote_id))

    @app.post("/lotes/{lote_id}/ausentes")
    def ausentes(
        lote_id: NumeroLote,
        acao: Annotated[Literal["retirar", "devolver"], Form()],
        periodo: Annotated[str, Form()] = "",
    ):
        try:
            with Banco(config.banco()) as banco:
                c = servico.contrato_do_lote(banco, lote_id, config.pasta_contratos())
                ausencias.decidir(banco, c, lote_id, retirar=acao == "retirar", periodo=periodo)
        except (ausencias.ErroAusencia, ErroContrato) as erro:
            return pagina_inicial(str(erro), 400)
        return RedirectResponse(f"/lotes/{lote_id}#faltas", 303)

    @app.get("/lotes/{lote_id}/mensagem.txt")
    def mensagem(lote_id: NumeroLote):
        return PlainTextResponse(devolutiva.mensagem(buscar(lote_id)))

    @app.get("/lotes/{lote_id}/quarentena.csv")
    def quarentena(lote_id: NumeroLote):
        return Response(
            devolutiva.quarentena_csv(buscar(lote_id)),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="lote_{lote_id:05d}_quarentena.csv"'},
        )

    return app
