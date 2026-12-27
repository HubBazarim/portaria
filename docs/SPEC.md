# Portaria

Ferramenta: controle de entrada de dados, com módulos de auditoria e conciliação
Versão 1 · 27/12/2026

> Especificação que deu origem ao projeto, sem o passo a passo de trabalho e o calendário. O que mudou em relação a ela
> está em [DECISIONS.md](../DECISIONS.md).

## 0. Regras de trabalho

### Regras comuns (valem para todas as fases)

- **IA opcional.** Variável `LLM_MODE=off|local|cloud`, com padrão `local`. Tudo o que é essencial funciona com `off`. `cloud` só com chave em `.env` e aviso no log.
- **Determinístico separado do LLM.** `core/` nunca importa `llm/`. Um teste garante isso.
- **Saída do modelo é entrada não confiável.** Valide com JSON Schema ou Pydantic antes de usar. O modelo não executa nada.
- **Segredos fora do código.** `.env` no `.gitignore`, `.env.example` sem valores reais.
- **Dados.** Só sintéticos ou públicos no repositório. Nada de dado pessoal em commit, log, captura de tela ou vídeo.
- **Excel** é apenas entrada. Entrega visual em Power BI ou app web.
- **Qualidade.** `uv` para o ambiente, `ruff` para estilo, `pytest` para testes, versões fixadas no `uv.lock`, GitHub Actions rodando tudo.
- **Honestidade.** Nenhum número no README sem um comando ou consulta que o reproduza. Declare limites e o que foi feito com IA.
- **Pare e pergunte** antes de: publicar ou fazer `git push`, apagar dados, usar API paga, criar conta, instalar algo no Windows ou mudar o escopo.

### Modelo de README executivo

1. **Problema** (3 linhas, em linguagem de negócio).
2. **Resposta ou decisão recomendada**, com o número principal.
3. **Três evidências** (gráfico, tabela ou teste).
4. **Limites**: o que os dados não permitem afirmar.
5. **Como reproduzir** em até 5 comandos.
6. **Arquitetura** em um diagrama.
7. **Uso de IA**: onde entrou, como foi verificada, onde errou.

## 1. Contexto

**Problema.** Áreas comerciais enviam planilhas e CSVs recorrentes. Colunas mudam de nome, decimais vêm com vírgula, CNPJ vira número, o mês passado muda sem aviso e o mesmo cliente aparece de três formas. O erro só é visto no dashboard. A frequência dessa dor é uma **hipótese a validar** com alguém de área comercial.

