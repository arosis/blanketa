## Co se mění a proč

<!-- Stručně: co pull request dělá a jaký problém řeší. Odkaz na issue: Closes #… -->

## Kontrola

- [ ] Nová funkce nebo oprava má automatický test v `tests/` (nebo je výše uvedeno, proč ho nejde napsat a jak byla změna ověřena).
- [ ] Testy prošly lokálně (`python -I -m unittest discover -s tests`, `tools/selftest.py test`).
- [ ] Změna podpisu zachovává platnost dřívějších podpisů (nebo se podpisu netýká).
- [ ] Funguje na macOS, Windows i Linuxu (nebo se týká jen jedné platformy a je to uvedeno výše).
- [ ] Texty pro uživatele jsou česky s českou typografií.
- [ ] Kód je srozumitelný z názvů a struktury, komentáře zůstaly jen podle [pravidel](https://github.com/arosis/blanketa/blob/main/CONTRIBUTING.md#čitelnost-kódu).
- [ ] Žádné skutečné formuláře klientů, certifikáty ani hesla.
