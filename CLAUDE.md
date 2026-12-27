# Portaria
Especificação: docs/SPEC.md. Progresso: docs/PROGRESS.md. Decisões: DECISIONS.md.

## Comandos
Precisa de Python 3.12 ou mais novo: confira com `python --version` antes de criar o venv.
```
python -m venv .venv && .venv/Scripts/python -m pip install -c constraints.txt -e ".[dev]"
python -m pytest -q -n auto | python -m ruff check . | python -m portaria.amostras samples
docker compose up
```

## Regras
- Siga as "Regras comuns" da seção 0 de docs/SPEC.md.
- core/ e br/ nunca importam llm/ (tests/test_arquitetura.py garante).
- Ler arquivos como texto; dinheiro em Decimal ou centavos, nunca float.
- Nunca corrigir dado em silêncio. recebidas = aceitas + quarentena.
- Ao LLM vão só cabeçalhos e tipos, nunca valores.
- CNPJ pode ter letras. Nunca usar tipo numérico nem \d{14}.
- mcp 2.x: usar MCPServer. splink 5: conferir a documentação.
- Regra nova de validação exige erro plantado em src/portaria/amostras.py e linha no gabarito.
- Perguntar antes de push, publicar, apagar dados ou usar API paga.
