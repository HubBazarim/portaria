"""Linha de comando. Saída: 0 tudo aceito, 1 há quarentena, 2 lote rejeitado, 3 erro de uso, 4 falha inesperada."""

import os
import re
import socket
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated

import typer

from portaria import config, servico
from portaria.br.base import ErroValor
from portaria.br.decimal import converter_dinheiro
from portaria.cartorio import ausencias, registro
from portaria.chaves import unificacao
from portaria.concilia import cascata
from portaria.core import devolutiva, mapeamento, rascunho
from portaria.core.banco import Banco, ErroBanco
from portaria.core.carga import conferir_contrato
from portaria.core.carga import historico as listar_lotes
from portaria.core.contrato import Contrato, ErroContrato, carregar, ler_texto, localizar, normalizar
from portaria.core.leitura import ErroLeitura, Planilha, VariasAbas, ler_caminho
from portaria.core.validacao import Resultado, validar_arquivo

app = typer.Typer(
    help="Portaria: confere arquivos antes de entrarem no banco.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,  # o rastro enfeitado pode mostrar valores de célula
)
app_chaves = typer.Typer(help="Acha o mesmo cliente cadastrado de formas diferentes.", no_args_is_help=True)
app.add_typer(app_chaves, name="chaves")
CODIGOS = {"ACEITO": 0, "COM_QUARENTENA": 1, "REJEITADO": 2}


class ErroUso(Exception):
    """Pedido que não dá para atender. Sai com código 3."""


ERROS_DE_USO = (
    ErroUso,
    ErroContrato,
    ErroLeitura,
    ErroBanco,
    ErroValor,
    registro.ErroCartorio,
    ausencias.ErroAusencia,
    cascata.ErroConciliacao,
    unificacao.ErroChaves,
)
ArquivoArg = Annotated[Path, typer.Argument(help="CSV ou XLSX recebido.")]
ContratoOpt = Annotated[str, typer.Option("-c", "--contrato", help="Nome do contrato em contracts/.")]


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
    aba: Annotated[
        str | None, typer.Option(help="Aba do Excel. Só precisa se mais de uma tiver dados.")
    ] = None,
) -> None:
    """Cria um rascunho de contrato a partir de uma amostra, para você revisar."""
    nome = normalizar(nome or _existe(amostra).stem)
    destino = config.pasta_contratos() / f"{nome}.yaml"
    if destino.exists():
        raise ErroUso(f"{destino} já existe. Escolha outro nome com --nome.")
    try:
        planilha = ler_caminho(_existe(amostra), aba=aba)
    except VariasAbas as erro:
        raise ErroUso(f'{erro}\nPara criar o contrato de uma delas: --aba "{erro.abas[0]}"') from erro
    texto = rascunho.gerar(planilha, nome)
    ler_texto(texto, destino.name)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto, encoding="utf-8", newline="\n")
    typer.echo(
        f"Rascunho criado em {destino}. Revise chave, valor, período e tipos: eles não mudam depois da "
        f'primeira carga. Para conferir com ele: portaria check "{amostra}" -c {nome}'
    )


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
    if any(o.regra == "coluna_faltando" for o in resultado.estrutura):
        typer.echo(f'Título diferente? Tente: portaria mapear "{arquivo}" -c {contrato}')
    raise typer.Exit(CODIGOS[resultado.status])


