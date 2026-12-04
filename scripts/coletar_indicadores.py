#!/usr/bin/env python3
"""
Radar Estratégico de Supply Chain (GHT) - coleta de indicadores do Banco Central.

Atualiza no data.json:
  - fx.usd, fx.eur (PTAX venda, ~90 dias úteis)   -> SGS 1 e 21619
  - fx.cny (yuan em reais, ~90 dias úteis)        -> PTAX dólar ÷ USD/CNY do BCE (BCB não publica PTAX do yuan)
  - fx.usd_mensal (13 meses + mês corrente)       -> SGS 3698
  - indicadores (Selic, IPCA mês, IPCA 12m, IGP-M) -> SGS 432, 433, 13522, 189
  - status de Dólar e Euro (regra: >5% em 30 dias = alerta; >2% = atenção)
Não mexe em notícias, preços de commodities nem nos demais status.

Uso:  python3 coletar_indicadores.py caminho/para/data.json
Agendar em dias úteis, antes das 8h (Agendador de Tarefas do Windows ou cron).
Requer Python 3.9+ e acesso HTTPS de saída a api.bcb.gov.br. Sem dependências externas.

Em caso de falha numa série, mantém o valor anterior e sai com código 1 (para o log/alerta).
"""
import json
import time
import sys
import urllib.request
from datetime import date, datetime, timedelta

BASE = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{}/dados"
UA = {"User-Agent": "Radar-GHT/1.0"}


def sgs(codigo, inicio=None, fim=None, ultimos=None):
    if ultimos:
        url = f"{BASE.format(codigo)}/ultimos/{ultimos}?formato=json"
    else:
        url = f"{BASE.format(codigo)}?formato=json&dataInicial={inicio:%d/%m/%Y}&dataFinal={fim:%d/%m/%Y}"
    hdr = {**UA, "Cache-Control": "no-cache", "Pragma": "no-cache"}
    ultimo_erro = None
    for tentativa in range(3):
        try:
            req = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req, timeout=30) as r:
                dados = json.load(r)
            return [[d["data"], float(d["valor"])] for d in dados]
        except Exception as e:  # 304, timeout, instabilidade do BCB
            ultimo_erro = e
            time.sleep(5 * (tentativa + 1))
    raise ultimo_erro


def bce_cny_por_usd(inicio):
    """Dólar em yuan (CNY por USD) pelas taxas de referência do BCE: (CNY/EUR) ÷ (USD/EUR)."""
    url = ("https://data-api.ecb.europa.eu/service/data/EXR/D.CNY+USD.EUR.SP00.A"
           f"?startPeriod={inicio:%Y-%m-%d}&format=csvdata&detail=dataonly")
    ultimo_erro = None
    for tentativa in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                linhas = r.read().decode("utf-8").strip().splitlines()
            cab = linhas[0].split(",")
            i_cur, i_dt, i_v = cab.index("CURRENCY"), cab.index("TIME_PERIOD"), cab.index("OBS_VALUE")
            tab = {}
            for l in linhas[1:]:
                c = l.split(",")
                if c[i_v]:
                    tab.setdefault(c[i_dt], {})[c[i_cur]] = float(c[i_v])
            return {dt: v["CNY"] / v["USD"] for dt, v in tab.items() if "CNY" in v and "USD" in v}
        except Exception as e:
            ultimo_erro = e
            time.sleep(5 * (tentativa + 1))
    raise ultimo_erro


def br(v, casas=2):
    return f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def var_30d(serie):
    """Variação % do último valor contra o valor de ~30 dias corridos antes."""
    ult_data = datetime.strptime(serie[-1][0], "%d/%m/%Y")
    alvo = ult_data - timedelta(days=30)
    base = serie[0]
    for d, v in serie:
        if datetime.strptime(d, "%d/%m/%Y") <= alvo:
            base = [d, v]
    return (serie[-1][1] / base[1] - 1) * 100, base[0]


def nivel(var):
    if var > 5:
        return "alerta", "Alerta"
    if var > 2:
        return "atencao", "Atenção"
    return "normal", "Normal"


def main(caminho):
    with open(caminho, encoding="utf-8") as f:
        d = json.load(f)
    hoje = date.today()
    falhas = []

    # Câmbio diário
    for chave, cod in (("usd", 1), ("eur", 21619)):
        try:
            s = sgs(cod, hoje - timedelta(days=130), hoje)
            d["fx"][chave] = s[-90:]
        except Exception as e:  # mantém o anterior
            falhas.append(f"SGS {cod}: {e}")

    # Yuan em reais: PTAX venda do dólar ÷ dólar em yuan (BCE, mesma data ou a anterior mais próxima)
    try:
        cross = bce_cny_por_usd(hoje - timedelta(days=140))
        datas = sorted(cross)
        cny = []
        for dt, v in d["fx"]["usd"]:
            iso = f"{dt[6:]}-{dt[3:5]}-{dt[:2]}"
            ant = [x for x in datas if x <= iso]
            if ant:
                cny.append([dt, round(v / cross[ant[-1]], 4)])
        if cny:
            d["fx"]["cny"] = cny
    except Exception as e:
        falhas.append(f"BCE CNY: {e}")

    # Média mensal do dólar + mês corrente
    try:
        m = sgs(3698, ultimos=13)
        mensal = [[x[0][3:], round(x[1], 4)] for x in m]
        mes = hoje.strftime("%m/%Y")
        do_mes = [v for dt, v in d["fx"]["usd"] if dt[3:] == mes]
        if do_mes and mensal[-1][0] != mes:
            mensal.append([mes + "*", round(sum(do_mes) / len(do_mes), 4)])
        d["fx"]["usd_mensal"] = mensal
    except Exception as e:
        falhas.append(f"SGS 3698: {e}")

    # Indicadores
    mapa = {
        "Selic (meta)": (432, lambda v: f"{br(v)}% a.a."),
        "IPCA 12 meses": (13522, lambda v: f"{br(v)}%"),
        "IPCA mês": (433, lambda v: f"{br(v)}%"),
        "IGP-M mês": (189, lambda v: f"{br(v)}%"),
    }
    for ind in d.get("indicadores", []):
        if ind["nome"] in mapa:
            cod, fmt = mapa[ind["nome"]]
            try:
                dt, v = sgs(cod, ultimos=1)[-1]
                ind["valor"] = fmt(v)
                if cod != 432:  # Selic: referência é a reunião do Copom, mantida manualmente
                    ind["ref"] = dt[3:]
            except Exception as e:
                falhas.append(f"SGS {cod}: {e}")

    # Status de câmbio
    for st in d.get("status", []):
        chave = "usd" if st["cat"].startswith("Dólar") else "eur" if st["cat"].startswith("Euro") else None
        if not chave:
            continue
        s = d["fx"][chave]
        var, desde = var_30d(s)
        st["valor"] = f"R$ {br(s[-1][1], 4)}"
        st["nivel"], st["rotulo"] = nivel(var)
        st["nota"] = f"{'+' if var > 0 else ''}{br(var, 1)}% em 30 dias (desde {desde[:5]})"
        st["data"] = s[-1][0]

    d["atualizado"] = datetime.now().astimezone().isoformat(timespec="seconds")
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))

    if falhas:
        print("Avisos (mantido o valor anterior):", *falhas, sep="\n  ")
        # Só interrompe se o câmbio diário falhou; indicadores mensais podem esperar o próximo dia.
        if any(f.startswith(("SGS 1:", "SGS 21619:")) for f in falhas):
            sys.exit(1)
    print("Indicadores atualizados.")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data.json")
