# Módulos de clientes e campo da PCM

Ficam separados do radar de licitações (raiz do repositório) para as duas partes evoluírem sem conflito.

## prospeccao/ — clientes a partir do CNES

- `cnes.py` baixa do FTP do DATASUS os equipamentos (`EQAM{AAMM}.dbc`) e o cadastro nacional (`BASE_DE_DADOS_CNES_{AAAAMM}.ZIP`, ~750 MB), e gera:
  - `prospeccao/dados/clientes.json`: estabelecimentos do AM com equipamentos que a PCM atende, priorizados;
  - `docs/clientes/`: página pública no site (filtros, telefone, e-mail, botão "Gerar abordagem").
- A priorização fica em `config_prospeccao.json` (pesos por equipamento, bônus por equipamento parado, bônus por segmento).
- Roda sozinho todo dia 20 pelo workflow **Clientes do CNES (mensal)**. Para rodar já: Actions → Clientes do CNES → Run workflow.
- Local: `pip install pyreaddbc dbfread` e `python modulos/prospeccao/cnes.py`. O container do Claude não acessa gov.br; o GitHub Actions acessa o FTP. A API apidadosabertos.saude.gov.br recusa conexões de fora do Brasil.

## app/ — app "PCM: clientes e campo" (Claude)

`app/index.html` é a fonte do app publicado em https://claude.ai/artifact/1jwuZbWwCU9x5nERW4LP7o:

- **Prospecção:** a lista do CNES (arquivo `clientes.json` do app), abordagem de WhatsApp, e-mail e roteiro de ligação escrita pela IA, e a situação de cada prospect.
- **Preventivas:** cadastro de equipamentos dos clientes, vencimentos e lembrete pronto no WhatsApp (wa.me). Aceita colar planilha e baixa CSV.
- **Relatório técnico:** ditado + fotos → ordem de serviço montada pela IA → PDF com campo de atesto do fiscal.

Os dados dos clientes ficam guardados no app (só editores convidados veem), nunca neste repositório, que é público.
Depois de cada coleta mensal, o `clientes.json` do app precisa ser publicado de novo (peça ao Claude no projeto).
