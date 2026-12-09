import ftplib, io, zipfile
ftp = ftplib.FTP("ftp.datasus.gov.br", timeout=60); ftp.login()
for d in ["/cnes", "/territorio", "/territorio/tabelas"]:
    try:
        ftp.cwd(d); ls=[]; ftp.dir(ls.append); print("==", d); print("\n".join(ls[-40:]))
    except Exception as e: print(d, "ERRO", e)
ftp.cwd("/dissemin/publicos/CNES/200508_/Auxiliar")
buf = io.BytesIO(); ftp.retrbinary("RETR TAB_CNES.zip", buf.write)
z = zipfile.ZipFile(buf)
print([n for n in z.namelist()][:400])
for n in ["CNV/equipam2508.cnv", "CNV/Equip_Tp.cnv", "CNV/TP_ESTAB.CNV", "CNV/Equipam_grp.cnv"]:
    print("==", n); print(z.read(n).decode("latin-1")[:6000])
