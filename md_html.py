"""Conversor pequeno de Markdown para HTML seguro (sem dependências).

Cobre o que os planos usam: títulos, listas, tabelas, citações, negrito, itálico, código e
links https. Todo texto é escapado antes, então nada do Markdown vira HTML ativo.
O resultado é dividido por seção (##) para o site mostrar cada uma recolhível.
"""
from __future__ import annotations

import html
import re


def _inline(t: str) -> str:
    t = html.escape(t, quote=True)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", t)
    t = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<em>\1</em>", t)
    t = re.sub(r"\[([^\]]+)\]\((https://[^)\s]+)\)", r'<a href="\2" target="_blank" rel="noopener">\1</a>', t)
    return t


def _bloco(linhas: list[str]) -> str:
    out, i = [], 0
    while i < len(linhas):
        ln = linhas[i]
        s = ln.strip()
        if not s:
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", s)
        if m:
            n = min(len(m.group(1)) + 1, 6)
            out.append(f"<h{n}>{_inline(m.group(2))}</h{n}>")
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(linhas) and re.match(r"^\|?\s*:?-{2,}", linhas[i + 1].strip()):
            cab = [c.strip() for c in s.strip("|").split("|")]
            i += 2
            corpo = []
            while i < len(linhas) and linhas[i].strip().startswith("|"):
                corpo.append([c.strip() for c in linhas[i].strip().strip("|").split("|")])
                i += 1
            th = "".join(f"<th>{_inline(c)}</th>" for c in cab)
            trs = "".join("<tr>" + "".join(f'<td data-l="{html.escape(cab[k] if k < len(cab) else "")}">{_inline(c)}</td>'
                                           for k, c in enumerate(r)) + "</tr>" for r in corpo)
            out.append(f'<div class="scroll"><table class="stack"><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>')
            continue
        if s.startswith(">"):
            q = []
            while i < len(linhas) and linhas[i].strip().startswith(">"):
                q.append(linhas[i].strip()[1:].strip())
                i += 1
            out.append("<blockquote>" + "<br>".join(_inline(x) for x in q if x) + "</blockquote>")
            continue
        if re.match(r"^([-*+]|\d+[.)])\s+", s):
            ordenada = bool(re.match(r"^\d+[.)]", s))
            itens = []
            while i < len(linhas) and re.match(r"^\s*([-*+]|\d+[.)])\s+", linhas[i]):
                itens.append(re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", linhas[i]))
                i += 1
            tag = "ol" if ordenada else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{_inline(x)}</li>" for x in itens) + f"</{tag}>")
            continue
        if re.match(r"^(-{3,}|\*{3,})$", s):
            out.append("<hr>")
            i += 1
            continue
        par = []
        while i < len(linhas) and linhas[i].strip() and not re.match(r"^(#{1,6}\s|\||>|[-*+]\s|\d+[.)]\s)", linhas[i].strip()):
            par.append(linhas[i].strip())
            i += 1
        out.append("<p>" + " ".join(_inline(x) for x in par) + "</p>")
    return "\n".join(out)


def secoes(md: str) -> dict:
    """Divide o plano em introdução + seções (por título ##)."""
    md = re.sub(r"<!--.*?-->", "", md or "", flags=re.S)
    linhas = md.splitlines()
    intro, atual, lista = [], None, []
    for ln in linhas:
        m = re.match(r"^##\s+(.*)", ln.strip())
        if m:
            atual = {"titulo": re.sub(r"^\d+[.)]\s*", "", m.group(1)).strip(), "linhas": []}
            lista.append(atual)
        elif atual is None:
            if not re.match(r"^#\s", ln.strip()):
                intro.append(ln)
        else:
            atual["linhas"].append(ln)
    return {"intro": _bloco(intro),
            "secoes": [{"titulo": _inline(s["titulo"]), "html": _bloco(s["linhas"])} for s in lista]}
