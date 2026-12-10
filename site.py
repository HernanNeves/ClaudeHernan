#!/usr/bin/env python3
"""Gera o site estático (pasta docs/) com as licitações do radar, para o GitHub Pages."""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import shutil
import sqlite3
from pathlib import Path

import md_html
import radar
import plano_previo

BASE = Path(__file__).resolve().parent
DOCS = BASE / "docs"


def e(v) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def moeda(v) -> str:
    if v in (None, ""):
        return "não informado"
    return "R$ " + f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def data(s) -> str:
    if not s:
        return "não informada"
    try:
        return dt.datetime.fromisoformat(str(s)[:19]).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return str(s)


def link_pncp(cid: str) -> str:
    m = re.match(r"^(\d{14})-\d+-(\d+)/(\d{4})$", cid or "")
    if not m:
        return "https://pncp.gov.br/app/editais"
    return f"https://pncp.gov.br/app/editais/{m.group(1)}/{m.group(3)}/{int(m.group(2))}"


def limpar_objeto(txt: str) -> str:
    """Tira prefixos de plataforma como "[LICITANET] - " do começo do objeto."""
    return re.sub(r"^(\s*\[[^\]]{2,30}\]\s*-?\s*)+", "", txt or "").strip()


def main() -> None:
    con = sqlite3.connect(BASE / "radar.db")
    con.row_factory = sqlite3.Row
    hoje = dt.date.today().isoformat()
    abertas = con.execute(
        "SELECT * FROM contratacoes WHERE origem IN ('aberta','recente') "
        "AND (encerramento IS NULL OR encerramento >= ?) ORDER BY encerramento", (hoje,)).fetchall()
    n_hist = con.execute("SELECT COUNT(*) FROM contratacoes").fetchone()[0]
    n_res = con.execute("SELECT COUNT(DISTINCT id) FROM resultados").fetchone()[0]
    previstas = []
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='previstas'").fetchone():
        inicio_mes = dt.date.today().replace(day=1).isoformat()
        grupos: dict = {}
        for p in con.execute(
                "SELECT p.*, o.esfera FROM previstas p LEFT JOIN orgaos o ON o.cnpj = p.cnpj "
                "WHERE p.data_desejada IS NULL OR p.data_desejada >= ?", (inicio_mes,)):
            desc = radar.consertar_texto(p["descricao"])
            unidade = radar.consertar_texto(p["unidade"])
            if not radar.prevista_relevante(desc, p["esfera"], unidade):
                continue
            chave = (p["cnpj"], p["ano"], radar.normalizar(desc)[:160], (p["data_desejada"] or "")[:7])
            g = grupos.setdefault(chave, {"orgao": radar.consertar_texto(p["orgao"]), "municipio": p["municipio"],
                                          "uf": p["uf"], "ano": p["ano"], "descricao": desc, "categoria": p["categoria"],
                                          "unidade": unidade.split(" · ")[0], "valor": 0.0, "data": p["data_desejada"],
                                          "itens": 0})
            g["valor"] += p["valor_total"] or 0
            g["itens"] += 1
        previstas = sorted(grupos.values(), key=lambda x: (x["data"] or "9999", -x["valor"]))[:80]
    con.close()

    ctx_dir = DOCS / "contextos"
    if ctx_dir.exists():
        shutil.rmtree(ctx_dir)
    ctx_dir.mkdir(parents=True)
    lista = []
    for r in abertas:
        cid = r["id"]
        nome = re.sub(r"[^\w]", "_", cid)
        pasta = BASE / "relatorios" / "editais" / nome
        contexto, plano = None, None
        if (pasta / "contexto.json").exists():
            contexto = json.loads((pasta / "contexto.json").read_text(encoding="utf-8"))
            shutil.copy(pasta / "contexto.json", ctx_dir / f"{nome}.json")
        if (pasta / "plano_para_ganhar.md").exists():
            plano = re.sub(r"^<!--.*?-->\s*", "", (pasta / "plano_para_ganhar.md").read_text(encoding="utf-8"))
        trechos = None
        if (pasta / "edital_trechos.json").exists():
            trechos = json.loads((pasta / "edital_trechos.json").read_text(encoding="utf-8"))
        previa = plano is None
        if previa:
            plano = plano_previo.montar(dict(r), contexto, edital=trechos)
        link = r["link"] if "link" in r.keys() else None
        lista.append({
            "id": cid, "slug": nome, "orgao": r["orgao"], "municipio": r["municipio"], "uf": r["uf"],
            "modalidade": r["modalidade"], "objeto": limpar_objeto(r["objeto"]),
            "valor_estimado": r["valor_estimado"], "encerramento": r["encerramento"],
            "abertura": r["abertura"] if "abertura" in r.keys() else None,
            "pncp": link_pncp(cid), "sistema": link if link and str(link).startswith("https://") else None,
            "contexto": f"contextos/{nome}.json" if contexto else None,
            "itens": (contexto or {}).get("itens", []),
            "orgao_hist": (contexto or {}).get("historico_do_orgao"),
            "semelhantes": (contexto or {}).get("historico_de_orgaos_semelhantes"),
            "plano": md_html.secoes(plano) if plano else None, "plano_previo": previa,
            "arquivos": [{"titulo": d.get("arquivo") or d.get("titulo"), "url": d["url"]}
                         for d in (trechos or {}).get("documentos", []) if str(d.get("url") or "").startswith("https://")][:6],
        })

    agora = dt.datetime.utcnow() - dt.timedelta(hours=4)  # horário de Manaus
    DOCS.mkdir(exist_ok=True)
    (DOCS / ".nojekyll").write_text("")
    # Links absolutos: a mesma página abre em / e em /licitacoes (com ou sem barra no fim).
    secoes = [{"nome": n, "url": f"/{p}/"} for n, p in (("Prospecção", "prospeccao"), ("Preventivas", "preventivas"),
                                                       ("Relatório", "relatorio"), ("Configurar", "configurar"))
              if (DOCS / p / "index.html").exists()]
    dados = {"atualizado": agora.strftime("%d/%m/%Y às %H:%M"), "base_historico": n_hist,
             "base_resultados": n_res, "secoes": secoes, "licitacoes": lista,
             "previstas": previstas}
    (DOCS / "dados.json").write_text(json.dumps(dados, ensure_ascii=False, default=str), encoding="utf-8")
    modelo = (BASE / "site_modelo.html").read_text(encoding="utf-8")
    embutido = json.dumps(dados, ensure_ascii=False, default=str).replace("<", "\\u003c")
    (DOCS / "index.html").write_text(modelo.replace("/*__DADOS__*/null", embutido), encoding="utf-8")
    print(f"Site gerado em {DOCS} com {len(lista)} oportunidades.")


if __name__ == "__main__":
    main()
