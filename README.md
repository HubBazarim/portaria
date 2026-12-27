# Portaria

## Problema

Áreas comerciais mandam planilhas todo mês. O nome da coluna muda, o CNPJ vira número, o valor vem com
ponto no lugar da vírgula, e o erro só aparece no dashboard. Aí começa a caça ao "de onde veio esse número?".

## O que a Portaria faz

Fica entre quem envia o arquivo e o banco. Cada linha entra ou volta, com o motivo escrito em português para
quem enviou. **Na amostra com 28 linhas problemáticas em 802, ela reteve as 28 e nenhuma correta.**

```
O que corrigir:
  - Linha 62, coluna valor, veio "#N/D": A célula tem um erro de fórmula do Excel. Corrija na origem.
  - Linha 130, coluna data_venda, veio "11/25/2026": A data precisa existir no calendário e estar no
    formato DD/MM/AAAA.
  - Linha 131, coluna cnpj, veio "1,23457E+13": O Excel transformou o CNPJ em número e perdeu dígitos.
    Formate a coluna como Texto e digite de novo.
```

## Evidências

| O que | Resultado | Como reproduzir |
|---|---|---|
| Erros plantados encontrados | todos os do [gabarito](samples/gabarito.json), com as 36 regras, 0 alarme falso | `python -m pytest tests/test_validacao.py -q` |
| A conta fecha | 802 recebidas = 774 aceitas + 28 em quarentena | `portaria check samples/erros_de_linha.csv -c vendas` |
| 100 mil linhas (i5-10400F, 16 GB) | CSV 4 a 5 s · XLSX 17 a 21 s | `python scripts/medir_tempo.py` |

O mesmo arquivo enviado duas vezes entra uma só, e uma queda no meio da carga não deixa nada pela metade
(`python -m pytest tests/test_carga.py -q`).

### O mês fechado que muda sem aviso (v1.1)

`portaria fechar vendas 2026-10` fotografa os números de outubro. Se um reenvio mexer neles, a Portaria avisa
quem opera e pergunta a quem enviou:

```
ALERTA: 2026-10 estava fechado e mudou. Total: R$ 1.154.488,66 -> R$ 1.154.365,21
```

Mês aberto não gera alerta. Para ver acontecer: `load samples/limpo.csv`, `fechar vendas 2026-10` e
`load samples/reenvio_alterado.csv`, sempre com `-c vendas` no `load`.

### A venda que some no reenvio

Faltar no arquivo não prova cancelamento. A Portaria mostra o que não veio, e uma pessoa decide:

```
FALTOU em 2026-10: 3 linhas que vieram antes não estão neste arquivo (R$ 20.602,14): 000104 / 3, 000176 / 2, 000333 / 3.
```

`portaria ausentes 2 --retirar` tira do total e `--devolver` desfaz. Para ver acontecer, carregue `samples/limpo.csv` e
depois `samples/reenvio_com_falta.csv`.

Há contratos em que a chave se repete, como um recibo pago em duas parcelas. Neles o envio novo troca todas as linhas
daquela chave. Se vier uma a menos, ela sai do total, e a Portaria avisa com o antes e o depois
(`samples/comissoes_sem_parcela.csv`, depois de `samples/comissoes.xlsx`).

### Por que os dois totais não batem (v1.2)

`portaria comparar 1 2` explica a diferença entre duas entregas, chave por chave. Com as amostras `limpo.csv` e
`reenvio_alterado.csv`:

```
Lote 1 (limpo.csv): R$ 3.630.055,29
  saiu: R$ 0,00 (0 chaves)
  entrou: R$ 0,00 (0 chaves)
  em quarentena: R$ 0,00 (0 chaves)
  duplicidade: R$ 0,00 (0 chaves)
  valor alterado: +R$ 376,55 (2 chaves)
  fora da janela: R$ 0,00 (0 chaves)
  não explicado: R$ 0,00
Lote 2 (reenvio_alterado.csv): R$ 3.630.431,84
Diferença: +R$ 376,55
```

