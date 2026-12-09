import ftplib
ftp = ftplib.FTP("ftp.datasus.gov.br", timeout=60); ftp.login()
for d in ["/cnes", "/territorio/tabelas/2026", "/territorio/conversoes", "/cnes/TxtCapt"]:
    try:
        ftp.cwd(d); ls=[]; ftp.dir(ls.append); print("==", d, len(ls))
        print("\n".join(l for l in ls if d != "/cnes" or "BASE" in l.upper() or "ESTAB" in l.upper() or "DIR" in l)[-6000:])
    except Exception as e: print(d, "ERRO", e)