@app.command()
def load(
    arquivo: ArquivoArg,
    contrato: ContratoOpt,
    de_novo: Annotated[bool, typer.Option(help="Faz valer de novo um arquivo que já entrou.")] = False,
) -> None:
    """Valida, grava no banco e escreve a devolutiva para quem enviou."""
    _, c = _abrir(contrato)
    caminho = _existe(arquivo)
    with Banco(config.banco()) as banco:
        conferir_contrato(banco, c)  # antes de validar: com a chave trocada, os erros não seriam do arquivo
        resultado = validar_arquivo(caminho, c)
        recebido = servico.receber(banco, resultado, de_novo=de_novo)
    carga, d = recebido.carga, recebido.devolutiva
    if carga.ja_existia:
        typer.echo(f"Este arquivo já entrou como lote {carga.lote_id}. Nada foi gravado de novo.")
        if carga.superadas:
            typer.echo(
                f"ATENÇÃO: {carga.superadas} linhas dele têm versão mais nova ou foram retiradas, e é a mais nova "
                "que vale. Para voltar a este arquivo, repita com --de-novo."
            )
        if carga.versao_anterior:
            typer.echo(
                f"O contrato mudou: ele entrou com a versão {carga.versao_anterior} e a atual é a {c.versao}. "
                "Para processar com a atual, repita com --de-novo."
            )
        if de_novo and not carga.superadas and not carga.versao_anterior:
            typer.echo(
                f"--de-novo não mudou nada: as linhas dele já são as que valem, e o contrato continua na versão {c.versao}. "
                "Se você mudou o contrato, aumente a versao nele e repita."
                if c.chave
                else "--de-novo não vale para contrato sem chave: o arquivo contaria em dobro."
            )
    else:
        _resumo(resultado, 5)
        _alertas(recebido.alertas)
        for f in d.faltas:
            typer.echo(
                f"FALTOU em {devolutiva.falta_em_texto(f)}" if f.periodo else devolutiva.falta_em_texto(f)
            )
        for o in d.internos:
            typer.echo(f"ATENÇÃO: {o['mensagem']}")
        for o in d.encolheram:
            typer.echo(f"MENOS LINHAS: {o['mensagem']}")
        if d.faltas:
            typer.echo(
                f"Foram canceladas? portaria ausentes {carga.lote_id} --retirar. Não foram? --devolver mantém no total."
            )
        typer.echo(f"Gravado como lote {carga.lote_id}. Devolutiva:")
        for caminho in devolutiva.salvar(d, config.pasta_devolutivas()):
            typer.echo(f"  {caminho}")
    raise typer.Exit(CODIGOS[carga.status])


@app.command()
def mapear(
    arquivo: ArquivoArg,
    contrato: ContratoOpt,
    aceitar: Annotated[
        list[str] | None, typer.Option(help="Aprova direto um par TÍTULO=coluna. Pode repetir.")
    ] = None,
) -> None:
    """Sugere o de-para das colunas que faltam. Só grava o que você aprovar."""
    caminho, c = _abrir(contrato)
    planilha = ler_caminho(
        _existe(arquivo),
        c.arquivo.max_mb,
        formatos=c.arquivo.formatos,
        aba=c.arquivo.aba,
        max_linhas=c.arquivo.max_linhas,
    )
    titulos, faltando = mapeamento.pendencias(c, planilha)
    aprovados: dict[str, str] = {}
    if aceitar:
        for par in aceitar:
            titulo, _, coluna = par.rpartition("=")
            if titulo not in titulos or coluna not in faltando:
                raise ErroUso(
                    f"Par inválido: {par}. Títulos sem dono: {titulos}. Colunas que faltam: {faltando}."
                )
            aprovados[titulo] = coluna
    else:
        for s in _sugestoes(c, planilha):
            alerta = "o modelo sugeriu; confira o significado" if s.origem == "modelo" else "nome parecido"
            if _sim(f"'{s.titulo}' é a coluna '{s.coluna}'? ({alerta})"):
                aprovados[s.titulo] = s.coluna
    if not aprovados:
        sobra = f" Ainda faltam: {', '.join(faltando)}." if faltando else ""
        typer.echo(f"Nada a mapear.{sobra}")
        if faltando and titulos:
            typer.echo(f"Títulos do arquivo sem coluna no contrato: {', '.join(map(repr, titulos))}.")
            # O título vem de fora: só entra em um comando pronto para copiar se for texto simples.
            titulo = next((t for t in titulos if re.fullmatch(r"[\w .,/()-]+", t)), "TÍTULO")
            typer.echo(
                "Se um deles é a coluna que falta, diga qual. Exemplo: "
                f'portaria mapear "{arquivo}" -c {contrato} --aceitar "{titulo}={faltando[0]}"'
            )
        return
    novo = mapeamento.gravar_apelidos(caminho, aprovados)
    plural = "apelido gravado" if len(aprovados) == 1 else "apelidos gravados"
    typer.echo(f"{len(aprovados)} {plural} em {caminho}. O contrato agora é a versão {novo.versao}.")


