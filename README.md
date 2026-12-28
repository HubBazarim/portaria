# Portaria

Confere planilhas e CSVs antes de eles entrarem no banco. O que está certo entra; o que tem erro volta para quem enviou,
com o motivo em português. Roda no seu computador, com SQLite ou PostgreSQL.

É um projeto acadêmico, gratuito e aberto, feito para ajudar quem tem esse problema.

![Página da Portaria: 802 linhas recebidas, 774 aceitas e 28 em quarentena, com o que fazer em seguida](docs/pagina.png)

**[Demonstração](https://portaria-planilhas.vercel.app)** · **[Manual de uso](docs/MANUAL.md)** · **[O que é e quando usar (PDF)](docs/portaria-explicada.pdf)** · [Como usar](#como-usar) ·
[Evidências](#evidências) · [Limites](#limites) · [Arquitetura](#arquitetura) ·
[Uso de IA](#uso-de-ia) · [Decisões](DECISIONS.md)

## Demonstração

**[portaria-planilhas.vercel.app](https://portaria-planilhas.vercel.app)**

Cinco planilhas inventadas, para ver o que passa e o que para. A página roda a conferência de verdade e não guarda nada.
Para abrir no seu computador, depois de instalar: `python -m uvicorn demo.app:app` e http://127.0.0.1:8000.

## Problema

Áreas comerciais mandam planilhas todo mês. O nome da coluna muda, o CNPJ vira número, o valor vem com
ponto no lugar da vírgula, e o erro só aparece no dashboard. Aí começa a caça ao "de onde veio esse número?".

## O que a Portaria faz

É para quem recebe planilhas de outras áreas e responde pelos números. Fica entre quem envia o arquivo e o banco de dados.
Cada linha entra ou volta, com o motivo escrito em português para quem enviou. **Na amostra com 28 linhas problemáticas em 802, ela reteve as 28 e nenhuma correta.**

```
O que corrigir:
  - Linha 62, coluna valor, veio "#N/D": A célula tem um erro de fórmula do Excel. Corrija a fórmula na planilha.
  - Linha 130, coluna data_venda, veio "11/25/2026": A data precisa existir no calendário e estar no
    formato DD/MM/AAAA.
  - Linha 131, coluna cnpj, veio "1,23457E+13": O Excel transformou o CNPJ em número e perdeu dígitos.
    Formate a coluna como Texto e digite de novo.
```

Quatro palavras que aparecem no resto do texto:

- **Contrato:** o combinado com quem envia, em um arquivo YAML: colunas, tipos e regras.
- **Chave:** as colunas que identificam uma linha, como pedido e item.
- **Lote:** cada arquivo recebido ganha um número. `portaria historico` mostra a lista.
- **Quarentena:** as linhas com erro. Ficam guardadas com o motivo, fora do total, até virem corrigidas.

A **devolutiva** é a mensagem pronta para quem enviou. A Portaria a grava em `data/devolutivas`; quem manda é você.

## Evidências

| O que | Resultado | Como reproduzir |
|---|---|---|
| Erros plantados encontrados | todos os do [gabarito](samples/gabarito.json), com as 36 regras, 0 alarme falso | `python -m pytest tests/test_validacao.py -q` |
| A conta fecha | 802 recebidas = 774 aceitas + 28 em quarentena | `portaria check samples/erros_de_linha.csv -c vendas` |
| 100 mil linhas (i5-10400F, 16 GB) | CSV 4 a 5 s · XLSX 17 a 21 s | `python scripts/medir_tempo.py` |

O mesmo arquivo enviado duas vezes entra uma só, e uma queda no meio da carga não deixa nada pela metade
(`python -m pytest tests/test_carga.py -q`).

### O mês fechado que muda sem aviso (v1.1)

`portaria fechar vendas 2026-10` fotografa os números de outubro. Se um reenvio mexer neles, a Portaria avisa você
e põe a pergunta na mensagem para quem enviou:

```
ALERTA: 2026-10 estava fechado e mudou. Total: R$ 1.154.488,66 -> R$ 1.154.365,21
```

Mês aberto não gera alerta. Para ver acontecer: `load samples/limpo.csv`, `fechar vendas 2026-10` e
`load samples/reenvio_alterado.csv`, sempre com `-c vendas` no `load`.

> Cada exemplo desta seção parte de um banco vazio, e os números de lote contam a partir dele. Use um arquivo novo para
> cada um, só na janela atual do PowerShell: `$env:PORTARIA_DB = "data\teste1.db"`, depois `teste2.db`, e assim por diante.

### A venda que some no reenvio

Faltar no arquivo não prova cancelamento. A Portaria mostra o que não veio, e uma pessoa decide:

```
FALTOU em 2026-10: 3 linhas que vieram antes não estão neste arquivo (R$ 20.602,14): 000104 / 3, 000176 / 2, 000333 / 3.
```

`portaria ausentes 2 --retirar` tira do total todas as que faltaram no lote 2 (com `--periodo`, só as de um mês;
com `--item 1`, só a linha 1 da lista). Na página, dá para marcar uma a uma.
`--devolver` diz que não foram canceladas: elas ficam no total, e a pergunta não volta no próximo envio. Uma decisão nova
não mexe no que já foi decidido enquanto houver linha esperando resposta. Para ver acontecer, carregue `samples/limpo.csv`
e depois `samples/reenvio_com_falta.csv`.

Há contratos em que a chave se repete, como um recibo pago em duas parcelas. Neles não dá para saber qual parcela
faltou, então o envio novo troca o conjunto: todas as linhas daquele recibo **no mês que veio**. Se vierem menos linhas, a
diferença sai do total, e a Portaria avisa com o antes e o depois. Os outros meses não são tocados
(`samples/comissoes_sem_parcela.csv`, depois de `samples/comissoes.xlsx`). Se o recibo aparece em outro mês, a Portaria
pergunta se a data foi corrigida ou se são duas parcelas. Se chega só o mês seguinte, ela apenas avisa.

### Por que os dois totais não batem (v1.2)

`portaria comparar 1 2` explica a diferença entre dois envios, chave por chave. Os números são os dos lotes. Com as amostras `limpo.csv` e
`reenvio_alterado.csv`:

```
Lote 1 (limpo.csv): R$ 3.630.055,29
  saiu: R$ 0,00 (0 chaves)
  entrou: R$ 0,00 (0 chaves)
  em quarentena: R$ 0,00 (0 chaves)
  duplicidade: R$ 0,00 (0 chaves)
  valor alterado: +R$ 376,55 (2 chaves)
  fora do mês comparado: R$ 0,00 (0 chaves)
  não explicado: R$ 0,00
Lote 2 (reenvio_alterado.csv): R$ 3.630.431,84
Diferença: +R$ 376,55
```

Aqui a comparação é entre os dois arquivos inteiros, com todos os meses. O alerta de mês fechado, acima, olha só outubro.

O que nenhuma categoria explica aparece em "não explicado", nunca é escondido. Contra um total sem detalhe
(`portaria comparar 1 --total 3.600.000,00`), ela mostra só a diferença e pistas, marcadas como hipóteses.

### O mesmo cliente escrito de formas diferentes (v1.3)

Carregue um cadastro (`portaria load samples/clientes.csv -c clientes`) e rode `portaria chaves sugerir clientes`. Ela une sozinha só CNPJs idênticos. Matriz e filiais (mesma raiz de 8 posições) são
agrupadas, sem fundir. Nomes parecidos no mesmo município vão para uma fila, e uma pessoa decide em
`portaria chaves revisar clientes`. Toda união pode ser desfeita e toda separação pode ser reaberta, em qualquer ordem.
Quem foi separado não volta a ficar junto por meio de um terceiro cadastro.

Se um CNPJ é corrigido no cadastro e deixa de ser igual, o próximo `chaves sugerir` desliga a união automática e põe o
par na fila. União aprovada por uma pessoa não é desligada: a ferramenta avisa que os CNPJs não combinam mais.

O resultado fica na tabela `chave_final`, refeita a cada carga do cadastro e a cada decisão. Ela só traz quem foi unido a
outro. No Power BI, use junção à esquerda e, onde vier vazio, o próprio código do cliente: a junção interna perderia todos os demais.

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
Perguntado por CNPJ, recebe uma recusa. Os dois casos estão em `python -m pytest tests/test_cortina.py -q -k readme`.
Agregado não é garantia de anonimato: o que protege e o que não protege está em
[docs/cortina.md](docs/cortina.md).

## Limites

- As amostras são sintéticas. Os resultados mostram que as regras funcionam, não com que frequência esses
  erros acontecem numa empresa real.
- CNPJ e CPF têm só os dígitos conferidos. A Portaria não consulta a Receita: um CNPJ válido pode não existir.
- Um valor errado no formato certo (R$ 100 no lugar de R$ 1.000) entra. O contrato pode limitar mínimo e máximo.
- Venda que some do reenvio continua no total até alguém decidir. Se ninguém ler o aviso, o total fica maior do que
  deveria ([D10](DECISIONS.md)).
- A chave de um contrato e o tipo de uma coluna não mudam depois que há dados. A coluna de valor e a de período só mudam se
  nenhuma linha que está valendo mudar de valor ou de mês. Fora disso a carga é recusada, e o caminho é outro nome de
  contrato ([D24](DECISIONS.md)).
- O alerta de mês fechado compara somas e contagens. Se duas vendas do mesmo vendedor trocam de valor
  entre si, a soma e a contagem ficam iguais, e não há alerta. `portaria comparar` mostra as duas vendas.
- Em célula mesclada do Excel só a primeira linha tem o valor; as outras chegam vazias.
- A unificação de clientes só foi medida em cadastro inventado. O servidor para agentes de IA mostra somas, o que não garante
  anonimato.
- A página web não tem login. Ela só atende a própria máquina.

## Como usar

O [manual](docs/MANUAL.md) explica cada passo; aqui está o caminho curto. Baixe o projeto (botão **Code** do GitHub, ou
`git clone https://github.com/HubBazarim/portaria.git`) e abra o PowerShell dentro da pasta dele, com Python 3.12 ou mais novo. Confira antes com `python --version`: se vier 3.11 ou menos, troque
`python` na primeira linha pelo caminho completo do 3.12.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -c constraints.txt -e ".[dev]"
.venv\Scripts\portaria check samples\erros_de_linha.csv -c vendas
.venv\Scripts\portaria load samples\erros_de_linha.csv -c vendas
.venv\Scripts\portaria serve
```

Nos exemplos deste texto, `portaria` quer dizer `.venv\Scripts\portaria`. Depois de `.venv\Scripts\activate`, basta
digitar `portaria`. Sem configurar nada, o banco é o arquivo `data/portaria.db` (SQLite). Para consultar por SQL, use a
visão `atual_vendas_mensais`: ela tem uma linha por venda, sempre a versão que vale.

### Com a sua planilha

1. `portaria init minha.xlsx` (ou `.csv`) cria `contracts/minha.yaml` com as colunas e os tipos que ele percebeu.
2. Abra o arquivo e confira **chave**, **valor** (em `conciliacao`), **período** e **tipos**. São eles que não mudam depois
   da primeira carga. Coluna que veio como `texto` por causa de uma célula errada deve ser corrigida agora.
3. `portaria check minha.xlsx -c minha` mostra o que passaria, sem gravar. O nome em `-c` é o do arquivo em `contracts/`.
4. `portaria load minha.xlsx -c minha` grava.

```yaml
chave: [pedido, item]                 # o que identifica uma linha
periodo: { coluna: data }             # de que mês ela é
colunas:
  pedido: { tipo: texto, obrigatorio: true, apelidos: ["Nº do pedido"] }   # outros títulos aceitos
  item:   { tipo: inteiro, obrigatorio: true }
  data:   { tipo: data, formato: "DD/MM/AAAA", obrigatorio: true }
  total:  { tipo: dinheiro_br, obrigatorio: true, min: 0 }                 # 1.234,56
conciliacao: { valor: total, grupos: [] }                                  # o que somar
```

[contracts/vendas.yaml](contracts/vendas.yaml) é um exemplo completo, e
[contracts/comissoes.yaml](contracts/comissoes.yaml) mostra CPF, lista de valores, máximo e parcelas.

### Com Docker

Copie `.env.example` para `.env`, preencha `POSTGRES_PASSWORD` e rode `docker compose up`. A página
abre em http://127.0.0.1:8000 (se a porta estiver ocupada, defina `PORTARIA_PORTA` no `.env`).

> Se o projeto fica em Documentos e o Windows barra a gravação, é o Acesso Controlado a Pastas. Use o Docker
> ou aponte `PORTARIA_DB` (um arquivo) e `PORTARIA_DEVOLUTIVAS` (uma pasta) para outro lugar.

| Comando | O que faz |
|---|---|
| `portaria init minha.csv` | cria um rascunho de contrato em `contracts/`, para você revisar |
| `portaria check arq.csv -c vendas` | confere e não grava |
| `portaria load arq.csv -c vendas` | confere, grava e escreve a devolutiva; `--de-novo` refaz um arquivo que já entrou |
| `portaria mapear arq.csv -c vendas` | sugere o de-para quando o título de uma coluna mudou |
| `portaria historico vendas` | lotes recebidos |
| `portaria fechar vendas 2026-10` | fotografa o mês; mudança depois disso gera alerta |
| `portaria ausentes 2 --retirar` | tira do total o que faltou no lote 2; com `--devolver`, mantém ou devolve; com `--item 1`, só a linha 1 |
| `portaria comparar 1 2` | explica a diferença entre dois lotes e grava o relatório em cascata |
| `portaria chaves sugerir\|revisar\|decisoes\|desfazer\|reabrir clientes` | acha clientes repetidos, com decisão humana |
| `portaria mcp` | servidor para agentes de IA, só com somas |
| `portaria serve` | página local para enviar arquivos e ver os resultados |

Saída: `0` tudo aceito · `1` há quarentena · `2` lote rejeitado · `3` erro de uso · `4` falha inesperada.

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

**No produto.** Há dois pontos de contato com IA, e nenhum deles é necessário para conferir e gravar arquivos.

- `portaria mapear` pede ajuda a um modelo para títulos que a similaridade não resolve. Ele recebe nomes e tipos de coluna,
  nunca valores (há um teste para isso), e nada é gravado sem você aprovar. Com `LLM_MODE=off` só essa ajuda some.
- `portaria mcp`, se você ligar, entrega somas de grupos com 10 registros ou mais ao agente que você conectar.

**Onde ele erra.** Medido em 21 títulos a ligar e 8 armadilhas (`python scripts/avaliar_depara.py`, 27/12/2026). O
modelo vem de `OLLAMA_MODEL`; use o nome que aparece em `ollama list`:

| | Certas | Ligou o que não devia |
|---|---|---|
| Só similaridade | 4 de 21 | 1 de 8 |
| Com qwen3 4B local | 21 de 21 | 6 de 8 |
| Com llama3.1 8B local | 20 de 21 | 8 de 8 |

O modelo entende sinônimo, mas também liga "Frete" e "Desconto" a `valor`. Por isso ele só sugere.

**Na construção.** Código, testes e textos foram escritos com o Claude Code a partir de [docs/SPEC.md](docs/SPEC.md).
Quem verifica são os testes, o gabarito e quatro revisões feitas por IA em sessões separadas, com os achados em
[docs/PROGRESS.md](docs/PROGRESS.md). Nenhuma pessoa revisou o código linha a linha.

## Licença

[MIT](LICENSE): pode usar, copiar, mudar e distribuir, inclusive em trabalho comercial, mantendo o aviso de autoria. Vem sem
garantia.
