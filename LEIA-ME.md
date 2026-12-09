# Radar de licitações da PCM (MVP)

O radar faz três coisas:

1. **`buscar`**: todo dia, consulta o PNCP (Portal Nacional de Contratações Públicas) e lista as licitações e dispensas abertas no Amazonas sobre manutenção de equipamentos médico-hospitalares. Avisa no Telegram, se você configurar.
2. **`historico`**: monta uma base local com as compras parecidas feitas por órgãos da Região Norte (vencedores, preços homologados e descontos). Rode uma vez e depois de tempos em tempos.
3. **`analisar`**: gera o **plano para ganhar uma licitação específica**. O agente lê o edital e os anexos em PDF, o histórico de contratos do próprio órgão e o histórico de órgãos semelhantes, e entrega:
   - veredito (participar ou não);
   - calendário com as datas-limite;
   - checklist de habilitação do edital;
   - riscos e textos prontos de esclarecimento ou impugnação;
   - faixa de lance baseada no histórico;
   - concorrentes prováveis;
   - roteiro para o dia da sessão.

## Instalação (uma vez)

1. Instale o Python 3.10 ou mais novo: https://www.python.org/downloads/. No Windows, marque "Add Python to PATH".
2. Abra o terminal nesta pasta e instale a biblioteca do Claude:
   ```
   pip install anthropic
   ```
3. Configure o acesso à API do Claude, que é paga por uso e separada da assinatura do claude.ai.
   - O jeito mais simples é instalar a CLI `ant` e rodar `ant auth login`. Isso abre o navegador para entrar com uma conta do Claude Console, sem precisar de chave.
   - A alternativa é criar uma chave em https://console.anthropic.com e definir a variável de ambiente `ANTHROPIC_API_KEY`.
   - Se o Claude Code avisar que o `/login` dele está expirando, rode `/login` antes. Senão, ele pode passar a usar essa conta do Console.
   - **Custo:** cada plano custa por volta de R$ 2 a R$ 10 em API, dependendo do tamanho do edital.
4. Abra o `config.json` e preencha os dados da empresa em `"empresa"` (porte, certidões, atestados). Quanto mais dados reais, melhor o plano.

## Uso

```
python radar.py buscar                 # lista as oportunidades (gera relatorios/AAAA-MM-DD_radar.md)
python radar.py buscar --analisar 2    # e já gera o plano das 2 melhores novas
python radar.py historico --meses 24   # base de órgãos semelhantes (demora: a API limita o ritmo)
python radar.py analisar "04312401000108-1-000123/2026"   # plano de uma licitação
python radar.py analisar "CODIGO" --sem-ia                # sem API: monta a pasta para anexar no claude.ai
```

O código PNCP aparece no relatório do radar e na página do edital em pncp.gov.br.

O plano fica em `relatorios/editais/<codigo>/plano_para_ganhar.md`, junto com os PDFs do edital e o arquivo `contexto.json`, que tem o histórico usado.

## Rodar de graça na web (GitHub Actions + GitHub Pages)

Nessa versão, o computador não precisa ficar ligado:
- O GitHub roda o radar todo dia às 7h (horário de Manaus).
- O próprio GitHub guarda o histórico no repositório, manda o alerta no Telegram e publica a lista de licitações num site.
- O plano de cada licitação sai pela página do Claude, usando a sua assinatura e sem custo de API.

1. **Repositório.** Crie um repositório no GitHub com estes arquivos, incluindo a pasta `.github/workflows`. O Claude pode criar e enviar tudo por você depois que a conta estiver conectada.
2. **Telegram (opcional).** Em Settings → Secrets and variables → Actions, crie os segredos `TELEGRAM_TOKEN` e `TELEGRAM_CHAT_ID`. Nunca coloque o token no `config.json`.
3. **Site.**
   - Em Settings → Pages, escolha "Deploy from a branch", branch `main`, pasta `/docs`.
   - O GitHub Pages só é grátis em repositório **público**. Todos os dados de licitação já são públicos, mas não coloque informação sensível no `config.json`.
   - Se preferir manter o repositório privado, use só os alertas do Telegram e o relatório em `relatorios/` dentro do GitHub.
4. **Primeira execução.**
   - Em Actions, rode "Montar histórico" uma vez. Ela demora horas, porque a API limita o ritmo das chamadas.
   - Depois rode "Radar diário" para testar. Daí em diante, ele roda sozinho.
5. **Uso diário.**
   - No site, cada licitação tem três botões: "Abrir edital no PNCP" (para baixar os PDFs), "Baixar histórico (contexto.json)" e "Gerar plano no Claude".
   - Na página do Claude, anexe os PDFs e o `contexto.json`.

**Limites gratuitos (dezembro de 2026):**
- Repositório público: minutos do Actions ilimitados.
- Repositório privado: 2.000 minutos por mês, e o radar diário usa cerca de 5 a 15 por dia.
- O GitHub desliga agendamentos de repositórios sem atividade por 60 dias. Os commits diários do radar contam como atividade.

## Rodar sozinho todo dia (no próprio computador)

- **Windows:** abra o Agendador de Tarefas, crie uma tarefa diária às 7h e configure assim:
  - Programa: `python`
  - Argumentos: `radar.py buscar --analisar 2`
  - Iniciar em: esta pasta
- **Mac/Linux:** rode `crontab -e` e adicione a linha `0 7 * * * cd /caminho/pcm-radar && python3 radar.py buscar --analisar 2`.

## Aviso no Telegram (opcional)

1. No Telegram, fale com o @BotFather, crie um bot e copie o token.
2. Mande qualquer mensagem para o seu bot e abra `https://api.telegram.org/bot<TOKEN>/getUpdates` para descobrir o `chat_id`.
3. Preencha `"telegram"` no `config.json`.

## Limites conhecidos do MVP

- **Fontes:** só o PNCP. Editais que a prefeitura publicou apenas no diário oficial ou em plataformas privadas (BLL, Licitanet etc.) e não enviou ao PNCP não aparecem. Por lei, deveriam estar no PNCP, mas alguns municípios atrasam.
- **Busca por palavra-chave:** a API do PNCP ignora esse filtro sem avisar, então o radar baixa tudo do Amazonas e filtra localmente. A primeira busca é lenta, porque o programa espera alguns segundos entre as chamadas para não ser bloqueado.
- **Filtro do nicho:** as palavras ficam em `config.json`, em `"filtro"`. Ajuste se aparecer coisa demais ou de menos.
- **Formatos:** o plano usa os PDFs do edital. Arquivos em Word ou outros formatos são listados para leitura manual.
- **Revisão:** o plano é um rascunho de consultoria. O dono revisa e confirma tudo no edital antes de enviar qualquer documento.