def _sim(pergunta: str) -> bool:
    """O typer.confirm só entende y e n. Aqui vale s ou n, e Enter é não."""
    while True:
        resposta = typer.prompt(f"{pergunta} [s/N]", default="n", show_default=False).strip().lower()
        if resposta in ("s", "sim", "y", "n", "não", "nao"):
            return resposta[0] in "sy"
        typer.echo("Responda s ou n.")


def _sugestoes(c: Contrato, planilha: Planilha) -> list[mapeamento.Sugestao]:
    from portaria.llm import depara
    from portaria.llm.cliente import LLMIndisponivel

    achadas = mapeamento.sugerir(c, planilha)
    try:
        achadas += depara.sugerir(c, planilha, achadas)
    except LLMIndisponivel as motivo:
        typer.echo(f"Sem ajuda do modelo: {motivo}", err=True)
    return achadas


@app.command()
def historico(
    contrato: Annotated[str | None, typer.Argument(help="Contrato; sem ele, mostra todos.")] = None,
) -> None:
    """Lista os lotes recebidos, do mais novo para o mais antigo."""
    nome = _abrir(contrato)[1].contrato if contrato else None
    with Banco(config.banco()) as banco:
        lotes = listar_lotes(banco, nome)
    if not lotes:
        typer.echo("Nenhum lote gravado.")
    for x in lotes:
        typer.echo(
            f"lote {x['id']} | {x['recebido_em'][:16].replace('T', ' ')} | {x['contrato']} v{x['versao']} | {x['status']} | "
            f"{x['linhas_recebidas']} = {x['aceitas']} + {x['quarentena']} | {x['arquivo']} | {x['sha256'][:12]}"
        )


@app.command()
def fechar(
    contrato: Annotated[str, typer.Argument(help="Nome do contrato.")],
    periodo: Annotated[str, typer.Argument(help="Mês, como 2027-01.")],
    refazer: Annotated[bool, typer.Option(help="Troca a fotografia de um mês já fechado.")] = False,
) -> None:
    """Fotografa os números do mês. Reenvio que mudar o mês fechado gera alerta."""
    _, c = _abrir(contrato)
    with Banco(config.banco()) as banco:
        numeros = registro.fechar(banco, c, periodo, refazer=refazer)
    soma = numeros.get(("", "soma_centavos"))
    total = f", {devolutiva.reais(soma)}" if soma is not None else ""
    typer.echo(f"{periodo} fechado: {numeros['', 'linhas']} linhas{total}.")


@app.command()
def ausentes(
    lote: Annotated[int, typer.Argument(help="Número do lote.", min=1, max=2**63 - 1)],
    retirar: Annotated[bool, typer.Option("--retirar", help="Tira do total. Pode ser desfeito.")] = False,
    devolver: Annotated[
        bool, typer.Option("--devolver", help="Mantém no total, ou desfaz a retirada.")
    ] = False,
    periodo: Annotated[str | None, typer.Option(help="Só um mês, como 2027-01.")] = None,
    item: Annotated[
        list[int] | None, typer.Option(help="Só esta linha, pelo número dela na lista. Pode repetir.")
    ] = None,
) -> None:
    """Mostra o que veio antes e faltou neste lote. Você decide se sai do total."""
    if retirar and devolver:
        raise ErroUso("Escolha --retirar ou --devolver, um dos dois.")
    if item and not (retirar or devolver):
        raise ErroUso("Com --item, diga também --retirar ou --devolver.")
    with Banco(config.banco()) as banco:
        c = servico.contrato_do_lote(banco, lote, config.pasta_contratos())
        if retirar or devolver:
            escolhidas = None
            if item:
                existem = {
                    x["item"]: (x["lote_origem"], x["linha"])
                    for x in devolutiva.do_banco(banco, lote).ausentes
                }
                if fora := sorted(set(item) - set(existem)):
                    raise ErroUso(
                        f"Não há item {', '.join(map(str, fora))} no lote {lote}. Veja os números com: portaria ausentes {lote}"
                    )
                escolhidas = {existem[i] for i in item}
            mudou = ausencias.decidir(banco, c, lote, retirar=retirar, periodo=periodo, linhas=escolhidas)
            typer.echo(
                devolutiva.quantas(mudou, "retirada do total.", "retiradas do total.")
                if retirar
                else devolutiva.quantas(mudou, "confirmada no total.", "confirmadas no total.")
            )
        d = devolutiva.do_banco(banco, lote)
    faltas = [f for f in d.faltas if periodo in (None, f.periodo)]
    for f in faltas:
        typer.echo(devolutiva.falta_em_texto(f))
        for x in f.linhas:
            valor = f" | {devolutiva.reais(x['valor'])}" if x["valor"] is not None else ""
            situacao = "retirada" if x["retirada"] else "mantida no total" if x["decidido_em"] else "no total"
            if x["voltou_em"]:
                situacao = f"voltou no lote {x['voltou_em']}"
            typer.echo(f"  {x['item']}. {x['chave']}{valor} | {situacao}")
    if not faltas:
        typer.echo("Nenhuma linha faltou neste lote.")
    if len(d.ausentes) > 1 and any(f.abertas for f in faltas):
        typer.echo(
            f"Para decidir só uma linha, use o número dela: portaria ausentes {lote} --retirar --item 1"
        )
    if retirar or devolver:
        _alertas(d.alertas)
        devolutiva.salvar(d, config.pasta_devolutivas())