O que nenhuma categoria explica aparece em "não explicado", nunca é escondido. Contra um total sem detalhe
(`portaria comparar 1 --total 1.154.488,66`), ela mostra só a diferença e pistas, marcadas como hipóteses.

### O mesmo cliente escrito de formas diferentes (v1.3)

`portaria chaves sugerir clientes` une sozinha só CNPJs idênticos. Matriz e filiais (mesma raiz de 8 posições) são
agrupadas, sem fundir. Nomes parecidos no mesmo município vão para uma fila, e uma pessoa decide em
`portaria chaves revisar clientes`. Toda união pode ser desfeita e toda separação pode ser reaberta, em qualquer ordem.
Quem foi separado não volta a ficar junto por meio de um terceiro cadastro.

Se um CNPJ é corrigido no cadastro e deixa de ser igual, o próximo `chaves sugerir` desliga a união automática e põe o
par na fila. União aprovada por uma pessoa não é desligada: a ferramenta avisa que os CNPJs não combinam mais.

O resultado fica na tabela `chave_final`, refeita a cada carga do cadastro e a cada decisão. Ela só traz quem foi unido a
outro. No Power BI, use junção à esquerda e, onde
vier vazio, o próprio código do cliente: a junção interna perderia todos os demais.

Medido com `python scripts/medir_chaves.py` em 224 cadastros sintéticos rotulados:

| Regra | Quem decide | Certas |
|---|---|---|
| CNPJ idêntico | a ferramenta | 14 de 14 |
| Mesmo nome e município | pessoa | 14 de 14 |
| Nome parecido no mesmo município | pessoa | 17 de 31 (55%) |
| Mesmo nome, CNPJs de empresas diferentes | pessoa | 0 de 14 |

As 14 erradas da terceira linha são nomes como "Padaria Bela Vista II", postos na amostra como armadilha. A última
linha também é armadilha e fica no fim da fila. No total, 45 dos 56 repetidos foram achados: escapam abreviações como
"Pad. Bela Vista". São dados inventados; em um cadastro real os números serão outros.

### Um agente de IA pergunta sem ver as linhas (v1.4)

`portaria mcp` abre um servidor MCP com `listar_datasets`, `perfil` e `agregar`. O agente recebe somas de grupos com 10
registros ou mais, nunca linhas, e não escreve SQL. Perguntado sobre vendas por mês, ele recebe `2026-10: 1154488.66`.
Perguntado por CNPJ, recebe uma recusa. Os dois casos estão em `python -m pytest tests/test_cortina.py -q -k readme`. Agregado não é garantia de anonimato: o que protege e o que não protege está em
[docs/cortina.md](docs/cortina.md).

## Limites

- As amostras são sintéticas. Os resultados mostram que as regras funcionam, não com que frequência esses
  erros acontecem numa empresa real.
- CNPJ e CPF têm só os dígitos conferidos. A Portaria não consulta a Receita: um CNPJ válido pode não existir.
- Um valor errado no formato certo (R$ 100 no lugar de R$ 1.000) entra. O contrato pode limitar mínimo e máximo.
- Venda que some do reenvio continua no total até alguém decidir. Se ninguém ler o aviso, um cancelamento passa
  ([D10](DECISIONS.md)).
- A chave, a coluna de valor e a de período de um contrato não podem mudar depois que há dados: a carga é recusada, porque
  o total antigo mudaria junto. O caminho é outro nome de contrato ([D24](DECISIONS.md)).
- O alerta de mês fechado compara somas e contagens. Duas vendas do mesmo vendedor que trocam de valor entre si não
  mudam nenhuma das duas, e não geram alerta; `portaria comparar` mostra as duas.
- Em célula mesclada do Excel só a primeira linha tem o valor; as outras chegam vazias.
- A unificação de clientes só foi medida em cadastro inventado. A Cortina mostra somas, o que não garante anonimato.
- A página web não tem login. Ela só atende a própria máquina.

## Como usar

