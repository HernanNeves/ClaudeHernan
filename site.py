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

BASE = Path(__file__).resolve().parent
DOCS = BASE / "docs"
PAGINA_PLANO = "https://claude.ai/artifact/YVWfyTmZzuHaM6MpFZSydM"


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


def main() -> None:
    con = sqlite3.connect(BASE / "radar.db")
    con.row_factory = sqlite3.Row
    hoje = dt.date.today().isoformat()
    abertas = con.execute(
        "SELECT * FROM contratacoes WHERE origem IN ('aberta','recente') "
        "AND (encerramento IS NULL OR encerramento >= ?) ORDER BY encerramento", (hoje,)).fetchall()
    n_hist = con.execute("SELECT COUNT(*) FROM contratacoes").fetchone()[0]
    n_res = con.execute("SELECT COUNT(DISTINCT id) FROM resultados").fetchone()[0]
    con.close()

    ctx_dir = DOCS / "contextos"
    if ctx_dir.exists():
        shutil.rmtree(ctx_dir)
    ctx_dir.mkdir(parents=True)
    cards = []
    for r in abertas:
        cid = r["id"]
        nome = re.sub(r"[^\w]", "_", cid)
        origem_ctx = BASE / "relatorios" / "editais" / nome / "contexto.json"
        ctx_link = ""
        if origem_ctx.exists():
            json.loads(origem_ctx.read_text(encoding="utf-8"))  # garante JSON válido
            shutil.copy(origem_ctx, ctx_dir / f"{nome}.json")
            ctx_link = f'<a class="btn" href="contextos/{e(nome)}.json" download>Baixar histórico (contexto.json)</a>'
        cards.append(f"""
<article class="card">
  <p class="meta">{e(r['municipio'])}/{e(r['uf'])} · {e(r['modalidade'])}</p>
  <h2>{e(r['orgao'])}</h2>
  <p>{e(r['objeto'])}</p>
  <dl>
    <div><dt>Valor estimado</dt><dd>{e(moeda(r['valor_estimado']))}</dd></div>
    <div><dt>Propostas até</dt><dd>{e(data(r['encerramento']))}</dd></div>
    <div><dt>Código PNCP</dt><dd><code>{e(cid)}</code></dd></div>
  </dl>
  <div class="acoes">
    <a class="btn main" href="{e(link_pncp(cid))}">Abrir edital no PNCP</a>
    {ctx_link}
    <a class="btn" href="{e(PAGINA_PLANO)}">Gerar plano no Claude</a>
  </div>
</article>""")

    vazio = '<p class="vazio">Nenhuma licitação do nicho com prazo aberto no momento.</p>' if not cards else ""
    agora = dt.datetime.utcnow() - dt.timedelta(hours=4)  # horário de Manaus
    DOCS.mkdir(exist_ok=True)
    (DOCS / ".nojekyll").write_text("")
    ATUAL = ' aria-current="page"'
    secoes = [("Licitações", "./")] + [(nome, f"{pasta}/") for nome, pasta in
              (("Clientes", "clientes"), ("Preventivas", "preventivas")) if (DOCS / pasta / "index.html").exists()]
    nav = "" if len(secoes) == 1 else '<nav aria-label="Seções">' + "".join(
        f'<a href="{e(url)}"{ATUAL if i == 0 else ""}>{e(nome)}</a>' for i, (nome, url) in enumerate(secoes)) + "</nav>"
    (DOCS / "index.html").write_text(f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Radar de licitações</title>
<style>
:root{{color-scheme:light dark;--bg:light-dark(#fff,#07130d);--ink:light-dark(#0b0b10,#e9f5ee);--mute:light-dark(#5b5f66,#9db3a7);--line:light-dark(#e3e6e4,#1f3a2c);--green:#00a862}}
*{{box-sizing:border-box;min-width:0}}body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,sans-serif}}
header{{background:var(--green);color:#04150c;padding:32px max(5vw,16px)}}h1{{margin:0;font-size:clamp(30px,5vw,44px);line-height:1.05}}
header p{{margin:10px 0 0}}main{{max-width:900px;margin:0 auto;padding:24px max(5vw,16px)}}
.card{{border-bottom:1px solid var(--line);padding:22px 0}}.card h2{{margin:4px 0 8px;font-size:21px;line-height:1.2}}
.meta{{margin:0;color:var(--mute);font-size:14px}}dl{{display:flex;flex-wrap:wrap;gap:8px 28px;margin:12px 0}}dt{{color:var(--mute);font-size:13px}}dd{{margin:0;font-weight:600;white-space:nowrap}}
code{{overflow-wrap:anywhere;font-weight:500}}.acoes{{display:flex;flex-wrap:wrap;gap:10px}}
.btn{{display:inline-flex;align-items:center;min-height:44px;padding:0 16px;border:1px solid var(--ink);border-radius:10px;color:var(--ink);text-decoration:none;font-weight:600}}
.btn.main{{background:var(--ink);color:var(--bg)}}nav{{display:flex;gap:4px;border-bottom:1px solid var(--line);padding:0 max(5vw,16px);overflow-x:auto}}
nav a{{padding:14px 16px;color:var(--mute);text-decoration:none;font-weight:600;border-bottom:3px solid transparent}}nav a[aria-current=page]{{color:var(--ink);border-color:var(--green)}}.vazio,.rodape{{color:var(--mute)}}
</style></head><body>
<header><h1>Radar de licitações</h1>
<p>{len(cards)} oportunidade(s) de manutenção de equipamentos médico-hospitalares com prazo aberto. Atualizado em {agora:%d/%m/%Y às %H:%M} (Manaus).</p></header>
{nav}<main>{vazio}{''.join(cards)}
<p class="rodape">Como gerar o plano: baixe os PDFs do edital no PNCP e o contexto.json, abra "Gerar plano no Claude" e anexe os dois.
Base de histórico: {n_hist} contratações do nicho, {n_res} com vencedores e preços.</p>
</main></body></html>""", encoding="utf-8")
    print(f"Site gerado em {DOCS} com {len(cards)} oportunidades.")


if __name__ == "__main__":
    main()
