# Portfólió Terminál

Saját portfólió-követő: titkosított webes dashboard (GitHub Pages) és
professzionális **napi piaci összefoglaló email** grafikonokkal és hírekkel.

## Mit tartalmaz a napi email?

- **Piaci összefoglaló táblázat** – S&P 500, Nasdaq, Dow Jones, Euro Stoxx 50,
  BUX (utolsó érték, 1 nap / 1 hét / év eleje óta változás)
- **Devizák és nyersanyagok** – EUR/HUF, USD/HUF, EUR/USD, arany, WTI olaj,
  és egy sorban a Bitcoin (nem ez a fókusz)
- **Portfólió** – összérték, napi változás, legnagyobb mozgók, súlyok, P&L
- **Grafikonok az emailben** (PNG, beágyazva):
  1. Portfólió vs. S&P 500 – 6 hónap, 100-ra normalizálva
  2. Allokáció fánkdiagram
  3. Fő indexek – 1 hónap, 100-ra normalizálva
- **A nap fontos hírei** – CNBC, MarketWatch, Federal Reserve, EKB és
  Investing.com RSS-forrásokból, kulcsszavak alapján rangsorolva
  (Fed/EKB/MNB, infláció, kamatok, gyorsjelentések, forint…). Legfeljebb
  1 kriptós hír kerülhet be.
- **Mai napra figyelj** – közelgő gyorsjelentések a portfólió papírjaira

Az email hétköznaponként reggel ~06:15-kor (budapesti idő) érkezik.
A GitHub cron UTC-ben működik, ezért nyáron (CEST) az érkezés 07:15-re
csúszik – ha ez zavar, a `.github/workflows/daily-email.yml` cronját írd
át `15 4 * * 1-5`-re.

## Beállítás – GitHub Secrets

A napi emailhez ezeket a titkokat kell felvenni a repóban:
**Settings → Secrets and variables → Actions → New repository secret**

| Secret neve     | Érték                                                                 |
|-----------------|-----------------------------------------------------------------------|
| `SMTP_HOST`     | pl. `smtp.gmail.com`                                                  |
| `SMTP_PORT`     | `587` (elhagyható, ez az alapértelmezés)                              |
| `SMTP_USER`     | a küldő email-cím                                                     |
| `SMTP_PASSWORD` | Gmail esetén **alkalmazásjelszó** (App Password), NEM a rendes jelszó |
| `EMAIL_TO`      | a címzett email-címe                                                  |
| `EMAIL_FROM`    | opcionális feladó cím (alap: `SMTP_USER`)                             |
| `PORTFOLIO_CSV` | a portfólió CSV tartalma (már be van állítva a dashboardhoz)          |
| `PAGE_PASSWORD` | a webes dashboard jelszava (már be van állítva)                       |

Opcionálisan a **Variables** fülön: `BASE_CCY` – bázisdeviza, alapértelmezés
`HUF` (a portfólió értéke ebben jelenik meg az emailben).

> ⚠️ A jelszót / alkalmazásjelszót **soha ne oszd meg chatben vagy
> commitban** – csak GitHub Secretként add meg. Gmail alkalmazásjelszó:
> Google-fiók → Biztonság → Kétlépcsős azonosítás → Alkalmazásjelszavak.

## Kézi futtatás

GitHubon: **Actions → Napi email → Run workflow** – azonnal küld egy emailt,
nem kell megvárni a reggeli időzítést.

Helyben teszteléshez (nem küld emailt, fájlokat ír az `out/` mappába):

```bash
pip install -r requirements.txt
python daily_email.py --demo --dry-run   # szintetikus adatokkal
python daily_email.py --dry-run          # valós adatokkal, küldés nélkül
```

## Fájlok

- `daily_email.py` – a napi email generátora és küldője (önálló, nem függ a
  dashboard kódjától; árfolyam-letöltés újrapróbálkozással)
- `.github/workflows/daily-email.yml` – hétköznap reggeli időzítés
- `terminal_dashboard.py` + `portfolio_dashboard.py` – a webes dashboard
- `.github/workflows/update.yml` – a dashboard frissítése GitHub Pages-re
  (generálás 3 próbálkozással, átmeneti Yahoo-hibák ellen)

## Adatvédelem

A pozíciók a `PORTFOLIO_CSV` Secretben vannak, a workflow naplójába nem
kerülnek ki értékek – a portfólióadatok csak az emailben és a jelszóval
titkosított dashboardon láthatók.

*Nem pénzügyi tanács. Az adatok tájékoztató jellegűek.*
