#!/usr/bin/env python3
"""
Radar de licitações da PCM Serviços de Manutenção (MVP).

Comandos:
  python radar.py buscar [--analisar N]      busca oportunidades abertas e novas no PNCP
  python radar.py historico [--meses 24]     monta a base de histórico (órgãos semelhantes)
  python radar.py analisar <numeroControlePNCP> [--sem-ia]
                                             gera o plano específico para ganhar UMA licitação

Só usa a biblioteca padrão do Python, exceto o pacote `anthropic` (necessário apenas
para a análise com IA). Com --sem-ia, o comando `analisar` monta o pacote de contexto
(editais + histórico) para você enviar manualmente ao Claude.
"""
from __future__ import annotations

import argparse
import base64
import csv
import datetime as dt
import io
import json
import os
import re
import sqlite3
import statistics
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
PLAYBOOK_PATH = BASE_DIR / "playbook_licitacoes.md"
DB_PATH = BASE_DIR / "radar.db"
REL_DIR = BASE_DIR / "relatorios"

API_CONSULTA = "https://pncp.gov.br/api/consulta/v1"
API_PNCP = "https://pncp.gov.br/api/pncp/v1"

MODALIDADES = {
    1: "Leilão - Eletrônico", 2: "Diálogo Competitivo", 3: "Concurso",
    4: "Concorrência - Eletrônica", 5: "Concorrência - Presencial",
    6: "Pregão - Eletrônico", 7: "Pregão - Presencial", 8: "Dispensa de Licitação",
    9: "Inexigibilidade", 10: "Manifestação de Interesse", 11: "Pré-qualificação",
    12: "Credenciamento", 13: "Leilão - Presencial",
}

# --------------------------------------------------------------------------- config


def carregar_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------- HTTP

_ultimo_request = 0.0


