# Cortina: o que um agente de IA consegue ver

`portaria mcp` é um servidor MCP com três ferramentas: `listar_datasets`, `perfil` e `agregar`. O agente escolhe
uma métrica, dimensões e filtros de igualdade a partir de listas. Ele não escreve SQL e não recebe linhas.

## Como libera um contrato

Sem a seção `cortina`, o contrato é invisível. Chave, CNPJ, CPF, dinheiro e coluna marcada como sensível não podem ser
dimensão. O contrato precisa de `chave` e não pode usar `chave_repetida: avisar`. Coluna nova só aparece depois da
primeira carga com ela.

```yaml
cortina: { metricas: [valor], dimensoes: [vendedor, data_venda] }   # datas viram mês
```

## Como conectar

Na configuração do seu cliente MCP, com caminhos completos (o cliente pode abrir o servidor em outra pasta):

```json
{ "mcpServers": { "portaria": {
    "command": "C:/caminho/portaria/.venv/Scripts/portaria.exe",
    "args": ["mcp"],
    "env": { "PORTARIA_CONTRATOS": "C:/caminho/portaria/contracts",
             "PORTARIA_DB": "C:/caminho/portaria/data/portaria.db",
             "PORTARIA_MCP_LOG": "C:/caminho/portaria/data/cortina.jsonl" } } } }
```

## O que protege

1. **Cubo mínimo.** Os dados são somados uma vez na combinação de todas as dimensões, e combinações com menos de 10
   registros são descartadas. Toda resposta é soma do que sobrou. Subtrair uma resposta de outra não isola o grupo
   descartado, porque ele não entrou em nenhuma. Um valor sozinho entre vazios segue a mesma regra.
2. **Mesma resposta para o que é pequeno e o que não existe.** Filtrar por alguém com 3 vendas ou por um nome
   inventado devolve a mesma coisa.
3. **Retrato fixo por sessão.** Cargas novas não mudam os números enquanto o servidor está aberto.
4. **Limite de 100 consultas por sessão** (`PORTARIA_MCP_LIMITE`), contando as recusadas.
5. **Log sem valores.** Cada chamada, até a que falha, vai para `data/cortina.jsonl`, sem o valor filtrado. Sem log,
   não há resposta.
6. **Texto de planilha é dado.** Nomes de grupos perdem caracteres de controle e são cortados em 60 letras.
7. **Conexão somente leitura.** No PostgreSQL, dê ao servidor um usuário próprio, que só enxerga a visão:

```sql
CREATE ROLE cortina LOGIN PASSWORD 'troque-esta-senha';
GRANT SELECT ON atual_vendas_mensais TO cortina;   -- repita se o contrato mudar: a visão é recriada
```

Depois aponte `PORTARIA_MCP_DB` para esse usuário.

## O que não protege

**Agregado não é garantia de anonimato.**

- Dez registros podem ser todos do mesmo cliente, ou um deles pode responder por quase toda a soma.
- Quem já sabe o total por outro caminho pode subtrair o que a ferramenta mostra e achar o que ficou de fora.
- Comparar sessões abertas antes e depois de uma carga mostra o que mudou entre elas.
- `parcial: true` revela que existem grupos pequenos, sem dizer quais nem quantos.
- Reiniciar o servidor zera o limite de consultas. O log continua.
- Rótulo cortado ainda é texto livre: ele pode tentar enganar um agente. Por isso a resposta avisa que é dado.
- O nome do vendedor é um dado pessoal. Só o libere se quem usa o agente já pode ver vendas por vendedor.

Os testes em `tests/test_cortina.py` tentam injeção em todos os campos, dimensão de alta cardinalidade e todas as
combinações de perguntas para isolar uma pessoa.