**Por que agora.** Desde julho de 2026 há [CNPJ com letras](https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/perguntas-e-respostas/cnpj/cnpj-alfanumerico.pdf), e sistemas, painéis e scripts que o tratam como número [podem falhar](https://www.gov.br/fazenda/pt-br/assuntos/noticias/2026/julho/tesouro-nacional-informa-sobre-impacto-da-alteracao-do-cnpj-em-solucoes-que-utilizam-dados-do-orgao).

**Produto.** A Portaria fica entre quem envia o arquivo e o banco de dados. Ela responde: *o que chegou, o que entrou, o que ficou de fora, por quê, o que mudou e de onde veio cada número.*

**Usuários.** O analista (CLI e relatórios), quem envia a planilha (mensagem em português) e um agente de IA (somente agregados, no último módulo).

## 2. Impacto e métricas de sucesso

| Métrica | Como medir | Meta do MVP (proposta) |
|---|---|---|
| Erros plantados detectados | Arquivos de teste com gabarito | 100% das regras cobertas |
| Alarmes falsos | Linhas corretas enviadas à quarentena | 0 nos arquivos de teste |
| Fechamento de contas | recebidas = aceitas + quarentena | Sempre |
| Tempo de processamento | 100 mil linhas em um computador comum | Abaixo de 60 s |
| Tempo do analista por arquivo | Cronometrar antes e depois | Medir e publicar |

As metas são propostas de partida. Publique o que medir, mesmo que fique abaixo.

## 3. Escopo: um núcleo e quatro módulos

A ideia junta o melhor de cinco ferramentas. Para não virar um projeto inchado, o **núcleo funciona sozinho** e cada módulo é opcional, com versão própria.

| Versão | Módulo | Veio de | O que acrescenta |
|---|---|---|---|
| v1.0 | Núcleo | F1 Portaria | Contrato, validação, quarentena, devolutiva, carga |
| v1.1 | Cartório | F5 Cartório de Números | Registro de cada lote e alerta quando período fechado muda |
| v1.2 | Conciliação | F2 Não Bateu | Explica em cascata a diferença entre duas entregas ou contra um total informado |
| v1.3 | Chaves | F3 Chave-Mestra | Detecta o mesmo cliente escrito de formas diferentes |
| v1.4 | Cortina | F4 Cortina | Servidor MCP que entrega perfil e agregados, nunca linhas |

**Fora do escopo:** multiusuário com login, nuvem obrigatória, editor visual de contratos, OCR, qualquer correção silenciosa de dados.

## 4. Arquitetura

```
arquivo CSV/XLSX
   |
   v
[leitura segura] -> tudo como TEXTO, detecta encoding e separador
   |
   v
[contrato YAML] -> estrutura ok?  --não--> lote REJEITADO + mensagem
   | sim                |
   |            (LLM opcional sugere de-para de colunas; você aprova)
   v
[regras por linha] --falhou--> quarentena (motivo por linha e coluna)
   | passou
   v
[carga SQLite/PostgreSQL] -> [cartório] -> [conciliação] -> [chaves]
                                   |
                                   v
                  relatório HTML / Power BI / MCP (só agregados)
```

### Estrutura do repositório

```
portaria/
  src/portaria/
    core/      leitura, contrato, regras, carga (sem LLM)
    br/        cnpj, cpf, datas, decimal
    cartorio/  concilia/  chaves/  cortina/
    llm/       cliente Ollama/API, prompts, schemas
    cli.py     web.py
  contracts/   exemplos .yaml
  samples/     arquivos sintéticos com erros e gabarito
  tests/  docs/  docker-compose.yml  pyproject.toml
```

### Stack e versões verificadas em 27/12/2026 (PyPI)

| Uso | Biblioteca | Versão atual | Observação |
|---|---|---|---|
| Validação | pandera | 0.37.1 | Alternativa: regras próprias, se ficar mais claro |
| CLI | typer | 0.30.1 | Exige Python 3.11+ |
| Web | fastapi | 0.169.0 | Upload e relatórios, só em `127.0.0.1` |
| Excel (entrada) | openpyxl | conferir | `read_only=True`, `data_only=True` |
| LLM | ollama | 0.6.5 | Cliente nativo |
| Chaves (opcional) | splink | 5.0.0 | Versão maior nova; ler a documentação antes |
| MCP | mcp | 2.4.1 | Na v2, [`FastMCP` virou `MCPServer`](https://py.sdk.modelcontextprotocol.io/migration/) |

Use Python 3.12. Confira também o `datacontract-cli` e o padrão ODCS: se couber, exporte o contrato nesse formato em vez de criar um dialeto isolado.

## 5. Contrato, comandos e modelo de dados

### Exemplo de contrato

```yaml
contrato: vendas_mensais
versao: 1
remetente: time-comercial
arquivo: { formatos: [csv, xlsx], aba: Vendas, max_mb: 20 }
chave: [pedido_id, item]
periodo: { coluna: data_venda }
colunas:
  pedido_id:  { tipo: texto, obrigatorio: true }
  item:       { tipo: inteiro, obrigatorio: true, min: 1 }
  cnpj:       { tipo: cnpj, obrigatorio: true }
  data_venda: { tipo: data, formato: "DD/MM/AAAA", obrigatorio: true }
  valor:      { tipo: dinheiro_br, obrigatorio: true, min: 0 }
  vendedor:   { tipo: texto, apelidos: ["representante"] }
politica:
  max_quarentena_pct: 5      # acima disso, rejeita o lote inteiro
  coluna_extra: avisar       # avisar | rejeitar
conciliacao: { valor: valor, grupos: [vendedor] }
```

### Comandos

```
portaria init amostra.csv            # rascunho de contrato para revisar
portaria check arq.csv -c vendas     # valida, não grava
portaria load  arq.csv -c vendas     # valida e grava
portaria historico vendas
portaria fechar vendas 2027-01       # v1.1
portaria comparar LOTE_A LOTE_B      # v1.2
portaria chaves sugerir|revisar      # v1.3
portaria serve      portaria mcp     # web local / v1.4
```

Códigos de saída: `0` tudo aceito, `1` há quarentena, `2` lote rejeitado, `3` erro de uso.

### Tabelas principais

| Tabela | Campos essenciais |
|---|---|
| `lote` | id, contrato, versão, arquivo, sha256, recebido_em, linhas_recebidas, aceitas, quarentena, status |
| `quarentena` | lote_id, linha, coluna, regra, valor (mascarado se sensível), mensagem |
| `registro_lote` | lote_id, período, grupo, métrica, valor (em centavos) |
| `fechamento` | contrato, período, fechado_em |
| `de_para` | chave_origem, chave_mestre, regra, decidido_por, decidido_em, ativo |

## 6. Regras brasileiras e armadilhas

- **Leia tudo como texto** e só depois converta. É o que preserva zeros à esquerda.
- **CNPJ:** 14 posições; as 12 primeiras aceitam `0-9` e `A-Z`; os 2 dígitos verificadores são numéricos. Valor de cada caractere = código ASCII menos 48; módulo 11; pesos do 1º dígito `5,4,3,2,9,8,7,6,5,4,3,2` e do 2º `6,5,4,3,2,9,8,7,6,5,4,3,2`; resto 0 ou 1 gera dígito 0, senão 11 menos o resto ([regra da Receita](https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/perguntas-e-respostas/cnpj/cnpj-alfanumerico.pdf)).
- **Casos de teste conferidos:** `12ABC34501DE35`, `00000000000191`, `00000000E08G12` são válidos. Trocar um dígito verificador deve invalidar.
- **CNPJ vindo do Excel como número:** completar com zeros só se for inteiro puro com até 14 dígitos, sempre com aviso. Em notação científica, rejeitar: há perda de informação.
- **Dinheiro:** `Decimal` ou centavos inteiros, nunca `float`. `1.234,56` e `1234.56` não podem ser adivinhados: o contrato declara o formato.
- **Arquivos:** tente `utf-8-sig` e depois `latin-1`, registrando qual usou.
- **Segurança:** limite de tamanho e de linhas; nome de arquivo enviado nunca vira caminho; não executar macros nem fórmulas; em CSV exportado, neutralizar textos que começam com `=`, `+`, `-` ou `@`.
- **Ollama:** o contexto padrão depende da memória de vídeo e [o excesso é cortado sem erro](https://besk.tech/articles/ollama-context-length). Defina `num_ctx` explicitamente.

## 7. Plano de ação por fases

### Fase 0 · Fundação e problema

- **Fazer:** repositório, `pyproject.toml`, CI, `CLAUDE.md`, gerador de amostras sintéticas com semente fixa e **arquivo de gabarito** listando cada erro plantado.
- **Como:** gerar 3 cenários (limpo, erros de linha, estrutura quebrada) antes de qualquer validador.
- **Aceite:** `uv run pytest` roda; o gerador produz sempre os mesmos arquivos.

### Fase 1 · Leitura segura e regras BR

- **Fazer:** leitor CSV/XLSX, detecção de encoding e separador, módulo `br/`.
- **Como:** testes primeiro, incluindo os três CNPJs acima e testes baseados em propriedades (`hypothesis`).
- **Aceite:** amostras lidas sem perder zeros; todos os vetores passam; arquivo acima do limite é recusado com mensagem clara.

### Fase 2 · Contrato, validação e quarentena

- **Fazer:** carregar YAML, validar estrutura e linhas, política de rejeição, `check` e `init`.
- **Aceite:** 100% dos erros do gabarito encontrados, 0 falso positivo, `recebidas = aceitas + quarentena`.

### Fase 3 · Carga, devolutiva e web

- **Fazer:** `load` em SQLite (PostgreSQL via Docker opcional), idempotência por sha256, mensagem ao remetente, relatório HTML, página de upload.
- **Como:** a mensagem é um template determinístico: resumo, tabela de linhas com problema e o que corrigir.
- **Aceite:** carregar o mesmo arquivo duas vezes não duplica; falha no meio não deixa carga parcial; `docker compose up` sobe tudo.

### Fase 4 · Mapeamento assistido e lançamento v1.0

- **Fazer:** quando falta coluna, sugerir de-para. Primeiro por apelidos e similaridade; só depois pelo LLM.
- **Como:** enviar ao modelo apenas cabeçalhos e tipos inferidos, nunca valores; resposta em JSON Schema; aprovação grava o apelido no contrato.
- **Aceite:** funciona com `LLM_MODE=off`; um teste prova que nenhum valor de célula entra no prompt.

### Fase 5 · v1.1 Cartório

- **Fazer:** somas e contagens por período e grupo a cada lote; `fechar`; alerta quando um período fechado mudar.
- **Aceite:** reenvio com venda antiga alterada gera alerta com período, grupo, antes e depois; período aberto não alerta.

### Fase 6 · v1.2 Conciliação

- **Fazer:** `comparar` dois lotes, ou um lote contra o total informado pelo remetente, com relatório em cascata.
- **Como:** agregar por chave e classificar em ordem fixa: saiu, entrou, duplicidade, valor alterado, fora da janela. Identidade: `total_B - total_A = entrou - saiu + variações`.
- **Aceite:** resíduo exatamente zero em testes com centavos; sobra aparece como "não explicado", nunca é escondida. Contra um total informado sem detalhe, mostra apenas a diferença e hipóteses marcadas como tal.

### Fase 7 · v1.3 Chaves

- **Fazer:** fila de revisão de possíveis duplicados.
- **Como:** (1) CNPJ completo idêntico une sozinho; (2) mesma raiz de 8 posições agrupa matriz e filiais, **sem fundir**; (3) nome normalizado (sem acento, LTDA, ME, EPP, S/A) e município geram sugestão. Splink só se o volume justificar.
- **Aceite:** precisão medida em conjunto sintético rotulado; desfazer uma decisão restaura o estado anterior.

### Fase 8 · v1.4 Cortina

- **Fazer:** servidor MCP com `listar_datasets`, `perfil` e `agregar`.
- **Como:** o agente não escreve SQL; métricas e dimensões vêm de uma lista permitida; grupos com menos de 10 registros são suprimidos; usuário somente leitura; limite de consultas; log.
- **Aceite:** bateria de ataques (injeção em filtros, dimensão de alta cardinalidade, pedidos repetidos para isolar um indivíduo) sem linha bruta na saída. Documente que agregados não garantem anonimato.

## 8. Testes e definição de pronto

- Unitários nas regras; integração por cenário com gabarito; propriedades na conciliação; segurança na leitura e no MCP.
- Uma fase só termina com testes verdes, saída real mostrada, README da funcionalidade e commit.
- Antes de publicar: peça ao Claude Code uma revisão contra a SPEC em sessão nova.

## 10. Riscos e plano B

| Risco | Sinal | Plano B |
|---|---|---|
| Escopo inchar | v1.0 passa de 2 semanas | Cortar a página web; lançar só CLI |
| Virar "mais um validador" | README fala de tecnologia | Abrir com a devolutiva ao remetente e o alerta de mês alterado |
| Modelo local fraco no de-para | Sugestões erradas | Ficar só com apelidos e similaridade |
| Splink 5 complexo | Mais de 2 dias configurando | Manter regras determinísticas e fila |

## 11. Aperfeiçoamentos e dicas

- **Depois da v1.4:** pasta monitorada; aviso por e-mail como rascunho; conector PostgreSQL como origem; exportar contrato em ODCS; GitHub Action que valida amostras.
- **Antes de publicar no PyPI**, confira se o nome `portaria` está livre.
