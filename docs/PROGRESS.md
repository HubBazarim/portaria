# Progresso

| Fase | Entrega | Situação |
|---|---|---|
| 0 | Fundação, amostras e gabarito | pronta |
| 1 | Leitura segura e regras BR | pronta |
| 2 | Contrato, validação e quarentena | pronta |
| 3 | Carga, devolutiva e web | |
| 4 | De-para assistido, v1.0 | |
| 5 | v1.1 Cartório | |
| 6 | v1.2 Conciliação | |
| 7 | v1.3 Chaves | |
| 8 | v1.4 Cortina | |

## Só você pode fazer
- [ ] Fase 0: descrever 2 planilhas reais que já viu (só a estrutura) e conversar com alguém do comercial.
- [ ] Fase 2: conferir 10 linhas de quarentena à mão.
- [ ] Fase 4: revisar o README e gravar o vídeo de 60 a 90 segundos.
- [ ] Publicar no GitHub (nada foi enviado).

## Registro
### Fase 0
`python -m pytest -q` → 7 passed. `python -m portaria.amostras samples` gera sempre os mesmos bytes.

### Fase 1
`python -m pytest -q -n auto` → 88 passed. Os três CNPJs da SPEC passam e trocar qualquer dígito verificador invalida.

### Fase 2
`python -m pytest -q -n auto` → 122 passed. Nos 4 arquivos de amostra, erros e avisos encontrados são exatamente
os do gabarito (nenhum a mais, nenhum a menos). `portaria check samples/erros_de_linha.csv -c vendas` →
802 recebidas = 774 aceitas + 28 em quarentena, saída 1.