No PowerShell, com Python 3.12 ou mais novo. Confira antes com `python --version`: se vier 3.11 ou menos, troque
`python` na primeira linha pelo caminho completo do 3.12.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -c constraints.txt -e ".[dev]"
.venv\Scripts\portaria check samples\erros_de_linha.csv -c vendas
.venv\Scripts\portaria load samples\erros_de_linha.csv -c vendas
.venv\Scripts\portaria serve
```

Com Docker, copie `.env.example` para `.env`, preencha `POSTGRES_PASSWORD` e rode `docker compose up`. A página
abre em http://127.0.0.1:8000 (se a porta estiver ocupada, defina `PORTARIA_PORTA` no `.env`).

> Se o projeto fica em Documentos e o Windows barra a gravação, é o Acesso Controlado a Pastas. Use o Docker
> ou aponte `PORTARIA_DB` e `PORTARIA_DEVOLUTIVAS` para outra pasta.

| Comando | O que faz |
|---|---|
| `portaria init amostra.csv` | rascunho de contrato, para você revisar |
| `portaria check arq.csv -c vendas` | confere e não grava |
| `portaria load arq.csv -c vendas` | confere, grava e escreve a devolutiva; `--de-novo` refaz um arquivo que já entrou |
| `portaria mapear arq.csv -c vendas` | sugere o de-para quando o título de uma coluna mudou |
| `portaria historico vendas` | lotes recebidos |
| `portaria fechar vendas 2026-10` | fotografa o mês; mudança depois disso gera alerta |
| `portaria ausentes 2 --retirar` | tira do total o que faltou no reenvio, com `--devolver` para desfazer |
| `portaria comparar 1 2` | explica a diferença entre dois lotes e grava o relatório em cascata |
| `portaria chaves sugerir\|revisar\|decisoes\|desfazer\|reabrir clientes` | acha clientes repetidos, com decisão humana |
| `portaria mcp` | servidor para agentes de IA, só com somas |
| `portaria serve` | página local, no endereço que aparece na tela |

Saída: `0` tudo aceito · `1` há quarentena · `2` lote rejeitado · `3` erro de uso · `4` falha inesperada.

O combinado com quem envia fica em um arquivo YAML: [contracts/vendas.yaml](contracts/vendas.yaml).
[contracts/comissoes.yaml](contracts/comissoes.yaml) mostra CPF, lista de valores e máximo.

## Arquitetura

```mermaid
flowchart TD
  A[CSV ou XLSX] --> B[Leitura segura<br>tudo como texto]
  B --> C{Estrutura<br>confere?}
  C -- não --> R[Lote rejeitado]
  C -- sim --> D{Regras<br>por linha}
  D -- falhou --> Q[Quarentena]
  D -- passou --> E[(SQLite ou<br>PostgreSQL)]
  R --> M[Devolutiva para<br>quem enviou]
  Q --> M
  E --> P[Power BI ou página web]
  R -. título mudou .-> L[Sugestão de de-para<br>você aprova]
```

`core/` e `br/` não conhecem o modelo de linguagem, e um teste garante isso.

## Uso de IA

**No produto.** O modelo só aparece no `portaria mapear`, para títulos que a similaridade não resolve. Recebe
nomes e tipos de coluna, nunca valores (há um teste para isso), e nada é gravado sem você aprovar. Com
`LLM_MODE=off` todo o resto funciona igual.

**Onde ele erra.** Medido em 21 títulos a ligar e 8 armadilhas (`python scripts/avaliar_depara.py`, 27/12/2026). O
modelo vem de `OLLAMA_MODEL`; use o nome que aparece em `ollama list`:

| | Certas | Ligou o que não devia |
|---|---|---|
| Só similaridade | 4 de 21 | 1 de 8 |
| Com qwen3 4B local | 21 de 21 | 6 de 8 |
| Com llama3.1 8B local | 20 de 21 | 8 de 8 |

O modelo entende sinônimo, mas também liga "Frete" e "Desconto" a `valor`. Por isso ele só sugere.

**Na construção.** Código, testes e textos foram escritos com o Claude Code a partir de [docs/SPEC.md](docs/SPEC.md).
Quem verifica são os testes, o gabarito e a revisão humana.
