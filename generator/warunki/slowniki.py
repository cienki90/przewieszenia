"""Słowniki z Excela: operatorzy i rejony energetyczne (dane/slowniki.xlsx).

Arkusz "Operatorzy" - kolumny odpowiadają polom pisma (patrz KOLUMNY_OPERATORA).
Arkusz "Rejony"     - Nazwa (do pisma), Nazwa skrócona (do zestawień Excel),
                      Gminy (lista gmin rozdzielona średnikami), Gminy częściowo (gminy
                      obsługiwane przez rejon tylko w części), pozostałe dowolne.
Pierwszy wiersz każdego arkusza to nagłówki. Kolumny można dopisywać.
"""
from __future__ import annotations

import re
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

ARKUSZ_OPERATORZY = "Operatorzy"
ARKUSZ_REJONY = "Rejony"

KOLUMNY_OPERATORA = ["Nazwa", "Numer Umowy Ramowej", "Pełna nazwa", "Adres (siedziba)",
                     "Kod pocztowy", "NIP", "Regon", "Numer wpisu do RPT",
                     "Dane kontaktowe"]
KOLUMNY_REJONU = ["Nazwa", "Nazwa skrócona", "Gminy", "Gminy częściowo", "Uwagi"]

# Rejony Oddziału Warszawa wg https://pgedystrybucja.pl/kontakt/dane-teleadresowe (stan 2026-11-29):
# (nazwa, skrót, gminy i miasta obsługiwane w całości, gminy obsługiwane częściowo, uwagi)
REJONY_PGE_WARSZAWA = [
    ("Mińsk Mazowiecki", "Mińsk Mazowiecki",
     "Cegłów; Dobre; Grębków; Jakubów; Kałuszyn; Latowicz; Mińsk Mazowiecki; Mrozy; Poświętne; "
     "Siennica; Stanisławów; Strachówka; Sulejówek; Borowie; Garwolin; Górzno; Kłoczew; Łaskarzew; "
     "Maciejowice; Miastków Kościelny; Parysów; Sobolew; Trojanów; Wilga; Żelechów",
     "Dębe Wielkie; Jadów; Korytnica; Wierzbno; Wodynie; Pilawa; Wola Mysłowska", ""),
    ("Otwock", "Otwock",
     "Celestynów; Kołbiel; Sobienie-Jeziory; Wiązowna; Karczew; Józefów; Otwock; Sulejówek; Halinów",
     "Dębe Wielkie; Pilawa; Osieck; Zielonka",
     "Także dzielnice Warszawy: Wesoła, Wawer"),
    ("Legionowo", "Legionowo",
     "Czosnów; Jabłonna; Leoncin; Nieporęt; Pomiechówek; Serock; Wieliszew; Zakroczym; Radzymin; "
     "Wołomin; Legionowo; Łomianki; Nowy Dwór Mazowiecki; Kobyłka; Marki; Ząbki; Zielonka", "", ""),
    ("Pruszków", "Pruszków",
     "Błonie; Brwinów; Grodzisk Mazowiecki; Izabelin; Kampinos; Leszno; Michałowice; "
     "Ożarów Mazowiecki; Sochaczew; Stare Babice; Milanówek; Piastów; Pruszków; Podkowa Leśna",
     "Brochów; Leoncin", ""),
    ("Jeziorna", "Jeziorna",
     "Góra Kalwaria; Konstancin-Jeziorna; Lesznowola; Nadarzyn; Piaseczno; Prażmów; Raszyn; Tarczyn",
     "", ""),
    ("Ostrołęka", "Ostrołęka",
     "Czerwin; Goworowo; Kadzidło; Lelis; Łyse; Młynarze; Myszyniec; Olszewo-Borki; Rozogi; Różan; "
     "Rzekuń; Rzewnie; Troszyn; Chorzele; Czerwonka; Jednorożec; Krasnosielc; Krzynowłoga Mała; "
     "Płoniawy-Bramura; Przasnysz; Sypniewo; Szelków; Baranowo; Czarnia; Ostrołęka; Maków Mazowiecki",
     "Dzierzgowo; Karniewo; Wąsewo; Zbójna", ""),
    ("Siedlce", "Siedlce",
     "Domanice; Korczew; Kotuń; Mokobody; Mordy; Paprotnia; Przesmyki; Siedlce; Skórzec; Suchożebry; "
     "Wiśniew; Wodynie; Zbuczyn; Adamów; Krzywda; Łuków; Serokomla; Stanin; Stoczek Łukowski; "
     "Trzebieszów; Wojcieszków",
     "Bielany; Repki; Wola Mysłowska", ""),
    ("Wyszków", "Wyszków",
     "Bielany; Brańszczyk; Brok; Ceranów; Dąbrówka; Długosiodło; Jabłonna Lacka; Klembów; Korytnica; "
     "Kosów Lacki; Liw; Łochów; Małkinia Górna; Miedzna; Obryte; Ostrów Mazowiecka; Rząśnik; Repki; "
     "Sabnie; Sadowne; Somianka; Sokołów Podlaski; Stary Lubotyń; Stoczek; Sterdyń; Jadów; Tłuszcz; "
     "Wąsewo; Węgrów; Wyszków; Zabrodzie; Zatory",
     "Pułtusk; Pokrzywnica; Mokobody; Strachówka; Wierzbno; Radzymin; Wołomin; Grębków; Andrzejewo; "
     "Szumowo; Zaręby Kościelne; Czerwin; Poświętne", ""),
]


