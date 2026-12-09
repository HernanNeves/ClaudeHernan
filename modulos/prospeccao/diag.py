import ftplib, io, json, os, urllib.request, zipfile, tempfile
from pyreaddbc import dbc2dbf
from dbfread import DBF
ftp = ftplib.FTP("ftp.datasus.gov.br", timeout=60); ftp.login()
for sub in ["EQ", "ST"]:
    ftp.cwd(f"/dissemin/publicos/CNES/200508_/Dados/{sub}")
    nomes = sorted(n for n in ftp.nlst() if n.upper().startswith(sub + "AM"))
    print(sub, nomes[-4:])
    ult = nomes[-1]
    buf = io.BytesIO(); ftp.retrbinary("RETR " + ult, buf.write)
    p = tempfile.mktemp(suffix=".dbc"); open(p, "wb").write(buf.getvalue())
    d = p.replace(".dbc", ".dbf"); dbc2dbf(p, d)
    t = DBF(d, encoding="latin-1")
    rows = list(t)
    print(sub, ult, len(rows), t.field_names)
    for r in rows[:3]: print(dict(r))
ftp.cwd("/dissemin/publicos/CNES/200508_/Auxiliar")
print(ftp.nlst())
buf = io.BytesIO(); ftp.retrbinary("RETR TAB_CNES.zip", buf.write)
z = zipfile.ZipFile(buf); names = z.namelist(); print([n for n in names if "EQ" in n.upper() or "UNID" in n.upper() or "TP" in n.upper()][:60])
for n in names:
    if n.upper().endswith(("EQUIP.CNV", "TP_EQUIP.CNV", "TIPEQUIP.CNV", "TP_UNID.CNV", "TPUNID.CNV")):
        print("==", n); print(z.read(n).decode("latin-1")[:4000])
for url in ["https://apidadosabertos.saude.gov.br/cnes/estabelecimentos?codigo_uf=13&limit=2",
            "https://apidadosabertos.saude.gov.br/cnes/estabelecimentos/2017644"]:
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=30)
        print(url, r.status, r.read()[:2500].decode("utf-8", "replace"))
    except Exception as e: print(url, "ERRO", e)
