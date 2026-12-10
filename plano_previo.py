"""Plano prévio para ganhar uma licitação, montado por regras, sem IA e sem custo.

Usa só o que o radar já tem: dados da licitação, itens, histórico do órgão e de órgãos
semelhantes. Não lê o edital em PDF, então cada seção aponta o que conferir nele.
Quando a chave da API for cadastrada, o plano com IA substitui este no site.
"""
from __future__ import annotations

import datetime as dt
import unicodedata


def _norm(t) -> str:
    t = unicodedata.normalize("NFKD", str(t or ""))
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def _brl(v) -> str:
    if v in (None, "") or float(v) == 0:
        return "não informado"
    return "R$ " + f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _pct(v) -> str:
    return f"{v * 100:.0f}%".replace(".", ",")


def _data(s) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(s)[:19])
    except (TypeError, ValueError):
        return None


def _dias_uteis_antes(d: dt.date, n: int) -> dt.date:
    while n:
        d -= dt.timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def _caixa(t: str) -> str:
    t = (t or "").strip()
    letras = [c for c in t if c.isalpha()]
    if letras and sum(c.isupper() for c in letras) / len(letras) > 0.7:
        t = t.lower()
        return t[:1].upper() + t[1:]
    return t


def _nome(t: str) -> str:
    t = (t or "").strip()
    if t != t.upper():
        return t
    peq = {"de", "da", "do", "das", "dos", "e"}
    return " ".join(w if i and w in peq else w.capitalize() for i, w in enumerate(t.lower().split()))