def http_get(url: str, params: dict | None = None, binario: bool = False,
             intervalo: float = 5.0, tentativas: int = 4, timeout: float = 90):
    """GET com limite de ritmo (a API do PNCP bloqueia ~15 chamadas rápidas).

    Retorna dict/list (JSON), bytes (binario=True) ou None quando não há registros (204).
    """
    global _ultimo_request
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    for tentativa in range(tentativas):
        espera = intervalo - (time.time() - _ultimo_request)
        if espera > 0:
            time.sleep(espera)
        _ultimo_request = time.time()
        req = urllib.request.Request(url, headers={
            "Accept": "application/json, */*",
            "User-Agent": "radar-licitacoes/0.1",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status == 204:
                    return None
                dados = resp.read()
                if binario:
                    return dados
                if not dados.strip():
                    return None
                return json.loads(dados.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 204:
                return None
            if e.code == 404:
                return None
            if e.code in (429, 500, 502, 503, 504) and tentativa < tentativas - 1:
                pausa = 60 if e.code == 429 else 15
                print(f"  aviso: HTTP {e.code} em {url[:90]}... aguardando {pausa}s", file=sys.stderr)
                time.sleep(pausa)
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as e:
            if tentativa < tentativas - 1:
                print(f"  aviso: falha de rede ({e}); tentando de novo", file=sys.stderr)
                time.sleep(15)
                continue
            raise
    return None


def paginar(url: str, params: dict, tamanho: int, max_paginas: int = 50):
    """Itera registros de endpoints paginados do PNCP (envelope com 'data')."""
    pagina = 1
    while pagina <= max_paginas:
        resp = http_get(url, {**params, "pagina": pagina, "tamanhoPagina": tamanho})
        if not resp:
            return
        registros = resp.get("data", []) if isinstance(resp, dict) else resp
        for r in registros or []:
            yield r
        restantes = resp.get("paginasRestantes", 0) if isinstance(resp, dict) else 0
        if not registros or not restantes:
            return
        pagina += 1


def paginar_tolerante(url: str, params: dict, tamanho: int, max_paginas: int = 10):
    pagina = 1
    while pagina <= max_paginas:
        resp = http_get(url, {**params, "pagina": pagina, "tamanhoPagina": tamanho}, tentativas=2, timeout=40)
        if not resp:
            return
        registros = resp.get("data", []) if isinstance(resp, dict) else resp
        yield from registros or []
        if not registros or not (resp.get("paginasRestantes", 0) if isinstance(resp, dict) else 0):
            return
        pagina += 1


# --------------------------------------------------------------------------- texto/filtro


def normalizar(txt: str | None) -> str:
    txt = unicodedata.normalize("NFKD", txt or "")
    txt = "".join(c for c in txt if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", txt.lower())


def avaliar_objeto(texto: str, cfg: dict) -> tuple[int, list[str]]:
    """Pontua se o objeto da contratação é do nicho da PCM. Retorna (pontos, motivos)."""
    t = normalizar(texto)
    filtro = cfg["filtro"]
    motivos, pontos = [], 0
    for termo in filtro["excluir"]:
        if normalizar(termo) in t:
            return 0, [f"excluído por '{termo}'"]
    servico = [s for s in filtro["servico"] if normalizar(s) in t]
    if not servico:
        return 0, ["sem serviço de manutenção (provável compra)"]
    equip = [e for e in filtro["equipamentos"] if normalizar(e) in t]
    generico = [e for e in filtro.get("termos_genericos", []) if normalizar(e) in t]
    forte = [f for f in filtro["termos_fortes"] if normalizar(f) in t]
    if forte:
        pontos += 3
        motivos += forte
    if equip:
        pontos += 2 + min(len(equip), 3)
        motivos += equip[:3]
    elif generico:
        pontos += 1
        motivos += generico[:2]
    if pontos:
        motivos = servico[:2] + motivos
    return pontos, motivos


# --------------------------------------------------------------------------- banco local


def abrir_db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS contratacoes (
        id TEXT PRIMARY KEY, cnpj TEXT, ano INTEGER, seq INTEGER, uf TEXT,
        municipio TEXT, orgao TEXT, unidade TEXT, esfera TEXT, modalidade TEXT,
        objeto TEXT, valor_estimado REAL, valor_homologado REAL, situacao TEXT,
        abertura TEXT, encerramento TEXT, publicacao TEXT, link TEXT,
        pontos INTEGER, motivos TEXT, origem TEXT, visto_em TEXT, notificado INTEGER DEFAULT 0,
        bruto TEXT)""")
    con.execute("""CREATE TABLE IF NOT EXISTS resultados (
        id TEXT, numero_item INTEGER, descricao TEXT, quantidade REAL,
        valor_unit_estimado REAL, valor_unit_homologado REAL, valor_total_homologado REAL,
        fornecedor TEXT, ni_fornecedor TEXT, porte TEXT,
        PRIMARY KEY (id, numero_item, ni_fornecedor))""")
    con.execute("""CREATE TABLE IF NOT EXISTS resultados_buscados (id TEXT PRIMARY KEY, em TEXT)""")
    con.execute("""CREATE TABLE IF NOT EXISTS orgaos (
        cnpj TEXT PRIMARY KEY, nome TEXT, uf TEXT, municipio TEXT, esfera TEXT, visto_em TEXT)""")
    con.execute("""CREATE TABLE IF NOT EXISTS previstas (
        cnpj TEXT, ano INTEGER, chave TEXT, orgao TEXT, uf TEXT, municipio TEXT, descricao TEXT,
        categoria TEXT, unidade TEXT, valor_total REAL, data_desejada TEXT, pontos INTEGER,
        visto_em TEXT, PRIMARY KEY (cnpj, ano, chave))""")
    return con


def registrar_orgao(con: sqlite3.Connection, r: dict) -> None:
    """Guarda todo órgão que aparece nas consultas (base para buscar os planos anuais)."""
    org, uni = r.get("orgaoEntidade") or {}, r.get("unidadeOrgao") or {}
    cnpj = g(org, "cnpj")
    if cnpj:
        con.execute("INSERT OR REPLACE INTO orgaos VALUES (?,?,?,?,?,?)",
                    (cnpj, g(org, "razaosocial", "razaoSocial"), g(uni, "ufSigla"), g(uni, "municipioNome"),
                     g(org, "esferaId"), dt.datetime.now().isoformat(timespec="seconds")))


def g(d: dict | None, *chaves, padrao=None):
    """Busca a primeira chave existente (a API varia a grafia de alguns campos)."""
    if not isinstance(d, dict):
        return padrao
    for c in chaves:
        if c in d and d[c] not in (None, ""):
            return d[c]
    return padrao


def registro_para_linha(r: dict, pontos: int, motivos: list[str], origem: str) -> dict:
    org = r.get("orgaoEntidade") or {}
    uni = r.get("unidadeOrgao") or {}
    cnpj = g(org, "cnpj")
    return {
        "id": r.get("numeroControlePNCP"),
        "cnpj": cnpj,
        "ano": r.get("anoCompra"),
        "seq": r.get("sequencialCompra"),
        "uf": g(uni, "ufSigla"),
        "municipio": g(uni, "municipioNome"),
        "orgao": g(org, "razaosocial", "razaoSocial"),
        "unidade": g(uni, "nomeUnidade"),
        "esfera": g(org, "esferaId"),
        "modalidade": r.get("modalidadeNome"),
        "objeto": r.get("objetoCompra"),
        "valor_estimado": r.get("valorTotalEstimado"),
        "valor_homologado": r.get("valorTotalHomologado"),
        "situacao": r.get("situacaoCompraNome"),
        "abertura": r.get("dataAberturaProposta"),
        "encerramento": r.get("dataEncerramentoProposta"),
        "publicacao": r.get("dataPublicacaoPncp"),
        "link": r.get("linkSistemaOrigem"),
        "pontos": pontos,
        "motivos": ", ".join(dict.fromkeys(motivos)),
        "origem": origem,
        "visto_em": dt.datetime.now().isoformat(timespec="seconds"),
        "bruto": json.dumps(r, ensure_ascii=False),
    }


def salvar(con: sqlite3.Connection, linha: dict) -> bool:
    """Insere ou atualiza. Retorna True se a contratação é nova no banco."""
    existe = con.execute("SELECT 1 FROM contratacoes WHERE id=?", (linha["id"],)).fetchone()
    cols = [c for c in linha if c != "visto_em" or not existe]
    if existe and linha.get("origem") not in ("aberta", "recente"):
        cols = [c for c in cols if c != "origem"]  # não tira do radar algo que ainda está aberto
    if existe:
        sets = ", ".join(f"{c}=?" for c in cols if c != "id")
        con.execute(f"UPDATE contratacoes SET {sets} WHERE id=?",
                    [linha[c] for c in cols if c != "id"] + [linha["id"]])
    else:
        con.execute(f"INSERT INTO contratacoes ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    [linha[c] for c in cols])
    return not existe


# --------------------------------------------------------------------------- buscar


def comando_buscar(cfg: dict, analisar_top: int = 0, contexto_novos: bool = False, planos: int = 0) -> list[dict]:
    con = abrir_db()
    hoje = dt.date.today()
    novos: list[dict] = []
    encontrados = 0
    # Reaplica o filtro atual ao que já está no radar (o filtro pode ter sido ajustado).
    for cid, obj in con.execute("SELECT id, objeto FROM contratacoes WHERE origem IN ('aberta','recente')").fetchall():
        if avaliar_objeto(obj or "", cfg)[0] < cfg["filtro"]["pontuacao_minima"]:
            con.execute("DELETE FROM contratacoes WHERE id=?", (cid,))
    con.commit()

    def processar(r: dict, origem: str):
        nonlocal encontrados
        registrar_orgao(con, r)
        if not r.get("numeroControlePNCP"):
            return
        texto = f"{r.get('objetoCompra', '')} {r.get('informacaoComplementar', '')}"
        pontos, motivos = avaliar_objeto(texto, cfg)
        if pontos < cfg["filtro"]["pontuacao_minima"]:
            return
        encontrados += 1
        linha = registro_para_linha(r, pontos, motivos, origem)
        if salvar(con, linha):
            novos.append(linha)

    for uf in cfg["ufs"]:
        # 1) Contratações com recebimento de propostas em aberto
        for mod in cfg["modalidades_abertas"]:
            print(f"[{uf}] propostas em aberto - {MODALIDADES.get(mod, mod)}")
            params = {"dataFinal": (hoje + dt.timedelta(days=120)).strftime("%Y%m%d"),
                      "codigoModalidadeContratacao": mod, "uf": uf}
            for r in paginar(f"{API_CONSULTA}/contratacoes/proposta", params, 50):
                processar(r, "aberta")
        # 2) Publicações recentes (pega dispensas rápidas e o que ainda não abriu propostas)
        ini = hoje - dt.timedelta(days=cfg["dias_publicacao_recente"])
        for mod in cfg["modalidades_recentes"]:
            print(f"[{uf}] publicadas desde {ini:%d/%m} - {MODALIDADES.get(mod, mod)}")
            params = {"dataInicial": ini.strftime("%Y%m%d"), "dataFinal": hoje.strftime("%Y%m%d"),
                      "codigoModalidadeContratacao": mod, "uf": uf}
            for r in paginar(f"{API_CONSULTA}/contratacoes/publicacao", params, 50):
                processar(r, "recente")
    con.commit()

    REL_DIR.mkdir(exist_ok=True)
    caminho = REL_DIR / f"{hoje:%Y-%m-%d}_radar.md"
    abertas = con.execute(
        "SELECT * FROM contratacoes WHERE origem IN ('aberta','recente') "
        "AND (encerramento IS NULL OR encerramento >= ?) ORDER BY encerramento",
        (hoje.isoformat(),)).fetchall()
    cols = [d[0] for d in con.execute("SELECT * FROM contratacoes LIMIT 0").description]
    abertas = [dict(zip(cols, a)) for a in abertas]
    ids_novos = {n["id"] for n in novos}
    caminho.write_text(montar_relatorio_radar(abertas, ids_novos), encoding="utf-8")
    print(f"\n{encontrados} oportunidades do nicho; {len(novos)} novas. Relatório: {caminho}")

    if novos:
        notificar(cfg, montar_alerta(novos))
    if contexto_novos:
        # Lê o PDF do edital (sem IA) de toda oportunidade aberta que ainda não foi lida.
        for linha in abertas:
            try:
                ler_edital(cfg, linha["id"])
            except Exception as e:
                print(f"  falha ao ler o edital de {linha['id']}: {e}", file=sys.stderr)
        # Monta o histórico de toda oportunidade aberta que ainda não tem contexto.json.
        for linha in abertas:
            if (REL_DIR / "editais" / re.sub(r"[^\w]", "_", linha["id"]) / "contexto.json").exists():
                continue
            try:
                comando_analisar(cfg, linha["id"], so_contexto=True)
            except Exception as e:
                print(f"  falha ao montar contexto de {linha['id']}: {e}", file=sys.stderr)
    if planos and not os.environ.get("ANTHROPIC_API_KEY"):
        print("Sem ANTHROPIC_API_KEY: planos automáticos desligados.")
    elif planos:
        # Gera o plano de cada oportunidade aberta que ainda não tem um (as de prazo mais curto primeiro).
        feitos = 0
        for linha in abertas:
            if feitos >= planos:
                break
            if (REL_DIR / "editais" / re.sub(r"[^\w]", "_", linha["id"]) / "plano_para_ganhar.md").exists():
                continue
            feitos += 1
            try:
                comando_analisar(cfg, linha["id"])
            except (Exception, SystemExit) as e:
                print(f"  falha ao gerar plano de {linha['id']}: {e}", file=sys.stderr)
    for linha in sorted(novos, key=lambda x: -(x["pontos"] or 0))[:analisar_top]:
        try:
            comando_analisar(cfg, linha["id"], sem_ia=False)
        except (Exception, SystemExit) as e:  # um edital com problema não pode parar o radar
            print(f"  falha ao analisar {linha['id']}: {e}", file=sys.stderr)
    con.close()
    return novos


def fmt_moeda(v) -> str:
    if v in (None, ""):
        return "não informado"
    return "R$ " + f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_data(s) -> str:
    if not s:
        return "não informada"
    try:
        return dt.datetime.fromisoformat(str(s)[:19]).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return str(s)


def montar_relatorio_radar(linhas: list[dict], ids_novos: set) -> str:
    out = [f"# Radar de licitações - {dt.date.today():%d/%m/%Y}", "",
           f"{len(linhas)} oportunidades do nicho com prazo em aberto "
           f"({len(ids_novos)} novas desde a última busca).", ""]
    for l in linhas:
        novo = " 🆕" if l["id"] in ids_novos else ""
        out += [f"## {l['orgao']} - {l['municipio']}/{l['uf']}{novo}",
                f"- **Objeto:** {l['objeto']}",
                f"- **Modalidade:** {l['modalidade']} | **Situação:** {l['situacao']}",
                f"- **Valor estimado:** {fmt_moeda(l['valor_estimado'])}",
                f"- **Propostas:** de {fmt_data(l['abertura'])} até {fmt_data(l['encerramento'])}",
                f"- **Por que entrou:** {l['motivos']} (pontos: {l['pontos']})",
                f"- **Código PNCP:** `{l['id']}`",
                f"- **Link:** {l['link'] or 'https://pncp.gov.br/app/editais'}",
                f"- Para o plano de ação: `python radar.py analisar \"{l['id']}\"`", ""]
    return "\n".join(out)


def montar_alerta(novos: list[dict]) -> str:
    linhas = [f"Radar PCM: {len(novos)} licitação(ões) nova(s)"]
    for l in novos[:10]:
        linhas.append(f"\n• {l['orgao']} ({l['municipio']}/{l['uf']})\n  {str(l['objeto'])[:160]}\n"
                      f"  {l['modalidade']} | {fmt_moeda(l['valor_estimado'])} | até {fmt_data(l['encerramento'])}\n"
                      f"  {l['id']}")
    return "\n".join(linhas)


def notificar(cfg: dict, texto: str) -> None:
    import os
    tg = dict(cfg.get("telegram") or {})
    tg["token"] = os.environ.get("TELEGRAM_TOKEN") or tg.get("token")
    tg["chat_id"] = os.environ.get("TELEGRAM_CHAT_ID") or tg.get("chat_id")
    if not (tg.get("token") and tg.get("chat_id")):
        return
    dados = urllib.parse.urlencode({"chat_id": tg["chat_id"], "text": texto[:4000]}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{tg['token']}/sendMessage", dados, timeout=30)
    except Exception as e:
        print(f"  aviso: não consegui enviar ao Telegram: {e}", file=sys.stderr)


# --------------------------------------------------------------------------- histórico


def comando_historico(cfg: dict, meses: int) -> None:
    """Varre publicações passadas por UF e guarda as do nicho (base de órgãos semelhantes)."""
    con = abrir_db()
    hoje = dt.date.today()
    inicio = hoje - dt.timedelta(days=30 * meses)
    total = 0
    for uf in cfg["historico"]["ufs"]:
        for mod in cfg["historico"]["modalidades"]:
            janela_ini = inicio
            while janela_ini < hoje:
                janela_fim = min(janela_ini + dt.timedelta(days=30), hoje)
                print(f"[{uf}] {MODALIDADES.get(mod)} {janela_ini:%m/%Y}")
                params = {"dataInicial": janela_ini.strftime("%Y%m%d"),
                          "dataFinal": janela_fim.strftime("%Y%m%d"),
                          "codigoModalidadeContratacao": mod, "uf": uf}
                for r in paginar(f"{API_CONSULTA}/contratacoes/publicacao", params, 50, max_paginas=40):
                    registrar_orgao(con, r)
                    pontos, motivos = avaliar_objeto(
                        f"{r.get('objetoCompra', '')} {r.get('informacaoComplementar', '')}", cfg)
                    if pontos >= cfg["filtro"]["pontuacao_minima"] and r.get("numeroControlePNCP"):
                        salvar(con, registro_para_linha(r, pontos, motivos, "historico"))
                        total += 1
                con.commit()
                janela_ini = janela_fim + dt.timedelta(days=1)
    print(f"{total} contratações do nicho guardadas. Buscando vencedores e preços...")
    ids = [r[0] for r in con.execute(
        "SELECT id FROM contratacoes WHERE id NOT IN (SELECT id FROM resultados_buscados)")]
    for i, cid in enumerate(ids, 1):
        print(f"  resultados {i}/{len(ids)}: {cid}")
        buscar_resultados(con, cid)
    con.close()


# --------------------------------------------------------------------------- licitações futuras (PCA)


def _coluna(cab: list[str], *pistas: str) -> str | None:
    norm = {c: re.sub(r"[^a-z]", "", normalizar(c)) for c in cab}
    for p in pistas:
        for c, n in norm.items():
            if p in n:
                return c
    return None


def _numero(v) -> float | None:
    v = str(v or "").strip()
    if not v:
        return None
    if "," in v:
        v = v.replace(".", "").replace(",", ".")
    try:
        return float(v)
    except ValueError:
        return None


def _data_iso(v) -> str | None:
    v = str(v or "").strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", v) or None
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", v)
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


LOCAIS_AM = re.compile(r"amazon|manaus|tabatinga|humaita|tefe|parintins|itacoatiara|coari|manacapuru|sao gabriel|"
                       r"barcelos|eirunepe|labrea|benjamin constant|maues|boca do acre|santo antonio do ica|"
                       r"distrito naval|comando militar da amazonia|12. regiao militar|cma\b|7. comar|ala 8")
INICIO_MANUTENCAO = re.compile(r"manutencao|assistencia tecnica|calibracao|conserto|reparo|engenharia clinica")


def consertar_texto(t) -> str:
    """Corrige texto UTF-8 lido duas vezes (ex.: 'FUNDAÃ‡ÃƒO')."""
    t = str(t or "")
    if "Ã" in t or "Â" in t:
        for cod in ("cp1252", "latin-1"):
            try:
                return t.encode(cod).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
    return t


def prevista_relevante(descricao: str, esfera: str | None, unidade: str | None) -> bool:
    """Só compras cujo objeto principal é manutenção, e de unidades no Amazonas quando o órgão é federal."""
    if not INICIO_MANUTENCAO.search(normalizar(descricao)[:70]):
        return False  # ex.: locação de equipamento com manutenção inclusa
    if esfera == "F" and not LOCAIS_AM.search(normalizar(unidade)):
        return False  # órgão federal: o plano traz unidades do país inteiro
    return True


def ler_csv_pca(bruto: bytes) -> list[dict]:
    for cod in ("utf-8-sig", "latin-1"):
        try:
            texto = bruto.decode(cod)
            break
        except UnicodeDecodeError:
            continue
    amostra = texto[:4000]
    sep = ";" if amostra.count(";") > amostra.count(",") else ","
    return list(csv.DictReader(io.StringIO(texto), delimiter=sep))


def comando_previstas(cfg: dict) -> None:
    """Lê o Plano de Contratações Anual (PCA) dos órgãos conhecidos e guarda as compras previstas do nicho."""
    con = abrir_db()
    hoje = dt.date.today()
    ufs = cfg.get("previstas", {}).get("ufs", cfg["ufs"])
    orgaos = con.execute(f"SELECT cnpj, nome, uf, municipio, esfera FROM orgaos WHERE uf IN ({','.join('?' * len(ufs))})",
                         ufs).fetchall()
    anos = [hoje.year, hoje.year + 1]
    print(f"Planos anuais: {len(orgaos)} órgãos x anos {anos}")
    cab_mostrado = False
    achados = 0
    for i, (cnpj, nome, uf, municipio, esfera) in enumerate(orgaos, 1):
        for ano in anos:
            try:
                bruto = http_get(f"{API_PNCP}/orgaos/{cnpj}/pca/{ano}/csv", binario=True, tentativas=2, timeout=40)
            except Exception as e:
                print(f"  {cnpj} {ano}: falhou ({e})", file=sys.stderr)
                continue
            if not bruto:
                continue
            linhas = ler_csv_pca(bruto)
            if not linhas:
                continue
            con.execute("DELETE FROM previstas WHERE cnpj=? AND ano=?", (cnpj, ano))
            cab = list(linhas[0].keys())
            if not cab_mostrado:
                print("  colunas do CSV:", cab)
                cab_mostrado = True
            c_desc = _coluna(cab, "descricaoitem", "descricao", "objeto")
            c_cat = _coluna(cab, "categoria")
            c_val = _coluna(cab, "valortotal", "valororcamento", "valor")
            c_data = _coluna(cab, "datadesejada", "data")
            c_uni = _coluna(cab, "unidaderesponsavel", "unidaderequisitante", "nomeunidade", "unidade")
            c_nome = _coluna(cab, "nomedafuturacontratacao")
            c_classe = _coluna(cab, "classificacaosuperiornome", "pdmdescricao", "grupocontratacaonome")
            c_num = _coluna(cab, "numeroitem", "item")
            for k, ln in enumerate(linhas):
                texto = " ".join(str(ln.get(c) or "") for c in (c_desc, c_classe, c_cat) if c)
                pontos, _ = avaliar_objeto(texto, cfg)
                if pontos < cfg["filtro"]["pontuacao_minima"]:
                    continue
                desc = consertar_texto(ln.get(c_desc) if c_desc else texto).strip()
                unidade = consertar_texto(ln.get(c_uni)) if c_uni else ""
                if not prevista_relevante(desc, esfera, unidade):
                    continue
                if c_nome and ln.get(c_nome):
                    unidade = f"{unidade} · {consertar_texto(ln.get(c_nome)).strip()}"[:200]
                data = _data_iso(ln.get(c_data)) if c_data else None
                if data and data < hoje.replace(day=1).isoformat():
                    continue
                chave = str(ln.get(c_num) or k) if c_num else str(k)
                con.execute("INSERT OR REPLACE INTO previstas VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (cnpj, ano, chave, nome, uf, municipio, desc,
                             ln.get(c_cat) if c_cat else None, unidade,
                             _numero(ln.get(c_val)) if c_val else None, data, pontos,
                             dt.datetime.now().isoformat(timespec="seconds")))
                achados += 1
        con.commit()
        if i % 20 == 0:
            print(f"  {i}/{len(orgaos)} órgãos lidos, {achados} compras previstas do nicho")
    con.execute("DELETE FROM previstas WHERE data_desejada IS NOT NULL AND data_desejada < ?",
                (hoje.replace(day=1).isoformat(),))
    con.commit()
    con.close()
    print(f"{achados} compras previstas do nicho encontradas nos planos anuais.")


def partes_id(cid: str) -> tuple[str, int, int]:
    """'00394460000141-1-000123/2026' -> (cnpj, ano, sequencial)."""
    m = re.match(r"^(\d{14})-\d+-(\d+)/(\d{4})$", cid.strip())
    if not m:
        raise ValueError(f"Código PNCP inválido: {cid}. Formato esperado: CNPJ-1-SEQUENCIAL/ANO")
    return m.group(1), int(m.group(3)), int(m.group(2))


def buscar_itens(cid: str) -> list[dict]:
    cnpj, ano, seq = partes_id(cid)
    itens = http_get(f"{API_PNCP}/orgaos/{cnpj}/compras/{ano}/{seq}/itens",
                     {"pagina": 1, "tamanhoPagina": 100})
    return itens if isinstance(itens, list) else (itens or {}).get("data", []) if itens else []


def buscar_resultados(con: sqlite3.Connection, cid: str) -> None:
    cnpj, ano, seq = partes_id(cid)
    try:
        itens = buscar_itens(cid)
        for it in itens[:30]:
            n = g(it, "numeroItem")
            if n is None or it.get("temResultado") is False:
                continue
            res = http_get(f"{API_PNCP}/orgaos/{cnpj}/compras/{ano}/{seq}/itens/{n}/resultados") or []
            for r in res if isinstance(res, list) else [res]:
                con.execute("INSERT OR REPLACE INTO resultados VALUES (?,?,?,?,?,?,?,?,?,?)", (
                    cid, n, g(it, "descricao"), g(r, "quantidadeHomologada", padrao=g(it, "quantidade")),
                    g(it, "valorUnitarioEstimado"), g(r, "valorUnitarioHomologado"),
                    g(r, "valorTotalHomologado"), g(r, "nomeRazaoSocialFornecedor", "razaoSocialFornecedor"),
                    g(r, "niFornecedor"), g(r, "porteFornecedorNome", "porteFornecedor")))
        con.execute("INSERT OR REPLACE INTO resultados_buscados VALUES (?,?)", (cid, dt.date.today().isoformat()))
        con.commit()
    except Exception as e:
        print(f"    aviso: sem resultados para {cid}: {e}", file=sys.stderr)


# --------------------------------------------------------------------------- analisar


def detalhar_contratacao(cid: str, con: sqlite3.Connection | None = None) -> dict:
    """Usa o registro salvo pelo radar; se não houver, tenta a API (o endpoint de detalhe mudou de endereço)."""
    if con is not None:
        row = con.execute("SELECT bruto FROM contratacoes WHERE id=?", (cid,)).fetchone()
        if row and row[0]:
            return json.loads(row[0])
    cnpj, ano, seq = partes_id(cid)
    for base in (f"{API_CONSULTA}/orgaos", f"{API_PNCP}/orgaos"):
        try:
            d = http_get(f"{base}/{cnpj}/compras/{ano}/{seq}", tentativas=2)
            if isinstance(d, dict) and d.get("numeroControlePNCP"):
                return d
        except Exception as e:
            print(f"  aviso: detalhe indisponível em {base}: {e}", file=sys.stderr)
    return {}


def baixar_documentos(cid: str, destino: Path, limite_mb: float) -> list[dict]:
    """Baixa os arquivos do edital. ZIPs são abertos e os PDFs de dentro são usados."""
    cnpj, ano, seq = partes_id(cid)
    lista = http_get(f"{API_PNCP}/orgaos/{cnpj}/compras/{ano}/{seq}/arquivos") or []
    destino.mkdir(parents=True, exist_ok=True)
    docs, total = [], 0.0
    for a in lista if isinstance(lista, list) else []:
        url = g(a, "url", "uri", "link")
        titulo = g(a, "titulo", "tipoDocumentoNome", padrao="documento")
        if not url:
            continue
        try:
            conteudo = http_get(url, binario=True)
        except Exception as e:
            docs.append({"titulo": titulo, "erro": str(e)})
            continue
        if not conteudo:
            continue
        arquivos = []
        if conteudo[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
                for nome in z.namelist():
                    if nome.lower().endswith(".pdf"):
                        arquivos.append((Path(nome).name, z.read(nome)))
        elif conteudo[:4] == b"%PDF":
            arquivos.append((f"{titulo}.pdf", conteudo))
        else:
            docs.append({"titulo": titulo, "url": url, "aviso": "formato não-PDF; leia manualmente"})
        for nome, dados in arquivos:
            nome_seguro = re.sub(r"[^\w.\- ]", "_", nome)[:120]
            (destino / nome_seguro).write_bytes(dados)
            mb = len(dados) / 1e6
            incluir = total + mb <= limite_mb
            total += mb if incluir else 0
            docs.append({"titulo": titulo, "arquivo": str(destino / nome_seguro), "mb": round(mb, 2),
                         "enviar_ia": incluir, "url": url})
    return docs


def ler_edital(cfg: dict, cid: str) -> Path | None:
    """Baixa os PDFs do edital e grava edital_trechos.json com os trechos-chave (sem IA)."""
    import leitor_edital
    pasta = REL_DIR / "editais" / re.sub(r"[^\w]", "_", cid)
    saida = pasta / "edital_trechos.json"
    if saida.exists():
        return saida
    print(f"  lendo o edital de {cid}...")
    docs = baixar_documentos(cid, pasta, cfg["analise"]["limite_mb_documentos"])
    pdfs = [Path(d["arquivo"]) for d in docs if d.get("arquivo")]
    dados = leitor_edital.ler(pdfs)
    dados["documentos"] = [{"titulo": d.get("titulo"), "arquivo": Path(d["arquivo"]).name if d.get("arquivo") else None,
                            "url": d.get("url")} for d in docs]
    pasta.mkdir(parents=True, exist_ok=True)
    saida.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    return saida


def compras_do_orgao(con: sqlite3.Connection, cnpj: str, meses: int, cfg: dict) -> list[dict]:
    """Compras passadas do órgão no nicho (pregões e dispensas), com vencedores e preços."""
    hoje = dt.date.today()
    ini = hoje - dt.timedelta(days=30 * meses)
    achados = []
    while ini < hoje:
        fim = min(ini + dt.timedelta(days=180), hoje)
        for mod in cfg["historico"]["modalidades"]:
            params = {"dataInicial": ini.strftime("%Y%m%d"), "dataFinal": fim.strftime("%Y%m%d"),
                      "codigoModalidadeContratacao": mod, "cnpj": cnpj}
            try:
                for r in paginar(f"{API_CONSULTA}/contratacoes/publicacao", params, 50, max_paginas=10):
                    if g(r.get("orgaoEntidade"), "cnpj") not in (None, cnpj):
                        continue  # a API pode ignorar o filtro sem avisar
                    pontos, motivos = avaliar_objeto(
                        f"{r.get('objetoCompra', '')} {r.get('informacaoComplementar', '')}", cfg)
                    if pontos >= cfg["filtro"]["pontuacao_minima"] and r.get("numeroControlePNCP"):
                        salvar(con, registro_para_linha(r, pontos, motivos, "historico"))
                        achados.append(r["numeroControlePNCP"])
            except Exception as e:
                print(f"  aviso: compras do órgão indisponíveis ({e})", file=sys.stderr)
        con.commit()
        ini = fim + dt.timedelta(days=1)
    saida = []
    for cid in dict.fromkeys(achados):
        if not con.execute("SELECT 1 FROM resultados_buscados WHERE id=?", (cid,)).fetchone():
            buscar_resultados(con, cid)
        row = con.execute("SELECT objeto, modalidade, valor_estimado, valor_homologado, publicacao FROM contratacoes "
                          "WHERE id=?", (cid,)).fetchone()
        res = con.execute("SELECT descricao, valor_unit_estimado, valor_unit_homologado, valor_total_homologado, "
                          "fornecedor, porte FROM resultados WHERE id=?", (cid,)).fetchall()
        saida.append({"id": cid, "objeto": row[0], "modalidade": row[1], "valor_estimado": row[2],
                      "valor_homologado": row[3], "publicacao": row[4],
                      "resultados": [dict(zip(["item", "unit_estimado", "unit_homologado", "total_homologado",
                                               "vencedor", "porte"], x)) for x in res]})
    return saida


def historico_orgao(cnpj: str, meses: int, cfg: dict) -> dict:
    """Contratos do próprio órgão (todos, marcando os do nicho)."""
    hoje = dt.date.today()
    contratos = []
    ini = hoje - dt.timedelta(days=30 * meses)
    indisponivel = None
    while ini < hoje and not indisponivel:
        fim = min(ini + dt.timedelta(days=365), hoje)
        params = {"dataInicial": ini.strftime("%Y%m%d"), "dataFinal": fim.strftime("%Y%m%d"), "cnpjOrgao": cnpj}
        try:
            pagina = list(paginar_tolerante(f"{API_CONSULTA}/contratos", params, 100, max_paginas=10))
        except Exception as e:
            indisponivel = f"consulta de contratos do PNCP indisponível: {e}"
            break
        for c in pagina:
            # A API pode ignorar filtros sem avisar: confere o CNPJ do órgão no próprio registro.
            if g(c.get("orgaoEntidade"), "cnpj") not in (None, cnpj):
                continue
            pontos, motivos = avaliar_objeto(g(c, "objetoContrato", padrao=""), cfg)
            contratos.append({
                "objeto": g(c, "objetoContrato"), "fornecedor": g(c, "nomeRazaoSocialFornecedor"),
                "valor_global": g(c, "valorGlobal", "valorInicial"), "assinatura": g(c, "dataAssinatura"),
                "vigencia_fim": g(c, "dataVigenciaFim"), "do_nicho": pontos >= cfg["filtro"]["pontuacao_minima"],
                "controle": g(c, "numeroControlePNCP"),
            })
        ini = fim + dt.timedelta(days=1)
    nicho = [c for c in contratos if c["do_nicho"]]
    return {"contratos_do_nicho": nicho, "aviso": indisponivel,
            "total_contratos_periodo": len(contratos),
            "fornecedores_frequentes_do_orgao": contar([c["fornecedor"] for c in contratos])[:10]}


def contar(nomes) -> list[tuple[str, int]]:
    cont: dict[str, int] = {}
    for n in nomes:
        if n:
            cont[n] = cont.get(n, 0) + 1
    return sorted(cont.items(), key=lambda x: -x[1])


def historico_semelhantes(con: sqlite3.Connection, alvo: dict, cfg: dict, limite: int = 25) -> dict:
    """Compras do nicho por outros órgãos, ordenadas por semelhança com a licitação alvo."""
    termos_alvo = set(avaliar_objeto(alvo.get("objeto") or "", cfg)[1])
    linhas = con.execute("SELECT id, cnpj, uf, municipio, orgao, esfera, modalidade, objeto, valor_estimado, "
                         "valor_homologado, publicacao, motivos FROM contratacoes WHERE id != ?",
                         (alvo["id"],)).fetchall()
    pontuados = []
    for (cid, cnpj, uf, mun, org, esf, mod, obj, ve, vh, pub, mot) in linhas:
        termos = set((mot or "").split(", "))
        s = len(termos & termos_alvo) * 2
        s += 2 if uf == alvo.get("uf") else 0
        s += 1 if esf and esf == alvo.get("esfera") else 0
        s += 1 if cnpj == alvo.get("cnpj") else 0
        if s > 0:
            pontuados.append((s, {"id": cid, "orgao": org, "municipio": mun, "uf": uf, "modalidade": mod,
                                  "objeto": obj, "valor_estimado": ve, "valor_homologado": vh,
                                  "publicacao": pub}))
    pontuados.sort(key=lambda x: (x[0], x[1]["publicacao"] or ""), reverse=True)
    semelhantes = [p[1] for p in pontuados[:limite]]
    for s in semelhantes:
        res = con.execute("SELECT descricao, quantidade, valor_unit_estimado, valor_unit_homologado, "
                          "valor_total_homologado, fornecedor, porte FROM resultados WHERE id=?",
                          (s["id"],)).fetchall()
        s["resultados"] = [dict(zip(["item", "qtd", "unit_estimado", "unit_homologado", "total_homologado",
                                     "vencedor", "porte"], r)) for r in res]
    descontos = [1 - s["valor_homologado"] / s["valor_estimado"] for s in semelhantes
                 if s.get("valor_homologado") and s.get("valor_estimado")]
    vencedores = contar(r["vencedor"] for s in semelhantes for r in s["resultados"])
    return {
        "contratacoes_semelhantes": semelhantes,
        "desconto_medio_sobre_estimado": round(statistics.mean(descontos), 3) if descontos else None,
        "desconto_mediano_sobre_estimado": round(statistics.median(descontos), 3) if descontos else None,
        "amostras_desconto": len(descontos),
        "vencedores_mais_frequentes": vencedores[:10],
        "aviso": ("Base local vazia ou pequena: rode `python radar.py historico` para enriquecer."
                  if len(linhas) < 20 else None),
    }


INSTRUCOES_PLANO = """Você é um consultor sênior de licitações públicas no Brasil, especialista em contratos de
manutenção de equipamentos médico-hospitalares, assessorando a PCM Serviços de Manutenção (Manaus/AM).

Monte o PLANO PARA GANHAR ESTA LICITAÇÃO ESPECÍFICA. Regras:
- Baseie-se primeiro no edital e anexos enviados (cite item/cláusula e página sempre que possível),
  depois no histórico do órgão e de órgãos semelhantes fornecido em JSON, e use a base de conhecimento
  do sistema apenas como referência geral.
- Não invente dados. Quando algo não estiver nos documentos, diga "não consta no edital" e indique o
  que perguntar ao órgão (pedido de esclarecimento).
- Datas: calcule as datas-limite reais (esclarecimento/impugnação, envio de proposta, sessão) a partir
  das datas do edital. Hoje é {hoje}.
- Seja prático e direto, em português do Brasil, escrito para o dono da empresa executar.

Estrutura obrigatória (Markdown):
1. Veredito: participar ou não, nota de atratividade de 0 a 10 e os 3 motivos principais.
2. Resumo da licitação: órgão, objeto, lotes/itens, equipamentos e locais, valor estimado, modalidade,
   critério de julgamento, modo de disputa, exclusividade ME/EPP, SRP, vigência, forma de pagamento.
3. Calendário de ações com datas: do dia de hoje até a assinatura do contrato.
4. Checklist de habilitação específico deste edital (cada documento exigido, com o item do edital,
   e um alerta para o que costuma derrubar empresas). Destaque exigências técnicas difíceis.
5. Riscos do termo de referência (peças, SLA no interior, logística, deslocamentos, multas, garantia,
   pagamento) e, para cada um: aceitar e precificar, pedir esclarecimento ou impugnar. Traga o texto
   pronto dos pedidos de esclarecimento/impugnação recomendados.
6. Estratégia de preço: o que o histórico mostra (descontos praticados, preços homologados, vencedores
   recorrentes e porte), faixa de lance sugerida em % do estimado, como calcular o preço mínimo (piso)
   com os custos que devem entrar, e alerta de inexequibilidade.
7. Concorrência: quem provavelmente vai disputar e como se diferenciar.
8. Roteiro para o dia da sessão e para depois dela (proposta ajustada, documentos, recurso).
9. O que fazer agora para ficar mais competitivo nas próximas licitações deste órgão.
"""


def comando_analisar(cfg: dict, cid: str, sem_ia: bool = False, so_contexto: bool = False) -> Path:
    con = abrir_db()
    cnpj, ano, seq = partes_id(cid)
    print(f"Analisando {cid}...")
    detalhe = detalhar_contratacao(cid, con)
    linha = registro_para_linha(detalhe, *avaliar_objeto(detalhe.get("objetoCompra", ""), cfg), "analisada") \
        if detalhe else None
    if linha:
        linha.pop("origem")  # mantém a origem que o radar registrou
        linha["origem"] = (con.execute("SELECT origem FROM contratacoes WHERE id=?", (cid,)).fetchone() or ["analisada"])[0]
        salvar(con, linha)
        con.commit()
    alvo = linha or {"id": cid, "cnpj": cnpj}
    print("  itens...")
    itens = buscar_itens(cid)
    pasta = REL_DIR / "editais" / re.sub(r"[^\w]", "_", cid)
    print("  documentos do edital...")
    docs = [] if so_contexto else baixar_documentos(cid, pasta, cfg["analise"]["limite_mb_documentos"])
    print("  histórico do órgão...")
    hist_orgao = historico_orgao(cnpj, cfg["analise"]["meses_historico_orgao"], cfg)
    hist_orgao["compras_do_nicho_com_resultados"] = compras_do_orgao(
        con, cnpj, cfg["analise"]["meses_historico_orgao"], cfg)
    print("  histórico de órgãos semelhantes...")
    hist_sem = historico_semelhantes(con, alvo, cfg)
    con.close()

    contexto = {
        "licitacao": {k: v for k, v in (linha or {}).items() if k not in ("bruto",)},
        "itens": [{"numero": g(i, "numeroItem"), "descricao": g(i, "descricao"), "quantidade": g(i, "quantidade"),
                   "unidade": g(i, "unidadeMedida"), "valor_unit_estimado": g(i, "valorUnitarioEstimado"),
                   "valor_total": g(i, "valorTotal"), "beneficio_me_epp": g(i, "tipoBeneficioNome"),
                   "criterio": g(i, "criterioJulgamentoNome")} for i in itens],
        "documentos": [{k: v for k, v in d.items() if k != "arquivo"} | {"arquivo": Path(d["arquivo"]).name}
                       if "arquivo" in d else d for d in docs],
        "historico_do_orgao": hist_orgao,
        "historico_de_orgaos_semelhantes": hist_sem,
        "empresa": cfg["empresa"],
    }
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "contexto.json").write_text(json.dumps(contexto, ensure_ascii=False, indent=2, default=str),
                                         encoding="utf-8")
    instrucoes = INSTRUCOES_PLANO.format(hoje=dt.date.today().strftime("%d/%m/%Y"))
    saida = pasta / "plano_para_ganhar.md"

    if so_contexto:
        print(f"Contexto salvo em {pasta / 'contexto.json'}")
        return pasta
    if sem_ia:
        (pasta / "LEIA-ME.txt").write_text(
            "Para gerar o plano sem API: abra o Claude (claude.ai), anexe os PDFs desta pasta, o arquivo\n"
            "contexto.json e o playbook_licitacoes.md, e cole o texto de prompt.txt.\n", encoding="utf-8")
        (pasta / "prompt.txt").write_text(instrucoes, encoding="utf-8")
        print(f"Pacote de contexto pronto em {pasta}")
        return pasta

    plano = gerar_plano_com_ia(cfg, instrucoes, contexto, [d for d in docs if d.get("enviar_ia")])
    cabecalho = (f"<!-- gerado em {dt.datetime.now():%d/%m/%Y %H:%M} | {cid} -->\n"
                 f"> Rascunho gerado por IA. Revise e confirme tudo no edital antes de agir.\n\n")
    saida.write_text(cabecalho + plano, encoding="utf-8")
    print(f"Plano salvo em {saida}")
    notificar(cfg, f"Plano pronto para {alvo.get('orgao') or cid}: {saida}")
    return saida


def gerar_plano_com_ia(cfg: dict, instrucoes: str, contexto: dict, docs: list[dict]) -> str:
    try:
        import anthropic
    except ImportError:
        sys.exit("Instale o pacote: pip install anthropic  (ou use --sem-ia)")
    client = anthropic.Anthropic()
    conteudo = []
    for d in docs:
        dados = base64.standard_b64encode(Path(d["arquivo"]).read_bytes()).decode()
        conteudo.append({"type": "document", "title": Path(d["arquivo"]).name,
                         "source": {"type": "base64", "media_type": "application/pdf", "data": dados}})
    if not docs:
        conteudo.append({"type": "text", "text": "ATENÇÃO: não foi possível baixar o edital em PDF. "
                                                 "Trabalhe com os metadados e diga claramente o que falta verificar."})
    conteudo.append({"type": "text", "text": "Dados estruturados (PNCP e histórico):\n```json\n" +
                     json.dumps(contexto, ensure_ascii=False, default=str) + "\n```\n\n" + instrucoes})
    sistema = [{"type": "text", "text": PLAYBOOK_PATH.read_text(encoding="utf-8"),
                "cache_control": {"type": "ephemeral"}}]
    try:
        with client.beta.messages.stream(
            model=cfg["analise"]["modelo"],
            max_tokens=64000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            thinking={"type": "adaptive"},
            output_config={"effort": cfg["analise"].get("esforco", "high")},
            system=sistema,
            messages=[{"role": "user", "content": conteudo}],
        ) as stream:
            resp = stream.get_final_message()
    except anthropic.AuthenticationError:
        sys.exit("Credencial da API inválida. Rode `ant auth login` ou defina ANTHROPIC_API_KEY.")
    except anthropic.RateLimitError:
        sys.exit("Limite de uso da API atingido. Tente mais tarde.")
    except anthropic.BadRequestError as e:
        sys.exit(f"Requisição recusada pela API: {e.message}")
    except anthropic.APIStatusError as e:
        sys.exit(f"Erro da API ({e.status_code}): {e.message}")
    except anthropic.APIConnectionError:
        sys.exit("Sem conexão com a API da Anthropic.")
    if resp.stop_reason == "refusal":
        sys.exit("A IA recusou esta análise. Use --sem-ia e revise manualmente.")
    texto = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    if resp.stop_reason == "max_tokens":
        texto += "\n\n> Aviso: a resposta foi cortada por tamanho."
    return texto


# --------------------------------------------------------------------------- CLI


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Radar de licitações da PCM")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("buscar", help="busca oportunidades no PNCP")
    b.add_argument("--analisar", type=int, default=0, help="gera o plano para as N melhores novas")
    b.add_argument("--contexto", action="store_true", help="monta o contexto.json (histórico) de cada nova")
    b.add_argument("--planos", type=int, default=0, help="gera com IA o plano de até N abertas sem plano (precisa de ANTHROPIC_API_KEY)")
    h = sub.add_parser("historico", help="monta a base de licitações semelhantes")
    h.add_argument("--meses", type=int, default=24)
    sub.add_parser("previstas", help="lê os planos anuais (PCA) e lista compras futuras do nicho")
    a = sub.add_parser("analisar", help="plano específico para ganhar uma licitação")
    a.add_argument("id", help="código PNCP, ex.: 04312401000108-1-000123/2026")
    a.add_argument("--sem-ia", action="store_true", help="só monta o pacote de contexto")
    a.add_argument("--so-contexto", action="store_true", help="só o contexto.json, sem baixar o edital")
    args = p.parse_args(argv)
    cfg = carregar_config()
    if args.cmd == "buscar":
        comando_buscar(cfg, args.analisar, args.contexto, args.planos)
    elif args.cmd == "previstas":
        comando_previstas(cfg)
    elif args.cmd == "historico":
        comando_historico(cfg, args.meses)
    elif args.cmd == "analisar":
        comando_analisar(cfg, args.id, args.sem_ia, args.so_contexto)


if __name__ == "__main__":
    main()
