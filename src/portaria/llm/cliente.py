"""Conversa com o modelo. Devolve só o que passar no esquema; nunca executa nada."""

import logging
import os

from ollama import Client
from pydantic import BaseModel, ValidationError

log = logging.getLogger("portaria.llm")
NUVEM = "https://ollama.com"
MODELO_PADRAO = "qwen3:4b-instruct-2507-q4_K_M"


class LLMIndisponivel(Exception):
    """Sem modelo, sem chave ou resposta inútil. Quem chama segue sem IA."""


def modo() -> str:
    valor = os.environ.get("LLM_MODE") or "local"
    if valor not in ("off", "local", "cloud"):
        raise LLMIndisponivel(f"LLM_MODE={valor} não existe. Use off, local ou cloud.")
    return valor


def _cliente() -> Client:
    if modo() == "local":
        return Client(host=os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434", timeout=120)
    chave = os.environ.get("OLLAMA_API_KEY")
    if not chave:
        raise LLMIndisponivel("LLM_MODE=cloud exige OLLAMA_API_KEY no .env.")
    log.warning("LLM_MODE=cloud: os nomes e tipos das colunas vão para a nuvem (%s).", NUVEM)
    return Client(host=NUVEM, timeout=60, headers={"Authorization": f"Bearer {chave}"})


def perguntar[T: BaseModel](instrucao: str, pedido: str, esquema: type[T]) -> T:
    contexto = int(os.environ.get("OLLAMA_NUM_CTX") or 4096)
    # O Ollama corta o excesso sem avisar. Dois caracteres por token é uma conta folgada.
    if len(instrucao + pedido) > contexto * 2:
        raise LLMIndisponivel("Colunas demais para o contexto do modelo. Aumente OLLAMA_NUM_CTX.")
    cliente = _cliente()
    try:
        resposta = cliente.chat(
            model=os.environ.get("OLLAMA_MODEL") or MODELO_PADRAO,
            messages=[{"role": "system", "content": instrucao}, {"role": "user", "content": pedido}],
            format=esquema.model_json_schema(),
            options={"num_ctx": contexto, "temperature": 0},
        )
    except Exception as erro:  # rede, modelo ausente, tempo esgotado: tudo vira "siga sem IA"
        raise LLMIndisponivel(
            f"O modelo não respondeu ({type(erro).__name__}). O Ollama está ligado?"
        ) from erro
    try:
        return esquema.model_validate_json(resposta["message"]["content"])
    except ValidationError as erro:
        raise LLMIndisponivel("A resposta do modelo não seguiu o formato e foi descartada.") from erro