def wczytaj_liste(plik: Path, arkusz: str) -> list[dict[str, str]]:
    wb = load_workbook(plik, read_only=True, data_only=True)
    if arkusz not in wb.sheetnames:
        raise ValueError(f"Brak arkusza '{arkusz}' w pliku {plik}")
    wiersze = list(wb[arkusz].iter_rows(values_only=True))
    wb.close()
    if not wiersze:
        return []
    naglowki = [str(n).strip() if n is not None else f"Kol{i}" for i, n in enumerate(wiersze[0])]
    wynik = []
    for w in wiersze[1:]:
        if not any(v not in (None, "") for v in w):
            continue
        wynik.append({n: ("" if v is None else str(v).strip()) for n, v in zip(naglowki, w)})
    return wynik


def wybierz(lista: list[dict[str, str]], tytul: str, domyslny: int | None = None
            ) -> dict[str, str] | None:
    """Wybór pozycji z listy w konsoli (docelowo: lista rozwijana w GUI)."""
    if not lista:
        print(f"Lista '{tytul}' jest pusta - uzupełnij plik słowników.")
        return None
    print(f"\n{tytul}:")
    for i, poz in enumerate(lista, start=1):
        print(f"  {i:>3}. {poz.get('Nazwa', '')}")
    podp = f" (Enter = {domyslny})" if domyslny else " (Enter = pomiń)"
    while True:
        odp = input(f"Wybierz numer 1-{len(lista)}{podp}: ").strip()
        if not odp:
            return lista[domyslny - 1] if domyslny else None
        if odp.isdigit() and 1 <= int(odp) <= len(lista):
            return lista[int(odp) - 1]
        print("Nieprawidłowy wybór.")


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[-–—]", " ", t.strip().casefold())).strip()


def _bez_dopisku(t: str) -> str:
    """„Otwock (miasto)” -> „otwock” (ULDK dopisuje rodzaj gminy)."""
    return _norm(re.sub(r"\(.*?\)", " ", t))


def _lista(tekst: str) -> list[str]:
    return [x.strip() for x in re.split(r"[;,\n]", tekst or "") if x.strip()]


def rejon_dla_gminy(rejony: list[dict[str, str]], gmina: str | None
                    ) -> dict[str, str] | None:
    """Rejon energetyczny dla gminy (z ULDK, np. „Otwock (miasto)”, „Sobienie-Jeziory”).
    Kolejność: dokładny wpis w kolumnie 'Gminy', ten sam bez dopisku w nawiasie, a na końcu
    kolumna 'Gminy częściowo' - tylko gdy częściowo obsługuje ją jeden rejon (przy kilku nie
    zgadujemy: gmina dostaje rejon domyślny i trafia na listę do sprawdzenia)."""
    if not gmina:
        return None
    for klucz in (_norm, _bez_dopisku):
        g = klucz(gmina)
        for r in rejony:
            if g in {klucz(x) for x in _lista(r.get("Gminy", ""))}:
                return r
    g = _bez_dopisku(gmina)
    czesciowo = [r for r in rejony
                 if g in {_bez_dopisku(x) for x in _lista(r.get("Gminy częściowo", ""))}]
    return czesciowo[0] if len(czesciowo) == 1 else None


