"""Lê o texto dos PDFs do edital (sem IA) e separa os trechos que mais pesam na decisão.

Usa a biblioteca pypdf (grátis). PDFs escaneados, sem camada de texto, ficam marcados
como "sem texto" para leitura manual.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

# tema: (título, padrões procurados no texto sem acento e em minúsculas)
TEMAS: dict[str, tuple[str, list[str]]] = {
    "sessao": ("Sessão e plataforma", [r"sessao publica", r"abertura da sessao", r"data da sessao",
                                       r"comprasnet|compras\.gov|licitanet|bll compras|portal de compras|bnc|bbmnet|licitacoes-e"]),
    "modo_disputa": ("Modo de disputa", [r"modo de disputa", r"aberto e fechado", r"modo aberto"]),
    "prazo_atendimento": ("Prazo de atendimento", [r"prazo (maximo )?(de|para) (o )?atendimento",
                                                   r"em ate \d+ ?(\([a-z ]+\) )?horas", r"tempo de (resposta|atendimento)",
                                                   r"horas (uteis|corridas)? ?(apos|a partir|contad)"]),
    "visita": ("Visita técnica", [r"visita tecnica", r"vistoria"]),
    "atestado": ("Atestados de capacidade técnica", [r"atestados? de capacidade tecnica", r"capacidade tecnico[- ]operacional",
                                                     r"capacidade tecnico[- ]profissional"]),
    "conselho": ("Registro em conselho e responsável técnico", [r"\bcrea\b", r"\bcft\b", r"\bcrt\b", r"conselho regional",
                                                                r"responsavel tecnico"]),
    "pecas": ("Peças", [r"pecas? (de reposicao|e acessorios|novas|originais)", r"fornecimento de pecas",
                        r"(tabela|desconto).{0,60}pecas", r"pecas.{0,60}(tabela|desconto|inclus|limite)"]),
    "deslocamento": ("Deslocamento e despesas", [r"deslocamento", r"passage(m|ns)", r"diarias", r"hospedagem"]),
    "pagamento": ("Pagamento", [r"prazo (para|de) (o )?pagamento", r"pagamento sera (efetuado|realizado|feito)"]),
    "multa": ("Multas", [r"multa (moratoria|compensatoria|de \d)", r"\d+[,.]?\d* ?% .{0,40}por dia"]),
    "garantia": ("Garantias", [r"garantia (contratual|de execucao|da proposta|de proposta)"]),
    "financeiro": ("Qualificação econômico-financeira", [r"indices? de liquidez", r"liquidez (geral|corrente)",
                                                          r"patrimonio liquido minimo", r"capital (social )?minimo",
                                                          r"balanco patrimonial"]),
    "me_epp": ("ME/EPP", [r"exclusiv\w* (para|a|as) (me|microempresas)", r"cota reservada", r"tratamento (diferenciado|favorecido)"]),
    "vigencia": ("Vigência e reajuste", [r"vigencia (do contrato|contratual|sera)", r"prazo de vigencia", r"reajuste", r"repactuacao"]),
    "relatorio": ("Relatórios e ordem de serviço", [r"relatorio tecnico", r"ordem de servico", r"laudo tecnico"]),
}
MAX_POR_TEMA = 3


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "")
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def paginas_do_pdf(caminho: Path) -> list[str]:
    try:
        from pypdf import PdfReader
    except ImportError:
        return []
    try:
        leitor = PdfReader(str(caminho))
        return [(p.extract_text() or "") for p in leitor.pages]
    except Exception:
        return []


def _frases(texto: str) -> list[str]:
    texto = re.sub(r"[ \t]+", " ", texto)
    texto = re.sub(r"-\n(?=[a-zà-ú])", "", texto)          # palavra quebrada no fim da linha
    texto = re.sub(r"(?<![.;:])\n(?=[a-zà-ú0-9(])", " ", texto)  # linha continua a frase
    partes = re.split(r"(?<=[.;:])\s+(?=[A-ZÀ-Ú0-9])|\n+", texto)
    return [p.strip() for p in partes if len(p.strip()) > 25]


def _ordem(nome: str) -> int:
    n = _norm(nome)
    for i, chave in enumerate(("termo de referencia", "edital", "projeto basico", "minuta", "anexo")):
        if chave in n:
            return i
    return 9


def ler(arquivos: list[Path]) -> dict:
    """Extrai trechos por tema dos PDFs. Retorna {'arquivos': [...], 'temas': {tema: [...]}}."""
    resumo, temas = [], {k: [] for k in TEMAS}
    vistos = set()
    for arq in sorted(arquivos, key=lambda a: (_ordem(a.name), a.name)):
        paginas = paginas_do_pdf(arq)
        com_texto = sum(1 for p in paginas if len(p.strip()) > 100)
        resumo.append({"arquivo": arq.name, "paginas": len(paginas), "paginas_com_texto": com_texto})
        for n_pag, texto in enumerate(paginas, 1):
            for frase in _frases(texto):
                letras = [c for c in frase if c.isalpha()]
                if len(frase) < 25 or not letras or sum(c.islower() for c in letras) / len(letras) < 0.5:
                    continue  # títulos e cabeçalhos
                fn = _norm(frase)
                for tema, (_, padroes) in TEMAS.items():
                    if len(temas[tema]) >= MAX_POR_TEMA:
                        continue
                    if any(re.search(p, fn) for p in padroes):
                        chave = (tema, fn[:120])
                        if chave in vistos:
                            continue
                        vistos.add(chave)
                        trecho = frase if len(frase) <= 420 else frase[:417].rsplit(" ", 1)[0] + "..."
                        temas[tema].append({"texto": trecho, "arquivo": arq.name, "pagina": n_pag})
    return {"arquivos": resumo, "temas": {k: v for k, v in temas.items() if v},
            "titulos": {k: v[0] for k, v in TEMAS.items()}}