def montar(lic: dict, ctx: dict | None, hoje: dt.date | None = None, edital: dict | None = None) -> str:
    hoje = hoje or dt.date.today()
    ctx = ctx or {}
    itens = ctx.get("itens") or []
    oh = ctx.get("historico_do_orgao") or {}
    se = ctx.get("historico_de_orgaos_semelhantes") or {}
    objeto = _caixa(lic.get("objeto") or "")
    texto = _norm(" ".join([objeto] + [str(i.get("descricao") or "") for i in itens]))
    municipio = lic.get("municipio") or ""
    interior = bool(municipio) and _norm(municipio) != "manaus"
    fim = _data(lic.get("encerramento"))
    valor = lic.get("valor_estimado") or 0
    exclusivos = [i for i in itens if "exclusiva" in _norm(i.get("beneficio_me_epp"))]
    cota = [i for i in itens if "cota" in _norm(i.get("beneficio_me_epp"))]
    engenharia = "engenharia" in texto
    compras = [c for c in (oh.get("compras_do_nicho_com_resultados") or []) if c.get("id") != lic.get("id")]
    sem = [c for c in (se.get("contratacoes_semelhantes") or []) if c.get("id") != lic.get("id")]
    amostras = se.get("amostras_desconto") or 0
    mediana = se.get("desconto_mediano_sobre_estimado")

    md: list[str] = []
    add = md.append

    # 1. Veredito
    favor, contra = [], []
    if any(k in texto for k in ("manutencao", "assistencia tecnica", "calibracao", "engenharia clinica")):
        favor.append("O objeto é serviço de manutenção, o nicho da PCM.")
    if exclusivos:
        favor.append(f"{len(exclusivos)} item(ns) exclusivo(s) para ME/EPP: menos concorrência se a PCM for ME/EPP.")
    if valor and float(valor) >= 100000:
        favor.append(f"Valor estimado relevante ({_brl(valor)}).")
    if compras or oh.get("contratos_do_nicho"):
        favor.append("O órgão já contratou esse serviço antes: há histórico de preço e de vencedor.")
    dias = (fim.date() - hoje).days if fim else None
    if dias is not None and dias <= 3:
        contra.append(f"Prazo curto: faltam {dias} dia(s) para as propostas.")
    if interior:
        contra.append(f"Atendimento em {municipio}: deslocamento e prazo de atendimento pesam no custo.")
    if "peca" in texto:
        contra.append("Há fornecimento de peças: confira se há teto ou se o risco fica com a empresa.")
    nota = 5 + min(len(favor), 4) - min(len(contra), 3)
    veredito = ("Vale disputar, se a habilitação estiver em dia" if nota >= 7 else
                "Vale analisar o edital antes de decidir" if nota >= 5 else "Só disputar se a conta fechar com folga")
    temas = (edital or {}).get("temas") or {}
    titulos = (edital or {}).get("titulos") or {}
    arqs = (edital or {}).get("arquivos") or []
    lidos = [a for a in arqs if a.get("paginas_com_texto")]
    if lidos:
        add(f"> **Plano prévio automático**, montado sem IA com os dados do PNCP, o histórico e a leitura de "
            f"{len(lidos)} arquivo(s) do edital. Os trechos citados indicam arquivo e página: confira no original.\n")
    else:
        add("> **Plano prévio automático**, montado sem IA a partir dos dados do PNCP e do histórico. "
            "O edital em PDF ainda não foi lido: confira cada ponto no edital e no termo de referência.\n")
    add("## 1. Veredito")
    add(f"**{veredito}** (nota {max(nota, 1)}/10 pelos critérios abaixo).\n")
    for f in favor:
        add(f"- A favor: {f}")
    for c in contra:
        add(f"- Atenção: {c}")

    # 2. Calendário
    add("\n## 2. Calendário")
    if fim:
        limite_imp = _dias_uteis_antes(fim.date(), 3)
        certidoes = _dias_uteis_antes(fim.date(), 2)
        linhas = [
            ("Hoje", "Baixar o edital e o termo de referência no PNCP e ler os itens de habilitação e de preço."),
            (limite_imp.strftime("%d/%m/%Y"), "Último dia para pedir esclarecimento ou impugnar o edital "
             "(3 dias úteis antes da abertura; feriados locais podem antecipar esta data)."),
            (certidoes.strftime("%d/%m/%Y"), "Todas as certidões emitidas e válidas na data da sessão; proposta e "
             "planilha de custos prontas."),
            (fim.strftime("%d/%m/%Y às %H:%M"), "Fim do prazo das propostas e início da disputa."),
            ("Após a sessão", "Ficar on-line: o pregoeiro convoca proposta ajustada e documentos com prazo de horas."),
        ]
        if limite_imp == hoje:
            linhas[1] = (limite_imp.strftime("%d/%m/%Y") + " (hoje)", "Último dia para pedir esclarecimento ou "
                         "impugnar o edital. Se houver risco no termo de referência, envie hoje.")
        if limite_imp < hoje:
            linhas[1] = (limite_imp.strftime("%d/%m/%Y"), "O prazo de impugnação já passou: só resta pedir "
                         "esclarecimento informal ou precificar os riscos.")
        add("| Quando | O que fazer |\n|---|---|")
        for q, o in linhas:
            add(f"| {q} | {o} |")
    else:
        add("A data da sessão não veio no PNCP. Procure no edital.")

    # 3. Itens e preço
    add("\n## 3. Itens e estratégia de preço")
    com_faixa = mediana is not None and amostras >= 3
    if itens:
        add("| Item | Quantidade | Unitário estimado | Total estimado |" + (" Faixa de lance (unitário) |" if com_faixa else "")
            + "\n|---|---|---|---|" + ("---|" if com_faixa else ""))
        for i in itens:
            unit = i.get("valor_unit_estimado")
            faixa = "calcular pelo custo"
            if unit and mediana is not None and amostras >= 3:
                lo, hi = max(mediana - 0.05, 0), mediana + 0.05
                faixa = f"{_brl(unit * (1 - hi))} a {_brl(unit * (1 - lo))}"
            qtd = f"{float(i.get('quantidade') or 0):,.0f}".replace(",", ".") + f" {i.get('unidade') or ''}"
            add(f"| {_caixa(i.get('descricao') or '')} | {qtd} | {_brl(unit)} | {_brl(i.get('valor_total'))} |"
                + (f" {faixa} |" if com_faixa else ""))
    if amostras >= 3 and mediana is not None:
        add(f"\nEm {amostras} licitações parecidas, o desconto mediano sobre o estimado foi de **{_pct(mediana)}**. "
            "A faixa acima é esse desconto com 5 pontos para mais e para menos. Use-a como referência, "
            "nunca abaixo do seu piso de custo.")
    else:
        add(f"\nAinda há pouco histórico de desconto ({amostras} licitação(ões) comparada(s)). "
            "Não chute um desconto: monte o preço pelo custo.")
    add("\n**Como calcular o piso:** horas técnicas × custo da hora, deslocamentos e diárias"
        f"{' até ' + municipio if interior else ''}, ferramentas e calibração, peças (se incluídas), "
        "impostos do regime da PCM, reserva de risco e lucro. Abaixo do piso, não vale ganhar.")
    if valor:
        alerta = 0.75 if engenharia else 0.50
        add(f"\n**Alerta de inexequibilidade:** propostas abaixo de {_pct(alerta)} do estimado "
            f"(cerca de {_brl(float(valor) * alerta)} no total) tendem a ser questionadas e exigem comprovação de custos.")
    ref = [(r, c) for c in compras for r in (c.get("resultados") or []) if r.get("unit_homologado")]
    if ref:
        add("\n**Preços que este órgão já pagou:**\n\n| Item | Estimado | Pago | Vencedor |\n|---|---|---|---|")
        for r, c in ref[:10]:
            add(f"| {_caixa(r.get('item') or '')} | {_brl(r.get('unit_estimado'))} | {_brl(r.get('unit_homologado'))} | "
                f"{r.get('vencedor') or '—'}{' (' + r['porte'] + ')' if r.get('porte') else ''} |")

    # 4. Concorrência
    add("\n## 4. Concorrência provável")
    venc = {}
    for c in compras:
        for r in c.get("resultados") or []:
            if r.get("vencedor"):
                venc[r["vencedor"]] = venc.get(r["vencedor"], 0) + 1
    for n, q in se.get("vencedores_mais_frequentes") or []:
        venc[n] = max(venc.get(n, 0), q)
    if venc:
        for n, q in sorted(venc.items(), key=lambda x: -x[1])[:6]:
            add(f"- **{n}**: {q} item(ns) vencido(s) neste órgão ou em órgãos parecidos.")
        add("\nVeja no PNCP os contratos dessas empresas: preço, prazo e atestados mostram até onde elas vão.")
    else:
        add("Ainda não há vencedores conhecidos para este tipo de serviço. Isso pode indicar pouca concorrência.")
    if exclusivos or cota:
        add(f"\nParticipação ME/EPP: {len(exclusivos)} item(ns) exclusivo(s) e {len(cota)} com cota reservada. "
            "Se a PCM for ME/EPP, declare no sistema e tenha a certidão simplificada da Junta.")
    add("\nSe a PCM for ME/EPP, tem empate ficto: no pregão, proposta até 5% acima da melhor pode cobrir.")

    # 5. O que o edital diz
    add("\n## 5. O que o edital diz")
    if temas:
        add("Trechos encontrados automaticamente nos PDFs, por assunto. Leia o item completo no edital antes de decidir.")
        for tema, lista in temas.items():
            add(f"\n**{titulos.get(tema, tema)}**")
            for t in lista:
                add(f"> {t['texto']}  \n> _({t['arquivo']}, pág. {t['pagina']})_\n")
        faltando = [titulos[k] for k in ("prazo_atendimento", "atestado", "pecas", "visita") if k in titulos and k not in temas]
        if faltando:
            add(f"\nNão encontrei no texto: {', '.join(faltando).lower()}. Procure no edital ou pergunte ao órgão.")
    elif arqs:
        add("Os PDFs do edital foram baixados, mas não têm texto (provavelmente escaneados). Leia manualmente.")
    else:
        add("O edital ainda não foi lido. O radar baixa e lê os PDFs na próxima execução.")

    # 6. Riscos
    add("\n## 6. Riscos para conferir no termo de referência")
    riscos = []
    if "peca" in texto:
        riscos.append("**Peças:** há fornecimento de peças. Confira se existe teto, tabela de fabricante com desconto ou "
                      "se o órgão fornece. Peças sem limite podem quebrar o contrato.")
    if interior:
        riscos.append(f"**Logística:** o serviço é em {municipio}. Confira o prazo de atendimento (SLA), quem paga "
                      "passagem, barco e diárias, e se o prazo é possível. Se não for, peça esclarecimento ou impugne.")
    if "hora tecnica" in texto or "sob demanda" in texto:
        riscos.append("**Hora técnica sob demanda:** o órgão paga só o que usar. Não conte com a quantidade total; "
                      "precifique a hora para cobrir deslocamento mesmo em chamados pequenos.")
    if "instalacao" in texto or "desmontagem" in texto:
        riscos.append("**Instalação e desmontagem:** confira se exige equipe extra, transporte de equipamento ou "
                      "obra civil.")
    if any(k in texto for k in ("raio-x", "raio x", "mamogra", "tomogra", "radiolog")):
        riscos.append("**Radiologia:** veja exigências de licença sanitária, físico médico e testes de constância.")
    if "registro de preco" in texto or "srp" in texto.split():
        riscos.append("**Registro de preços:** a ata pode ser usada por outros órgãos (carona). Ganhar vale mais.")
    riscos.append("**Pagamento e multas:** confira prazo de pagamento, reajuste, garantia contratual e multas por atraso.")
    for r in riscos:
        add(f"- {r}")

    # 6. Habilitação
    add("\n## 7. Documentos que costumam ser pedidos")
    add("- Jurídica: contrato social, documentos dos sócios, cartão CNPJ com CNAE de manutenção de equipamentos.")
    add("- Fiscal e trabalhista: CND federal, FGTS, CNDT, certidões estadual e municipal, todas válidas na data da sessão.")
    add("- Econômico-financeira: balanço do último exercício (ou de abertura, para empresa de 2025) e certidão de falência.")
    add("- Técnica: atestados de capacidade técnica com os equipamentos atendidos, registro no conselho e do responsável técnico.")
    add("- Declarações: ME/EPP, menor aprendiz, cumprimento dos requisitos, inexistência de fato impeditivo.")
    add("\nNo app Licitações da PCM, a aba Documentos mostra o que está vencido e a aba Montar pacote confere o edital.")

    # 7. Próximo passo
    add("\n## 8. Próximos passos")
    add("1. Baixar o edital e o termo de referência no PNCP.")
    add("2. Conferir os trechos da seção 5 e os riscos da seção 6 e decidir se pede esclarecimento.")
    add("3. Montar a planilha de custo e definir o piso antes da sessão.")
    add("4. Separar as certidões e os atestados.")
    if lic.get("orgao"):
        add(f"5. Depois da sessão, ganhando ou não, peça ao órgão ({_nome(lic['orgao'])}) a ata e os documentos do "
            "vencedor: é o melhor material para a próxima disputa.")
    return "\n".join(md)