@app.command()
def comparar(
    lote_a: Annotated[int, typer.Argument(help="Primeiro lote.", min=1, max=2**63 - 1)],
    lote_b: Annotated[int | None, typer.Argument(help="Segundo lote.", min=1, max=2**63 - 1)] = None,
    total: Annotated[str | None, typer.Option(help="Total informado por quem enviou, como 1.234,56.")] = None,
    periodo: Annotated[str | None, typer.Option(help="Compara só um mês, como 2027-01.")] = None,
) -> None:
    """Explica a diferença entre dois lotes, ou entre um lote e um total informado."""
    if (lote_b is None) == (total is None) or (total and periodo):
        raise ErroUso("Informe o segundo lote (com --periodo, se quiser) ou --total, um dos dois.")
    with Banco(config.banco()) as banco:
        c = servico.contrato_do_lote(banco, lote_a, config.pasta_contratos())
        if total is not None:
            informado = converter_dinheiro(total.strip(), "br").valor
            typer.echo(cascata.texto_total(cascata.comparar_total(banco, c, lote_a, informado)))
            return
        r = cascata.comparar(banco, c, lote_a, lote_b, periodo)
    typer.echo(cascata.texto(r))
    sufixo = f"_{periodo}" if periodo else ""
    destino = config.pasta_devolutivas() / f"comparacao_{lote_a}_{lote_b}{sufixo}.html"
    destino.parent.mkdir(parents=True, exist_ok=True)
    html = devolutiva.ambiente(html=True).get_template("conciliacao.html.j2").render(c=r)
    destino.write_text(html, encoding="utf-8", newline="")
    typer.echo(f"Relatório: {destino}")


CadastroArg = Annotated[str, typer.Argument(help="Contrato de cadastro, com a seção chaves.")]


