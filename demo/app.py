"""Demonstração pública da Portaria. Roda a conferência de verdade e não guarda nada.

Local: python -m uvicorn demo.app:app
"""

import os
import re
import sys
import time
from functools import cache
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

RAIZ = Path(__file__).parent.parent
sys.path.insert(0, str(RAIZ / "src"))  # na hospedagem, o pacote pode não estar instalado
if hasattr(time, "tzset"):  # o servidor usa UTC, e a mensagem mostra a hora para quem está no Brasil
    os.environ["TZ"] = "<-03>3"
    time.tzset()

from fastapi import FastAPI, File, Form, Query, Request, UploadFile  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse  # noqa: E402
from jinja2 import FileSystemLoader  # noqa: E402
from starlette.exceptions import HTTPException  # noqa: E402

from demo.casos import CASOS, MAX_ARQUIVO, conferir  # noqa: E402
from portaria.core import devolutiva  # noqa: E402
from portaria.core.leitura import ler  # noqa: E402

_CABECALHOS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src https://fonts.gstatic.com; img-src data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}
_MARCA = re.compile(r"[0-9]{1,9}\.[0-9]{1,9}")
_TIPOS = {
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

app = FastAPI(title="Portaria", docs_url=None, redoc_url=None, openapi_url=None)
_paginas = devolutiva.ambiente(html=True)
_paginas.loader = FileSystemLoader(Path(__file__).parent / "paginas")


def _pagina(nome: str, codigo: int = 200, **dados) -> HTMLResponse:
    html = _paginas.get_template(nome).render(casos=list(CASOS.values()), **dados)
    return HTMLResponse(html, codigo)


def _aviso(titulo: str, texto: str, codigo: int) -> HTMLResponse:
    return _pagina("aviso.html.j2", codigo, titulo=titulo, texto=texto)


def _grande() -> HTMLResponse:
    return _aviso("Arquivo grande demais", "Aqui o limite é 1 MB. Tente com uma planilha menor.", 413)


@app.middleware("http")
async def proteger(pedido: Request, seguir):
    resposta = None
    if pedido.method == "POST":
        origem = pedido.headers.get("origin")
        tamanho = pedido.headers.get("content-length", "")
        if origem and urlsplit(origem).netloc != pedido.headers.get("host"):
            resposta = _aviso("Pedido recusado", "O envio precisa partir desta página.", 403)
        elif not tamanho.isdigit() or int(tamanho) > MAX_ARQUIVO + 10_000:
            resposta = _grande()
    resposta = resposta or await seguir(pedido)
    resposta.headers.update(_CABECALHOS)
    return resposta


@app.exception_handler(HTTPException)
async def nao_achou(_: Request, erro: HTTPException):
    if erro.status_code == 404:
        return _aviso("Página não encontrada", "Confira o endereço ou volte para o começo.", 404)
    return _aviso("Pedido recusado", "Volte para o começo e tente de novo.", erro.status_code)


@app.exception_handler(RequestValidationError)
async def faltou(_: Request, erro: RequestValidationError):
    return _aviso("Faltou alguma coisa", "Escolha a planilha e o modelo, e envie de novo.", 422)


@app.exception_handler(Exception)
async def falhou(_: Request, erro: Exception):
    resposta = _aviso(
        "Algo falhou aqui", "O erro é da demonstração, não da sua planilha. Tente de novo.", 500
    )
    resposta.headers.update(_CABECALHOS)  # este caminho não passa pela função acima
    return resposta


@cache
def _abertura() -> dict:
    """As linhas da abertura são as da planilha de café, e não um desenho."""
    linhas = {x.numero: x for x in ler(CASOS["cafe"].caminho.read_bytes(), "cafe.xlsx").linhas}
    return {"barrada": linhas[25], "passaram": [linhas[n] for n in (24, 26, 27)]}


@app.get("/")
def inicio():
    return _pagina("inicio.html.j2", **_abertura())


def _marcas(textos: list[str]) -> list[tuple[int, int]]:
    return [tuple(map(int, t.split("."))) for t in textos if _MARCA.fullmatch(t)]


@app.get("/planilhas/{caso}")
def planilha(
    caso: str,
    aceitar: bool = False,
    sai: Annotated[list[str] | None, Query(max_length=50)] = None,
    decidir: bool = False,
):
    if caso not in CASOS:
        raise HTTPException(404)
    v = conferir(CASOS[caso], aceitar=aceitar, retirar=_marcas(sai or []) if decidir else None)
    return _pagina("resultado.html.j2", v=v, d=v.d)


@app.get("/planilhas/{caso}/arquivo")
def baixar(caso: str):
    if caso not in CASOS:
        raise HTTPException(404)
    c = CASOS[caso]
    return FileResponse(c.caminho, media_type=_TIPOS[c.caminho.suffix], filename=c.arquivo)


@app.post("/conferir")
def enviar(caso: Annotated[str, Form()], arquivo: Annotated[UploadFile, File()]):
    if caso not in CASOS or not arquivo.filename:
        return _aviso("Faltou alguma coisa", "Escolha a planilha e o modelo, e envie de novo.", 422)
    conteudo = arquivo.file.read(MAX_ARQUIVO + 1)
    if len(conteudo) > MAX_ARQUIVO:
        return _grande()
    v = conferir(CASOS[caso], conteudo, arquivo.filename)
    return _pagina("resultado.html.j2", v=v, d=v.d)
