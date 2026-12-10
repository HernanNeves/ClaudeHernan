# Módulos de clientes e campo da PCM

Ficam separados do radar de licitações (raiz do repositório) para as duas partes evoluírem sem conflito.

## prospeccao/ — clientes a partir do CNES

- `cnes.py` baixa do FTP do DATASUS os equipamentos (`EQAM{AAMM}.dbc`) e o cadastro nacional (`BASE_DE_DADOS_CNES_{AAAAMM}.ZIP`, ~750 MB), e gera:
  - `prospeccao/dados/clientes.json`: estabelecimentos do AM com equipamentos que a PCM atende, priorizados;
  - `docs/clientes/`: página pública no site (filtros, telefone, e-mail, botão "Gerar abordagem").
- A priorização fica em `config_prospeccao.json` (pesos por equipamento, bônus por equipamento parado, bônus por segmento).
- Roda sozinho todo dia 20 pelo workflow **Clientes do CNES (mensal)**. Para rodar já: Actions → Clientes do CNES → Run workflow.
- Local: `pip install pyreaddbc dbfread` e `python modulos/prospeccao/cnes.py`. O container do Claude não acessa gov.br; o GitHub Actions acessa o FTP. A API apidadosabertos.saude.gov.br recusa conexões de fora do Brasil.

## docs/app/ — app "PCM: clientes e campo"

Página do próprio site (sem conta nem assinatura de nada). Funciona no celular e no computador:

- **Prospecção:** a lista do CNES (`docs/clientes/clientes.json`), abordagem de WhatsApp, e-mail e roteiro de ligação montados por modelos de texto, e a situação de cada prospect.
- **Preventivas:** cadastro de equipamentos dos clientes, vencimentos e lembrete pronto no WhatsApp (wa.me). Aceita colar planilha e baixa CSV.
- **Relatório técnico:** ditado (reconhecimento de voz do navegador; funciona no Chrome) + fotos → ordem de serviço organizada → PDF gerado no aparelho, com campo de atesto do fiscal.
- **Dados:** ficam no navegador de cada aparelho (localStorage), nunca no repositório público. Em Configurar há "Baixar cópia" e "Restaurar cópia" para backup e para passar de um aparelho a outro.
- **IA opcional:** em Configurar, uma chave da API do Claude deixa as abordagens personalizadas e faz a OS ler as fotos. Sem chave, tudo funciona por modelos.