@app_chaves.command("sugerir")
def chaves_sugerir(contrato: CadastroArg) -> None:
    """Une CNPJs idênticos e põe nomes parecidos na fila de revisão."""
    _, c = _abrir(contrato)
    with Banco(config.banco()) as banco:
        r = unificacao.sugerir(banco, c)
        fila, presas = len(unificacao.pendentes(banco, c)), unificacao.bloqueadas(banco, c)
    typer.echo(f"{r.clientes} cadastros: {r.unidos} unidos por CNPJ idêntico, {r.novas} sugestões novas.")
    typer.echo(f"{len(r.grupos)} grupos de matriz e filiais, mantidos separados.")
    if r.desligadas:
        typer.echo(
            f"ATENÇÃO: {r.desligadas} uniões automáticas foram desligadas, porque os CNPJs deixaram de ser iguais. "
            "Se ainda são o mesmo cliente, una na revisão."
        )
    for x in r.a_rever[:20]:
        motivo = "matriz e filial" if x["filiais"] else "empresas diferentes"
        typer.echo(
            f"ATENÇÃO: {x['a']} e {x['b']} estão unidos, mas hoje têm CNPJ de {motivo}. Para separar: portaria chaves "
            f"desfazer {contrato} {x['unioes'][0]}"
            + (f" (uniões do grupo: {', '.join(map(str, x['unioes']))})" if len(x["unioes"]) > 1 else "")
        )
    if len(r.a_rever) > 20:
        typer.echo(f"... e mais {len(r.a_rever) - 20} nessa situação.")
    if r.sem_municipio:
        typer.echo(f"{r.sem_municipio} cadastros sem município ficaram fora da comparação por nome.")
    if r.municipios_grandes:
        typer.echo(
            f"{r.municipios_grandes} municípios têm cadastros demais: neles só o nome igual foi comparado."
        )
    if presas:
        typer.echo(
            f"{presas} fora da fila: juntariam cadastros já separados, ou matriz e filial. "
            f"Para ver as separações: portaria chaves decisoes {contrato}"
        )
    typer.echo(f"{fila} na fila. Decida com: portaria chaves revisar {contrato}")


@app_chaves.command("revisar")
def chaves_revisar(
    contrato: CadastroArg,
    por: Annotated[str, typer.Option(help="Quem está decidindo.")] = "analista",
) -> None:
    """Mostra os pares um a um para você unir, recusar ou pular."""
    _, c = _abrir(contrato)
    unidas = recusadas = 0
    vistas: set[int] = set()
    with Banco(config.banco()) as banco:
        # Cada resposta muda o que ainda faz sentido perguntar, então a fila é refeita a cada volta.
        while fila := [s for s in unificacao.pendentes(banco, c) if s["id"] not in vistas]:
            s = fila[0]
            vistas.add(s["id"])
            typer.echo(f"\n[{len(fila)} na fila] {unificacao.REGRAS[s['regra']]} ({s['nota']}%)")
            for x in (s["cliente_mestre"], s["cliente_origem"]):
                typer.echo(f"  {x.codigo} | {x.nome} | {x.municipio} | {x.cnpj or 'sem CNPJ'}")
            if s["junto"]:
                typer.echo(f"  Já unidos a eles, vêm junto: {', '.join(s['junto'])}")
            resposta = (
                typer.prompt("[u]nir, [n]ão são o mesmo, [p]ular, [s]air", default="p").strip().lower()[:1]
            )
            if resposta == "s":
                break
            if resposta == "u":
                decisao = unificacao.decidir(banco, c, s["id"], unir=True, por=por)
                unidas += 1
                typer.echo(f"  Unidos. Para desfazer: portaria chaves desfazer {contrato} {decisao}")
            elif resposta == "n":
                unificacao.decidir(banco, c, s["id"], unir=False, por=por)
                recusadas += 1
                typer.echo(f"  Separados. Para voltar atrás: portaria chaves reabrir {contrato} {s['id']}")
    typer.echo(f"\n{unidas} unida{'s' * (unidas != 1)}, {recusadas} recusada{'s' * (recusadas != 1)}.")


@app_chaves.command("decisoes")
def chaves_decisoes(contrato: CadastroArg) -> None:
    """Lista as uniões e as separações, da mais nova para a mais antiga."""
    _, c = _abrir(contrato)
    with Banco(config.banco()) as banco:
        for d in unificacao.decisoes(banco, c):
            situacao = "ativa" if d["ativo"] else "desfeita" if d["separa"] else "desligada"
            typer.echo(
                f"união {d['id']} | {d['chave_origem']} -> {d['chave_mestre']} | {d['regra']} | "
                f"{d['decidido_por']} | {d['decidido_em'][:16].replace('T', ' ')} | {situacao}"
            )
        for s in unificacao.separacoes(banco, c):
            motivo = "união desfeita" if s["desfeita"] else "recusa"
            typer.echo(f"separação {s['id']} | {s['origem']} e {s['mestre']} | {s['regra']} | {motivo}")