def uzupelnij_rejony(plik: Path) -> list[str]:
    """Dopisuje do arkusza 'Rejony' rejony Oddziału Warszawa i ich gminy (REJONY_PGE_WARSZAWA).
    Nic nie usuwa: istniejące wiersze (po nazwie rejonu) zachowują nazwę, skrót i własne gminy -
    dochodzą tylko brakujące gminy; brakujące rejony są dopisywane na końcu. Zwraca opis zmian."""
    wb = load_workbook(plik)
    ws = wb[ARKUSZ_REJONY]
    nagl = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    for k in KOLUMNY_REJONU:
        if k not in nagl:
            nagl.append(k)
            c = ws.cell(1, len(nagl), k)
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="DDEBF7")
            ws.column_dimensions[c.column_letter].width = 30
    kol = {n: i + 1 for i, n in enumerate(nagl) if n}

    def klucz_rejonu(nazwa: str) -> str:
        return _norm(re.sub(r"^\s*rejon\s+energetyczny\s*", "", nazwa or "", flags=re.I))

    wiersze = {klucz_rejonu(str(ws.cell(r, kol["Nazwa"]).value or "")): r
               for r in range(2, ws.max_row + 1) if ws.cell(r, kol["Nazwa"]).value}
    zmiany = []
    for nazwa, skrot, gminy, czesciowo, uwagi in REJONY_PGE_WARSZAWA:
        r = wiersze.get(klucz_rejonu(nazwa))
        if r is None:
            r = max(wiersze.values(), default=1) + 1
            wiersze[klucz_rejonu(nazwa)] = r
            ws.cell(r, kol["Nazwa"], f"Rejon Energetyczny {nazwa}")
            ws.cell(r, kol["Nazwa skrócona"], skrot)
            zmiany.append(f"dodano rejon {nazwa}")
        for kolumna, nowe in (("Gminy", gminy), ("Gminy częściowo", czesciowo), ("Uwagi", uwagi)):
            stare = _lista(str(ws.cell(r, kol[kolumna]).value or ""))
            if kolumna == "Uwagi":
                if nowe and not stare:
                    ws.cell(r, kol[kolumna], nowe)
                continue
            znane = {_norm(x) for x in stare}
            dopisane = [x for x in _lista(nowe) if _norm(x) not in znane]
            if dopisane:
                ws.cell(r, kol[kolumna], "; ".join(stare + dopisane))
                zmiany.append(f"{nazwa}: +{len(dopisane)} ({kolumna.lower()})")
    wb.save(plik)
    return zmiany


def utworz_szablon(plik: Path) -> None:
    """Tworzy plik słowników z przykładowymi wpisami (na podstawie pisma)."""
    plik.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = ARKUSZ_OPERATORZY
    ws.append(KOLUMNY_OPERATORA)
    ws.append(["InterWan", "1441OW2018", "InterWan Sp z.o.o.", "ul. Lazurowa 1",
               "05-331 Dębę Wielkie", "8222349374", "361015909", "5522",
               "Marcin Macko tel. 502 761 590 marcin.macko@mmui.pl"])
    ws2 = wb.create_sheet(ARKUSZ_REJONY)
    ws2.append(KOLUMNY_REJONU)
    for nazwa, skrot, gminy, czesciowo, uwagi in REJONY_PGE_WARSZAWA:
        ws2.append([f"Rejon Energetyczny {nazwa}", skrot, gminy, czesciowo, uwagi])
    for arkusz in wb.worksheets:
        for c in arkusz[1]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="DDEBF7")
        for kol in arkusz.columns:
            arkusz.column_dimensions[kol[0].column_letter].width = 30
        arkusz.freeze_panes = "A2"
    wb.save(plik)


def nazwa_skrocona(rejon: dict[str, str] | None) -> str | None:
    if not rejon:
        return None
    return rejon.get("Nazwa skrócona") or rejon.get("Nazwa")


def zapisz_operatora(plik: Path, wpis: dict[str, str]) -> str:
    """Dopisuje operatora do arkusza 'Operatorzy' albo aktualizuje wiersz z tym samym NIP.
    Brakujące kolumny są dopisywane na końcu nagłówka. Zwraca 'dodano' / 'zaktualizowano'."""
    wb = load_workbook(plik)
    ws = wb[ARKUSZ_OPERATORZY]
    nagl = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    for k in wpis:
        if k.startswith("_") or k in nagl:
            continue
        nagl.append(k)
        c = ws.cell(1, len(nagl), k)
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDEBF7")
        ws.column_dimensions[c.column_letter].width = 30
    kol = {n: i + 1 for i, n in enumerate(nagl) if n}
    nip = re.sub(r"\D", "", wpis.get("NIP", ""))
    wiersz, stan = None, "dodano"
    if nip and "NIP" in kol:
        for r in range(2, ws.max_row + 1):
            if re.sub(r"\D", "", str(ws.cell(r, kol["NIP"]).value or "")) == nip:
                wiersz, stan = r, "zaktualizowano"
                break
    if wiersz is None:
        wiersz = ws.max_row + 1
        while wiersz > 2 and not any(ws.cell(wiersz - 1, k).value for k in kol.values()):
            wiersz -= 1
    for k, v in wpis.items():
        if k in kol and (v or stan == "dodano"):
            ws.cell(wiersz, kol[k], v)
    wb.save(plik)
    return stan
