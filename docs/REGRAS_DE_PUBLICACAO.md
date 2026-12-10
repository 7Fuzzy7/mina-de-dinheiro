# Regras de publicação e de avaliação de Actors

Proposta para aprovação do dono da conta. Enquanto não for aprovada, cada publicação depende de aprovação individual.

## 1. Quando um Actor pode ser publicado sem nova aprovação

Todas as condições abaixo, sem exceção:

1. **Portão de qualidade aprovado:** `python factory/quality_gate.py actors/<nome>` termina em PUBLICÁVEL (fonte oficial ou aberta, sem login, sem burlar bloqueios, sem dados pessoais, termos da fonte permitem automação, sem conflito de interesse, evidência de demanda, README completo, margem ≥ 50%, sem segredos, testes passando).
2. **Teste real:** pelo menos 3 execuções na Apify com entradas diferentes, todas com sucesso, e o resultado conferido por amostragem.
3. **Custo:** execução típica abaixo de US$ 0,01 de custo de plataforma e nenhum uso de proxy residencial sem aprovação.
4. **Limite do plano:** o consumo projetado do mês continua dentro dos créditos gratuitos da conta.
5. **Não redundante:** não repete um Actor nosso e acrescenta algo concreto aos 3 concorrentes mais usados do nicho (cobertura, preço, formato, confiabilidade).
6. **Texto honesto:** README sem promessas de resultado, sem avaliações ou números inventados, identificando a fonte dos dados.

Qualquer item fora disso (proxy residencial, API paga, fonte com termos ambíguos, dado pessoal, preço acima de US$ 0,01 por resultado) volta para aprovação do dono da conta.

## 2. Avaliação de cada Actor publicado (dias 7, 15, 30 e 60)

| Sintoma medido | Diagnóstico provável | Ação |
| --- | --- | --- |
| Poucas visualizações da página | Baixa visibilidade | Reescrever título, descrição e categorias; post único em comunidade permitida |
| Visualizações sem execuções | Posicionamento ou preço | Ajustar proposta de valor e exemplos; revisar preço contra concorrentes |
| Execuções gratuitas sem retorno | Qualidade ou falha técnica | Ler logs e erros; corrigir; melhorar saída |
| Taxa de falha > 5% | Falha técnica | Corrigir antes de qualquer divulgação |
| Concorrente domina com nota alta | Concorrência | Diferenciar ou descontinuar |
| Nada se move após correções em 30 dias | Falta de demanda | Descontinuar e registrar o aprendizado |

Um Actor fraco não encerra a operação: a decisão é por produto, registrada no Histórico de decisões.

## 3. Metas (condicionadas à demanda e à qualidade)

7 dias: 1 Actor · 15 dias: 3 · 30 dias: 10 · 60 dias: 20 · 90 dias: 30. Nenhuma publicação só para bater meta.
