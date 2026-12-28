"""Página local de upload e relatórios. `portaria serve` só atende em 127.0.0.1."""

from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import Field
from starlette.exceptions import HTTPException as ErroHTTP
from starlette.middleware.trustedhost import TrustedHostMiddleware

from portaria import config, servico
from portaria.cartorio import ausencias
from portaria.concilia.cascata import ErroConciliacao, comparar
from portaria.core import devolutiva
from portaria.core.banco import Banco, ErroBanco
from portaria.core.carga import ContratoMudou, conferir_contrato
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

MarcaDeLinha = Annotated[str, Field(pattern=r"^[0-9]{1,18}\.[0-9]{1,9}$")]  # lote de origem.número da linha


def criar_app() -> FastAPI:
    app = FastAPI(title="Portaria", docs_url=None, redoc_url=None, openapi_url=None)
    modelos = devolutiva.ambiente(html=True)

    def aviso(titulo: str, texto: str, codigo: int) -> HTMLResponse:
        """Todo erro chega como página, com o caminho de volta."""
        html = modelos.get_template("aviso.html.j2").render(titulo=titulo, texto=texto, web=True)
        return HTMLResponse(html, codigo, _CABECALHOS)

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
                return aviso(
                    "Arquivo grande demais", "O máximo por envio é 200 MB. Divida o arquivo e reenvie.", 413
                )
        resposta = await seguir(pedido)
        resposta.headers.update(_CABECALHOS)
        return resposta

    # Por fora de tudo: recusa nome de host estranho (ataque de DNS rebinding).
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)

    @app.exception_handler(ContratoMudou)
    async def contrato_mudou(_: Request, erro: ContratoMudou):
        return aviso("Este contrato mudou, e o arquivo não foi gravado", str(erro), 409)

    @app.exception_handler(ErroBanco)
    async def banco_fora(_: Request, erro: ErroBanco):
        return aviso("O banco não respondeu", str(erro), 503)

    @app.exception_handler(ErroHTTP)
    async def recusado(_: Request, erro: ErroHTTP):
        texto = (
            erro.detail if erro.status_code != 404 or erro.detail != "Not Found" else "Confira o endereço."
        )
        return aviso(
            "Página não encontrada" if erro.status_code == 404 else "Pedido recusado", texto, erro.status_code
        )

    @app.exception_handler(RequestValidationError)
    async def mal_preenchido(_: Request, erro: RequestValidationError):
        campos = ", ".join(sorted({str(e["loc"][-1]) for e in erro.errors()}))
        return aviso("Falta algo no pedido", f"Confira estes campos e tente de novo: {campos}.", 422)

    @app.exception_handler(Exception)
    async def inesperado(_: Request, erro: Exception):
        return aviso(
            "Algo falhou na Portaria",
            f"Erro inesperado ({type(erro).__name__}). Os detalhes estão no terminal em que ela foi aberta.",
            500,
        )

    def pagina_inicial(erro: str = "", codigo: int = 200, escolhido: str = "") -> HTMLResponse:
        with Banco(config.banco()) as banco:
            lotes = servico.recebidos(banco)
            comparaveis = servico.comparaveis(banco, config.pasta_contratos())
        contratos = sorted(p.stem for p in config.pasta_contratos().glob("*.yaml"))
        html = modelos.get_template("inicio.html.j2").render(
            contratos=contratos,
            lotes=lotes,
            comparaveis=comparaveis,
            erro=erro,
            escolhido=escolhido,
            situacoes=devolutiva.STATUS,
            web=True,
        )
        return HTMLResponse(html, codigo)

    def relatorio(d: devolutiva.Devolutiva, banco: Banco | None = None, **extra) -> HTMLResponse:
        if banco:
            extra["posterior"] = servico.posterior(banco, d)
            extra["anterior"] = servico.anterior(banco, d, config.pasta_contratos())
            extra["mensagem"] = devolutiva.mensagem(d)
        return HTMLResponse(modelos.get_template("relatorio.html.j2").render(d=d, web=True, **extra))

    def buscar(banco: Banco, lote_id: int) -> devolutiva.Devolutiva:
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
            return pagina_inicial("Escolha um arquivo antes de enviar.", 400, contrato)
        if (
            acao == "gravar"
        ):  # antes de validar: com a chave trocada, os erros seriam do contrato, e não do arquivo
            with Banco(config.banco()) as banco:
                conferir_contrato(banco, c)
        # Lê um byte além do limite: basta para o validador recusar sem guardar o resto.
        conteudo = arquivo.file.read(int(c.arquivo.max_mb * 1024 * 1024) + 1)
        resultado = validar_conteudo(conteudo, arquivo.filename, c, arquivo.size)
        if acao == "conferir":
            return relatorio(devolutiva.de_resultado(resultado), contrato=contrato)
        with Banco(config.banco()) as banco:
            d = servico.receber(banco, resultado, de_novo=de_novo).devolutiva
            return relatorio(d, banco, contrato=contrato)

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
        with Banco(config.banco()) as banco:
            return relatorio(buscar(banco, lote_id), banco)

    @app.post("/lotes/{lote_id}/ausentes")
    def ausentes(
        lote_id: NumeroLote,
        acao: Annotated[Literal["retirar", "devolver"], Form()],
        periodo: Annotated[str, Form()] = "",
        escolher: Annotated[bool, Form()] = False,
        linha: Annotated[list[MarcaDeLinha] | None, Form()] = None,
    ):
        """Sem `escolher`, vale para todas as linhas do mês. Com ele, só para as marcadas."""
        marcadas = {tuple(map(int, x.split("."))) for x in linha or ()} if escolher else None
        try:
            with Banco(config.banco()) as banco:
                c = servico.contrato_do_lote(banco, lote_id, config.pasta_contratos())
                ausencias.decidir(
                    banco, c, lote_id, retirar=acao == "retirar", periodo=periodo, linhas=marcadas
                )
        except (ausencias.ErroAusencia, ErroContrato) as erro:
            return pagina_inicial(str(erro), 400)
        return RedirectResponse(f"/lotes/{lote_id}#faltas", 303)

    @app.get("/lotes/{lote_id}/mensagem.txt")
    def mensagem(lote_id: NumeroLote):
        with Banco(config.banco()) as banco:
            return PlainTextResponse(devolutiva.mensagem(buscar(banco, lote_id)))

    @app.get("/lotes/{lote_id}/quarentena.csv")
    def quarentena(lote_id: NumeroLote):
        with Banco(config.banco()) as banco:
            d = buscar(banco, lote_id)
        return Response(
            devolutiva.quarentena_csv(d),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="lote_{lote_id:05d}_quarentena.csv"'},
        )

    return app
