# Blanketa – kontext pro Claude

Podrobnosti jsou v [README.md](README.md) (funkce, architektura, sestavení), [CONTRIBUTING.md](CONTRIBUTING.md)
(postup změny, čitelnost kódu) a [docs/zfo-format.md](docs/zfo-format.md) (formát ZFO). Tady je jen to hlavní.

## Co to je

Desktopová aplikace pro macOS, Windows a Linux na vyplňování a elektronické podepisování formulářů 602XML (`.zfo`,
`.fo`, jinak jen Software602 Form Filler pro Windows) a PDF formulářů AcroForm. Ke čtení otevírá datové zprávy
a doručenky z datových schránek. Ověřuje podpisy podle systému, důvěryhodných seznamů EU, seznamů zrušených certifikátů
a časových razítek. Podpis z Blankety musí uznat i Form Filler.

## Architektura

- `app.py`: lokální HTTP server, jeden proces na okno (FO → HTML přes XSLT, relace formuláře, uložení, podpis, PDF).
- `zfoengine/`: port backendu zfo-editoru (CZ.NIC, LGPL) bez GTK; `js602.py` je izolovaný interpret JavaScriptu 602.
  Převzatý kód se kvůli stylu neupravuje, aby šel porovnat s originálem.
- `ui/`: stránky v HTML/JS, stejné na všech systémech; s aplikací mluví přes `ui/bridge.js`.
- Obal aplikace: macOS `macapp/main.swift` (WKWebView) a `macsign/`; Windows a Linux `desktop.py` (pywebview),
  na Windows podpis přes `winsign.ps1`.
- Podpis a ověření: `zfo_sign.py`, `zfo_verify.py`, `pdf_sign.py`, `certstore.py`, `pkcs11_helper.py`, `trustlist.py`,
  `revocation.py`, `time_stamps.py`, `xades_verify.py`, `asic_verify.py`, `isds_message.py`.
- `vendor/` (PDF.js, zdroj zfo-editoru) se nemění.

## Vývoj a testy

```bash
tools/make-test-pki.sh                              # jednou: testovací CA, pki/user.pfx (heslo test)
.venv/bin/python app.py 8602                        # vývojový server se vzorky ze samples/ a samples-pdf/
.venv/bin/python -I -m unittest discover -s tests   # testy (unittest, ne pytest)
.venv/bin/python -I tools/selftest.py test          # podpisový selftest
.venv/bin/python -I tools/fuzz.py pdf 60            # poškozené soubory
ruff check .
```

- Náhled v Chromu se liší od aplikace (WebKit); rozvržení ověřuje `tools/webkit-probe`.
- Novou závislost přidat do `deps/*.in` a spustit `tools/lock-requirements.sh` (uv). `requirements*.txt` se ručně
  neupravují.
- Verze je v souboru `VERSION`, balíčky staví GitHub Actions při značce `v*`.

## Pravidla

- Do `main` jen přes pull request, sloučení squash, schvaluje vlastník kódu. Povinné CI: Code quality, Tests
  (macOS, Windows, Linux), CodeQL.
- Větev `<číslo issue>-kratky-popis`, název pull requestu `#<číslo issue> <název issue>`, tělo podle
  `.github/pull_request_template.md` s `Closes #…`.
- Každá nová funkce a oprava má test v `tests/`, který by bez změny selhal.
- Identifikátory, komentáře a zprávy commitů anglicky; texty pro uživatele a dokumentace česky s českou typografií.
- Čitelnost podle CONTRIBUTING.md: popisné názvy bez zkratek, výchozí stav žádný komentář ani docstring, žádné
  `TODO`/`FIXME` (nedokončená práce je issue), žádný mrtvý kód.
- Změna podpisu musí zachovat platnost dřívějších podpisů.
- Bez souhlasu uživatele aplikace nic neposílá a formulář nemá přístup k síti ani k souborům. Nová síťová funkce tento
  princip dodrží a README popíše, co a kam odchází.
- Do repozitáře nepatří skutečné formuláře klientů, certifikáty ani hesla.
