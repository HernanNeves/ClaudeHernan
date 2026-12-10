#!/usr/bin/env python3
"""
Prospecção da PCM a partir dos dados públicos do CNES (DATASUS).

Baixa do FTP do DATASUS:
  - EQ{UF}{AAMM}.dbc  equipamentos de cada estabelecimento (quantidade existente e em uso)
  - BASE_DE_DADOS_CNES_{AAAAMM}.ZIP  cadastro nacional (nome, endereço, telefone, e-mail, CNPJ)
e gera:
  - modulos/prospeccao/dados/clientes.json   lista priorizada de estabelecimentos do AM
  - docs/clientes/index.html e clientes.json  página no site do radar

Uso: python modulos/prospeccao/cnes.py [--competencia AAAAMM] [--uf AM]
Dependências: pip install pyreaddbc dbfread
O FTP do DATASUS costuma recusar conexões de fora do Brasil só na API REST; o FTP
funciona a partir do GitHub Actions. A API apidadosabertos.saude.gov.br recusa.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import ftplib
import html
import io
import json
import re
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parent.parent
DADOS = AQUI / "dados"
DOCS = RAIZ / "docs" / "clientes"
CONFIG = json.loads((AQUI / "config_prospeccao.json").read_text(encoding="utf-8"))
FTP_HOST = "ftp.datasus.gov.br"
DIR_EQ = "/dissemin/publicos/CNES/200508_/Dados/EQ"
DIR_AUX = "/dissemin/publicos/CNES/200508_/Auxiliar"
DIR_BASE = "/cnes"
UF_COD = {"AC": "12", "AM": "13", "AP": "16", "PA": "15", "RO": "11", "RR": "14", "TO": "17"}


def log(*a):
    print(*a, flush=True)


def ftp() -> ftplib.FTP:
    f = ftplib.FTP(FTP_HOST, timeout=120)
    f.login()
    return f


def baixar(f: ftplib.FTP, caminho: str, destino: Path) -> Path:
    log(f"Baixando {caminho} ...")
    with open(destino, "wb") as out:
        f.retrbinary(f"RETR {caminho}", out.write, blocksize=1 << 20)
    log(f"  {destino.stat().st_size / 1e6:.1f} MB")
    return destino


# --------------------------------------------------------------------------- tabelas auxiliares

def nomes_equipamentos(f: ftplib.FTP, tmp: Path) -> dict[str, str]:
    """Código de 4 dígitos (tipo+código) -> nome, a partir do TAB_CNES do DATASUS."""
    z = zipfile.ZipFile(baixar(f, f"{DIR_AUX}/TAB_CNES.zip", tmp / "TAB_CNES.zip"))
    cands = sorted(n for n in z.namelist() if re.search(r"CNV/equipam\d+\.cnv$", n, re.I))
    nomes: dict[str, str] = {}
    for membro in ([cands[-1]] if cands else []) + [n for n in z.namelist() if n.lower().endswith("cnv/equip_tp.cnv")]:
        for linha in z.read(membro).decode("latin-1").splitlines()[1:]:
            m = re.match(r"^\s*\d+\s+(.+?)\s+(\d{4})\s*$", linha)
            if not m or m.group(2) == "0000":
                continue
            nome = re.sub(r"^\d{4}-", "", m.group(1)).strip()
            nomes.setdefault(m.group(2), nome.capitalize() if nome.isupper() else nome)
    return nomes


def ler_dbc(caminho: Path) -> list[dict]:
    from pyreaddbc import dbc2dbf
    from dbfread import DBF
    dbf = caminho.with_suffix(".dbf")
    dbc2dbf(str(caminho), str(dbf))
    return [dict(r) for r in DBF(str(dbf), encoding="latin-1")]


def ultima(f: ftplib.FTP, pasta: str, padrao: str) -> str:
    f.cwd(pasta)
    nomes = sorted(n for n in f.nlst() if re.fullmatch(padrao, n, re.I))
    if not nomes:
        raise SystemExit(f"Nada encontrado em {pasta} para {padrao}")
    return nomes[-1]


def ler_csv_zip(z: zipfile.ZipFile, padrao: str, filtro=None) -> list[dict]:
    membros = [n for n in z.namelist() if re.search(padrao, n, re.I)]
    if not membros:
        log(f"  (tabela {padrao} não encontrada)")
        return []
    with z.open(membros[0]) as bruto:
        texto = io.TextIOWrapper(bruto, encoding="latin-1", newline="")
        leitor = csv.DictReader(texto, delimiter=";")
        log(f"  {membros[0]}: colunas {leitor.fieldnames}")
        linhas = []
        for r in leitor:
            r = {k.strip().strip('"'): (v or "").strip().strip('"') for k, v in r.items() if k}
            if filtro is None or filtro(r):
                linhas.append(r)
        return linhas


def campo(r: dict, *nomes: str) -> str:
    for n in nomes:
        if r.get(n):
            return r[n]
    return ""


# --------------------------------------------------------------------------- montagem

def esfera(nat_jur: str) -> str:
    # 1xxx = administração pública; 2011/2038/2054 = empresa pública, economia mista, consórcio
    if nat_jur.startswith("1") or nat_jur in CONFIG.get("naturezas_publicas_extra", []):
        return "público"
    if nat_jur.startswith("3"):
        return "filantrópico"
    return "privado"


def formatar_telefone(t: str) -> str:
    d = re.sub(r"\D", "", t or "")
    if len(d) in (10, 11):
        return f"({d[:2]}) {d[2:-4]}-{d[-4:]}"
    return t or ""


def compras_no_radar() -> dict[str, int]:
    """Quantas compras do nicho cada município já publicou no PNCP (base do radar)."""
    db = RAIZ / "radar.db"
    if not db.exists():
        return {}
    try:
        con = sqlite3.connect(db)
        linhas = con.execute("SELECT upper(municipio), COUNT(*) FROM contratacoes WHERE uf='AM' GROUP BY 1").fetchall()
        con.close()
        return {m: n for m, n in linhas if m}
    except sqlite3.Error:
        return {}


def montar(uf: str, competencia: str | None) -> dict:
    tmp = Path(tempfile.mkdtemp())
    f = ftp()
    nomes_eq = nomes_equipamentos(f, tmp)
    log(f"{len(nomes_eq)} tipos de equipamento")

    # Equipamentos (EQ)
    eq_nome = f"EQ{uf}{competencia[2:]}.dbc" if competencia else ultima(f, DIR_EQ, rf"EQ{uf}\d{{4}}\.dbc")
    eq_rows = ler_dbc(baixar(f, f"{DIR_EQ}/{eq_nome}", tmp / eq_nome))
    comp = str(eq_rows[0].get("COMPETEN") or ("20" + eq_nome[4:8]))
    log(f"{len(eq_rows)} linhas de equipamento, competência {comp}")

    pesos = CONFIG["pesos_por_tipo"]
    destaque = {k: v for k, v in CONFIG["pesos_por_equipamento"].items()}
    estab: dict[str, dict] = {}
    for r in eq_rows:
        cod = f"{str(r['TIPEQUIP']).zfill(2)}{str(r['CODEQUIP']).zfill(2)}"
        tipo = cod[:2]
        peso = destaque.get(cod, pesos.get(tipo, 0))
        if peso <= 0 or any(x in nomes_eq.get(cod, "").lower() for x in CONFIG.get("excluir_nomes", [])):
            continue
        e = estab.setdefault(r["CNES"], {
            "cnes": r["CNES"], "ibge": r["CODUFMUN"], "tp_unid": r["TP_UNID"],
            "nat_jur": str(r.get("NAT_JUR") or ""), "cnpj_mantenedora": r.get("CNPJ_MAN") or "",
            "equip": {}, "pontos": 0.0,
        })
        q_ex, q_uso = int(r.get("QT_EXIST") or 0), int(r.get("QT_USO") or 0)
        it = e["equip"].setdefault(cod, {"codigo": cod, "nome": nomes_eq.get(cod, f"Equipamento {cod}"),
                                          "existentes": 0, "em_uso": 0, "sus": False})
        it["existentes"] += q_ex
        it["em_uso"] += q_uso
        it["sus"] = it["sus"] or str(r.get("IND_SUS")) == "1"
        e["pontos"] += peso * min(q_ex, 10) + CONFIG["bonus_por_parado"] * peso * min(max(q_ex - q_uso, 0), CONFIG.get("max_parados_por_equipamento", 5))
    log(f"{len(estab)} estabelecimentos com equipamentos do nicho")

    # Cadastro (nome, endereço, contatos)
    base_nome = (f"BASE_DE_DADOS_CNES_{competencia}.ZIP" if competencia
                 else ultima(f, DIR_BASE, r"BASE_DE_DADOS_CNES_\d{6}\.ZIP"))
    try:
        f.close()
    except Exception:
        pass
    f = ftp()
    z = zipfile.ZipFile(baixar(f, f"{DIR_BASE}/{base_nome}", tmp / base_nome))
    f.close()
    alvo = set(estab)
    cad = {campo(r, "CO_CNES").zfill(7): r for r in ler_csv_zip(
        z, r"tbEstabelecimento\d*\.csv$", lambda r: campo(r, "CO_CNES").zfill(7) in alvo)}
    municipios = {campo(r, "CO_MUNICIPIO"): campo(r, "NO_MUNICIPIO")
                  for r in ler_csv_zip(z, r"tbMunicipio\d*\.csv$", lambda r: campo(r, "CO_SIGLA_ESTADO", "SG_UF") in ("", uf)
                                       or campo(r, "CO_MUNICIPIO").startswith(UF_COD.get(uf, "")))}
    tipos_unid = {campo(r, "CO_TIPO_UNIDADE").zfill(2): campo(r, "DS_TIPO_UNIDADE")
                  for r in ler_csv_zip(z, r"tbTipoUnidade\d*\.csv$")}
    log(f"cadastro: {len(cad)} de {len(alvo)} encontrados; {len(municipios)} municípios")

    radar = compras_no_radar()
    capital = CONFIG["ibge_capital"].get(uf, "")
    clientes = []
    for cnes, e in estab.items():
        c = cad.get(cnes.zfill(7), {})
        mun = municipios.get(e["ibge"], "") or campo(c, "NO_MUNICIPIO") or e["ibge"]
        esf = esfera(e["nat_jur"] or campo(c, "CO_NATUREZA_JUR"))
        equip = sorted(e["equip"].values(), key=lambda i: (-destaque.get(i["codigo"], pesos.get(i["codigo"][:2], 0)), i["nome"]))
        parados = sum(max(i["existentes"] - i["em_uso"], 0) for i in equip)
        interior = e["ibge"] != capital
        if esf == "privado" and not interior:
            segmento = "Clínica/hospital particular em Manaus"
        elif esf == "privado":
            segmento = "Particular no interior"
        elif esf == "filantrópico":
            segmento = "Filantrópico"
        elif interior:
            segmento = "Público no interior"
        else:
            segmento = "Público em Manaus"
        endereco = ", ".join(x for x in [campo(c, "NO_LOGRADOURO"), campo(c, "NU_ENDERECO"), campo(c, "NO_COMPLEMENTO")] if x)
        clientes.append({
            "cnes": cnes,
            "nome": campo(c, "NO_FANTASIA") or campo(c, "NO_RAZAO_SOCIAL") or f"Estabelecimento CNES {cnes}",
            "razao_social": campo(c, "NO_RAZAO_SOCIAL"),
            "tipo": tipos_unid.get(e["tp_unid"].zfill(2), e["tp_unid"]),
            "esfera": esf,
            "natureza_juridica": e["nat_jur"] or campo(c, "CO_NATUREZA_JUR"),
            "segmento": segmento,
            "municipio": mun.title() if mun.isupper() else mun,
            "interior": interior,
            "bairro": campo(c, "NO_BAIRRO").title(),
            "endereco": endereco.title(),
            "cep": campo(c, "CO_CEP"),
            "telefone": formatar_telefone(campo(c, "NU_TELEFONE")),
            "email": campo(c, "NO_EMAIL").lower(),
            "cnpj": campo(c, "NU_CNPJ"),
            "cnpj_mantenedora": e["cnpj_mantenedora"] if e["cnpj_mantenedora"].strip("0") else campo(c, "NU_CNPJ_MANTENEDORA"),
            "latitude": campo(c, "NU_LATITUDE"),
            "longitude": campo(c, "NU_LONGITUDE"),
            "equipamentos": equip,
            "parados": parados,
            "compras_pncp_municipio": radar.get(mun.upper(), 0),
            "pontos": round(e["pontos"] + CONFIG["bonus_segmento"].get(segmento, 0), 1),
            "link_cnes": f"https://cnes.datasus.gov.br/pages/estabelecimentos/consulta.jsp?search={cnes}",
        })
    clientes.sort(key=lambda c: -c["pontos"])
    return {"competencia": comp, "uf": uf, "gerado_em": dt.date.today().isoformat(), "clientes": clientes}


# --------------------------------------------------------------------------- site

def gerar_site(dados: dict) -> None:
    DOCS.mkdir(parents=True, exist_ok=True)
    (DOCS / "clientes.json").write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    modelo = (AQUI / "pagina_clientes.html").read_text(encoding="utf-8")
    comp = dados["competencia"]
    pagina = (modelo
              .replace("{{COMPETENCIA}}", html.escape(f"{comp[4:6]}/{comp[:4]}"))
              .replace("{{TOTAL}}", str(len(dados["clientes"])))
              .replace("{{APP}}", html.escape(CONFIG["app_abordagem"], quote=True)))
    (DOCS / "index.html").write_text(pagina, encoding="utf-8")
    log(f"Página gerada em {DOCS}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--uf", default="AM")
    ap.add_argument("--competencia", help="AAAAMM (padrão: a mais recente no FTP)")
    ap.add_argument("--so-site", action="store_true", help="só refaz a página a partir de dados/clientes.json")
    a = ap.parse_args()
    DADOS.mkdir(exist_ok=True)
    arq = DADOS / "clientes.json"
    if a.so_site:
        dados = json.loads(arq.read_text(encoding="utf-8"))
    else:
        dados = montar(a.uf.upper(), a.competencia)
        arq.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"{len(dados['clientes'])} clientes salvos em {arq}")
    gerar_site(dados)


if __name__ == "__main__":
    sys.exit(main())