@app_chaves.command("reabrir")
def chaves_reabrir(
    contrato: CadastroArg,
    separacao: Annotated[int, typer.Argument(help="Número da separação.", min=1, max=2**63 - 1)],
) -> None:
    """Volta atrás em uma separação: o par volta a ser só uma pergunta na fila."""
    _, c = _abrir(contrato)
    with Banco(config.banco()) as banco:
        s = unificacao.reabrir(banco, c, separacao)
    typer.echo(
        f"{s['origem']} e {s['mestre']} não estão mais separados. Decida em: portaria chaves revisar {contrato}"
    )


@app_chaves.command("desfazer")
def chaves_desfazer(
    contrato: CadastroArg,
    uniao: Annotated[int, typer.Argument(help="Número da união.", min=1, max=2**63 - 1)],
) -> None:
    """Desliga uma união. O histórico fica guardado."""
    _, c = _abrir(contrato)
    with Banco(config.banco()) as banco:
        d = unificacao.desfazer(banco, c, uniao)
    a, b, outras = d["chave_origem"], d["chave_mestre"], d["ainda_juntos"]
    typer.echo(f"União {uniao} desfeita: {a} e {b}.")
    if outras:
        numeros = ", ".join(map(str, outras))
        typer.echo(
            f"Eles continuam juntos por causa de outras uniões ({numeros}). Para separar, desfaça também."
        )


@app.command()
def serve(
    porta: Annotated[
        int | None, typer.Option(help="Porta local. Sem ela, usa a primeira livre a partir de 8000.")
    ] = None,
) -> None:
    """Abre a página de upload, visível só nesta máquina. O endereço aparece na tela."""
    import uvicorn

    from portaria.web import criar_app

    livre = next((p for p in ([porta] if porta else range(8000, 8020)) if _porta_livre(p)), None)
    if livre is None:
        ocupada = f"A porta {porta} já está em uso" if porta else "As portas de 8000 a 8019 estão em uso"
        raise ErroUso(f"{ocupada} por outro programa. Escolha outra com --porta.")
    typer.echo(f"Portaria aberta em http://127.0.0.1:{livre}. Para fechar, aperte Ctrl+C.")
    uvicorn.run(criar_app(), host="127.0.0.1", port=livre, log_level="warning")


def _porta_livre(porta: int) -> bool:
    with socket.socket() as teste:
        try:
            teste.bind(("127.0.0.1", porta))
        except OSError:
            return False
        return True


def _alertas(alertas: list[dict]) -> None:
    for a in alertas:
        antes, depois = (devolutiva.medida(a[k], a["metrica"]) for k in ("antes", "depois"))
        typer.echo(
            f"ALERTA: {a['periodo']} estava fechado e mudou. {a['grupo'] or 'Total'}: {antes} -> {depois}"
        )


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


@app.command()
def mcp() -> None:
    """Servidor MCP: um agente de IA consulta somas, nunca linhas. Conversa pela entrada e saída padrão."""
    from portaria.cortina.servidor import Cortina, criar

    limite = config.limite_cortina()
    if not limite:
        raise ErroUso("PORTARIA_MCP_LIMITE precisa ser um número maior que zero.")
    if not config.pasta_contratos().is_dir():
        raise ErroUso(f"Pasta de contratos não encontrada: {config.pasta_contratos().absolute()}")
    cortina = Cortina(config.banco_cortina(), config.pasta_contratos(), limite, config.log_cortina())
    criar(cortina).run("stdio")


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
    except ERROS_DE_USO as erro:
        typer.echo(str(erro), err=True)
        codigo = 3
    except typer.Abort:
        typer.echo("Cancelado.", err=True)
        codigo = 3
    except Exception as erro:  # nunca sair com 1, que significa "aceito em parte"
        if os.environ.get("PORTARIA_DEPURAR"):
            raise
        typer.echo(
            f"Erro inesperado ({type(erro).__name__}). Para ver os detalhes, defina PORTARIA_DEPURAR=1 e repita.",
            err=True,
        )
        codigo = 4
    sys.exit(codigo)


if __name__ == "__main__":
    main()
