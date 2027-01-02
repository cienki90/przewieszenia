#!/usr/bin/env python3
"""Generator rysunków przewieszeń (zwisów) linii nN z projektowanym światłowodem.

Użycie:
    python przewieszenia.py "przyklady/przewieszenia plan.dxf" -o "przewieszenia wynik.dxf"
            [--baza "przewieszenia baza.dxf"] [--opisy opisy.csv]

1. Z planu odczytywane są okręgi z warstwy _PRZEWIESZENIA - każdy okrąg wskazuje przęsło.
2. Dla przęsła ustalane są: słupy (numery z warstwy _numery, typy z opisów "słup nN"),
   rozpiętość (długość trasy !TELE), obwód i stacja (opisy "obw. nr" i "STACJA TRAFO").
3. Wysokości zawieszenia i zwisy pobierane są z bazy gotowych rysunków.
4. Plik CSV z opisami (miejscowość, ulica, stacja, obwód, ...) jest tworzony/uzupełniany
   automatycznie - można go edytować i uruchomić program ponownie.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys

try:  # uruchomienie jako część pakietu: python -m generator.pipeline / okno
    from . import kontrola as kontrola_mod
    from . import plan as plan_mod
    from . import rysunek as rysunek_mod
    from . import zestawienie as zestawienie_mod
    from .baza import Baza
    from .geokod import Geokoder, skroc_ulice
    from .plan import Plan
    from .rysunek import SKALA_X, Dane, obwiednia, zbuduj
    from .zapis import Wyjscie
except ImportError:  # uruchomienie bezpośrednie: python generator/przewieszenia.py
    import os as _os
    import sys as _sys
    _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
    import kontrola as kontrola_mod
    import plan as plan_mod
    import rysunek as rysunek_mod
    import zestawienie as zestawienie_mod
    from baza import Baza
    from geokod import Geokoder, skroc_ulice
    from plan import Plan
    from rysunek import SKALA_X, Dane, obwiednia, zbuduj
    from zapis import Wyjscie

POLA = ["nr", "x", "y", "slup_l", "typ_l", "slup_p", "typ_p", "rozpietosc",
        "stacja", "obwod", "stacja2", "obwod2", "miejscowosc", "ulica"]

# Pola odczytywane WYŁĄCZNIE z rysunku - CSV ich nie nadpisuje (poprawka rysunku zawsze
# ma pierwszeństwo). To dane geometryczne/techniczne: numery i typy słupów oraz rozpiętość.
POLA_Z_RYSUNKU = ("slup_l", "typ_l", "slup_p", "typ_p", "rozpietosc")
# Pola, które użytkownik może ręcznie poprawić w CSV (opisowe + ewentualna korekta stacji/obwodu).
POLA_Z_CSV = ("stacja", "obwod", "stacja2", "obwod2", "miejscowosc", "ulica")
TOL_WT = 5.0        # [m] słup z tabeli WT = słup przęsła, gdy leży nie dalej (jak w kontroli zakresu WT)


def _norm_stacja(st):
    """'ST 05-0507' / '05-0507' -> '05-0507' (do porównań)."""
    s = (st or "").strip()
    if s.upper().startswith("ST "):
        s = s[3:].strip()
    return s


def _klucz_stacji(st):
    """Klucz sortowania stacji po numerze (numerycznie). Stacje bez numeru / „ST ?” na końcu.

    '05-0497' -> (0, 5, 497), '05-0498' -> (0, 5, 498); nierozpoznane -> (1, ...) na końcu."""
    import re as _re
    n = _norm_stacja(st)
    if not n or "?" in n:
        return (2, n or "")
    liczby = tuple(int(x) for x in _re.findall(r"\d+", n))
    return (0, liczby) if liczby else (1, n.lower())


def _stacja_slupa(mapa, x, y, tol=2.0):
    """Numer stacji dla słupa o współrzędnych (x, y) wg mapy z zestawienia (najbliższy)."""
    import math
    best = None
    for mx, my, _nr, st in mapa:
        d = math.hypot(mx - x, my - y)
        if d <= tol and (best is None or d < best[0]):
            best = (d, st)
    return best[1] if best else None


def zweryfikuj_stacje(lista, mapa, ostrzezenia):
    """Po numeracji: sprawdź (posiłkując się zestawieniem) stację dopisaną do każdego
    przewieszenia i popraw, jeśli słupy należą wg zestawienia do innej stacji.

    Reguła: jeśli oba słupy przęsła należą (wg zestawienia) do TEJ SAMEJ stacji,
    jest ona autorytatywna - nadpisuje stację ustaloną z opisów/odległości, a także
    uzupełnia brak ('ST ?'). Gdy słupy wskazują dwie różne stacje (przęsło na granicy),
    nie zmieniamy nic, tylko sygnalizujemy do sprawdzenia."""
    if not mapa:
        return 0
    poprawione = 0
    for z in lista:
        st_l = _stacja_slupa(mapa, z.slup_l.x, z.slup_l.y)
        st_p = _stacja_slupa(mapa, z.slup_p.x, z.slup_p.y)
        # „nieznana” / „obszar_N” to nazwy zastępcze zestawienia (rysunek bez stacji) - nie stacje
        kandydaci = {s for s in (st_l, st_p) if s and s.lower() != "nieznana" and not s.lower().startswith("obszar_")}
        if not kandydaci:
            continue
        obecna = _norm_stacja(z.obwody[0][0]) if z.obwody else ""
        if len(kandydaci) == 1:
            wlasciwa = next(iter(kandydaci))
            # zapamiętaj autorytatywną stację - ma pierwszeństwo także nad starym plikiem CSV
            z.stacja_pewna = wlasciwa
            if obecna != wlasciwa:
                # popraw stację we wszystkich wpisach obwodu tego przewieszenia
                nowe = []
                for st, ob in (z.obwody or [("", "")]):
                    nowe.append(("ST " + wlasciwa, ob))
                stara = z.obwody[0][0] if z.obwody else "(brak)"
                z.obwody = nowe
                poprawione += 1
                ostrzezenia.append(
                    f"Przewieszenie {z.nr}: stacja poprawiona z „{stara}” na „ST {wlasciwa}” "
                    f"(wg zestawienia oba słupy nr {z.slup_l.numer} i {z.slup_p.numer} należą do tej stacji)")
        else:
            # słupy w dwóch różnych stacjach - przęsło międzystacyjne
            if obecna not in kandydaci:
                ostrzezenia.append(
                    f"Przewieszenie {z.nr}: słupy należą do różnych stacji {sorted(kandydaci)} "
                    f"(na rysunku „{z.obwody[0][0] if z.obwody else '-'}”) - sprawdź przypisanie stacji")
    return poprawione


def wczytaj_opisy(path):
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    return {(round(float(r["x"].replace(",", ".")), 2), round(float(r["y"].replace(",", ".")), 2)): r
            for r in rows if r.get("x") and r.get("y")}


def zapisz_opisy(path, wiersze):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=POLA, delimiter=";")
        w.writeheader()
        w.writerows(wiersze)


def plik_stacji_arkuszy(wynik: str) -> str:
    """Plik obok rysunku przewieszeń z przypisaniem arkuszy do stacji („… .stacje.json”) - na
    rysunku tego nie da się odczytać (teksty czcionką kreskową), a FINAŁ składa PDF per stacja."""
    return os.path.splitext(wynik)[0] + ".stacje.json"


def zapisz_stacje_arkuszy(wynik: str, stacje_arkuszy: dict) -> None:
    import json
    try:
        with open(plik_stacji_arkuszy(wynik), "w", encoding="utf-8") as f:
            json.dump({"arkusze": {k: list(dict.fromkeys(v)) for k, v in stacje_arkuszy.items()}}, f,
                      ensure_ascii=False, indent=1)
    except OSError as ex:
        print(f"Uwaga: nie zapisano przypisania arkuszy do stacji ({ex}).", file=sys.stderr)


def main(argv=None):
    for strumien in (sys.stdout, sys.stderr):  # konsola Windows (cp1252/cp852) - polskie znaki
        try:
            strumien.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    try:
        from . import zasoby
    except ImportError:
        import zasoby
    ap = argparse.ArgumentParser(description="Generator rysunków przewieszeń (zwisów) z pliku planu DXF.")
    ap.add_argument("plan", help="plik DXF planu z okręgami na warstwie _PRZEWIESZENIA")
    ap.add_argument("-o", "--wynik", default=None, help="plik wynikowy DXF")
    ap.add_argument("--baza", default=zasoby.baza_dxf() or zasoby.BAZA,
                    help="plik DXF bazy (gotowe rysunki) - parametry zwisów oraz szablon DXF")
    ap.add_argument("--arkusze", default=zasoby.arkusze_dxf() or zasoby.ARKUSZE,
                    help="plik DXF z przygotowanymi arkuszami (układ, drukarka) - szablon wyniku")
    ap.add_argument("--zostaw-puste-arkusze", action="store_true",
                    help="nie usuwaj arkuszy, na których nie ma przewieszeń")
    ap.add_argument("--opisy", default=None,
                    help="plik CSV z opisami (domyślnie <plan>_opisy.csv); tworzony gdy nie istnieje")
    ap.add_argument("--warstwa", default=plan_mod.WARSTWA_PRZEWIESZEN, help="warstwa z okręgami")
    ap.add_argument("--warstwa-trasy", default=plan_mod.WARSTWA_TRASY, help="warstwa trasy światłowodu")
    ap.add_argument("--obrot-od", type=float, default=45.0,
                    help="przęsła dłuższe niż ta wartość [m] rysowane są pionowo (obrót 90°); 0 = tylko gdy "
                         "rysunek nie mieści się poziomo w arkuszu")
    ap.add_argument("--adresy", default="uug,osm",
                    help="źródła nazw miejscowości/ulic z internetu: uug (GUGiK), osm (OpenStreetMap); "
                         "'brak' = bez internetu (domyślnie uug,osm)")
    ap.add_argument("--wt", default=None,
                    help="plik warunków technicznych (.xlsx/.xls) - miejscowość i ulica słupów przęsła "
                         "z tabeli WT (pierwszeństwo przed internetem i plikiem opisów CSV)")
    ap.add_argument("--odswiez-adresy", action="store_true",
                    help="pobierz miejscowości i ulice ponownie dla wszystkich przewieszeń (nadpisuje CSV)")
    ap.add_argument("--nazwy", default=None,
                    help="CSV „numer;miejscowość” z ręcznymi poprawkami nazw stacji - uzupełnia miejscowość, "
                         "gdy geokodowanie jej nie ustaliło")
    ap.add_argument("--kontrola", default=None,
                    help="plik kontrolny: kopia planu z numerami przewieszeń w miejscach zaznaczeń "
                         "(domyślnie <plan> - kontrola.dxf)")
    ap.add_argument("--bez-kontroli", action="store_true",
                    help="nie twórz kopii planu z numerami przewieszeń")
    ap.add_argument("--bez-kontroli-stacji", action="store_true",
                    help="nie sprawdzaj po numeracji stacji trafo na podstawie zestawienia")
    ap.add_argument("--bez-ramki", action="store_true",
                    help="nie rysuj ramki okalającej rzutnię na arkuszach wynikowych")
    ap.add_argument("--plan-oryginalny", default=None,
                    help="oryginalny plik planu (np. DWG zamieniony na tymczasowy DXF) - obok niego są "
                         "<plan>_opisy.csv i <plan>_adresy.json")
    a = ap.parse_args(argv)

    obok = os.path.splitext(a.plan_oryginalny or a.plan)[0]     # pliki pomocnicze obok ORYGINALNEGO planu
    wynik = a.wynik or os.path.splitext(a.plan)[0] + " wynik.dxf"
    opisy_path = a.opisy or obok + "_opisy.csv"
    kontrola_path = a.kontrola or os.path.splitext(a.plan)[0] + " - kontrola.dxf"
    plan_mod.WARSTWA_PRZEWIESZEN = a.warstwa
    plan_mod.WARSTWA_TRASY = a.warstwa_trasy

    P = Plan(a.plan)
    lista = P.przewieszenia()
    if not lista:
        print(f"Brak zaznaczeń przewieszeń (okręgów lub kresek) na warstwie {a.warstwa} w pliku {a.plan}",
              file=sys.stderr)
        for o in P.ostrzezenia:
            print("Uwaga:", o, file=sys.stderr)
        return 1

    # kontrola stacji: po numeracji sprawdź przypisanie stacji trafo, posiłkując się zestawieniem
    if not a.bez_kontroli_stacji:
        try:
            mapa = zestawienie_mod.mapa_stacji_slupow(a.plan)
            n_popr = zweryfikuj_stacje(lista, mapa, P.ostrzezenia)
            if n_popr:
                print(f"Kontrola stacji: poprawiono {n_popr} przypisań stacji trafo (wg zestawienia).")
        except Exception as ex:  # noqa: BLE001 - kontrola jest dodatkiem, nie przerywaj generowania
            print(f"Uwaga: kontrola stacji nie powiodła się ({ex}) - użyto stacji z analizy planu.",
                  file=sys.stderr)

    B = Baza(a.baza if os.path.exists(a.baza) else None)
    if not B.rysunki:
        print("Uwaga: brak bazy - użyto domyślnych reguł zwisów.", file=sys.stderr)
    opisy = wczytaj_opisy(opisy_path)

    G = None
    if a.adresy.strip().lower() not in ("", "brak", "nie", "0"):
        # wspólna pamięć adresów programu + dawny plik pamięci obok planu (tylko odczyt)
        G = Geokoder(zrodla=a.adresy.lower().split(","),
                     dodatkowe_pamieci=[obok + "_adresy.json"])
    # miejscowość i ulica z warunków technicznych: słup WT w miejscu słupa przęsła (do TOL_WT m)
    adres_wt = None
    if a.wt:
        try:
            from . import wt as wt_mod
        except ImportError:          # bezpośrednie uruchomienie skryptu
            import wt as wt_mod
        slupy_wt = [s for s in wt_mod.wczytaj_wt(a.wt) if s.miejscowosc]
        if not slupy_wt:
            print(f"Uwaga: tabela WT {os.path.basename(a.wt)} nie ma miejscowości - nazwy z internetu.",
                  file=sys.stderr)
        else:
            najblizszy_wt = wt_mod._szukacz(slupy_wt, TOL_WT)

            def adres_wt(z):
                """(miejscowość, ulica) ze słupa WT przy lewym albo prawym słupie przęsła; None = brak."""
                for s in (z.slup_l, z.slup_p):
                    w = najblizszy_wt((s.x, s.y))
                    if w is not None:
                        return w.miejscowosc.strip(), skroc_ulice(w.ulica)
                return None
    n_wt = 0
    zmienione_wt = []
    # ręczne poprawki nazw miejscowości stacji - uzupełniają miejscowość, gdy geokodowanie jej nie dało
    nazwy_stacji = {}
    if a.nazwy:
        try:
            from . import nazwy as nazwy_mod
        except ImportError:          # bezpośrednie uruchomienie skryptu
            import nazwy as nazwy_mod
        nazwy_stacji = nazwy_mod.wczytaj(a.nazwy)

    szablon = a.arkusze if os.path.exists(a.arkusze) else a.baza
    W = Wyjscie(szablon)
    W.ramka = not a.bez_ramki        # ramka okalająca rzutnię na każdym arkuszu (domyślnie tak)
    # warstwa numerów kontroli - widoczna w CAD, bez wydruku
    W.warstwa(rysunek_mod.WARSTWA_KONTROLI, rysunek_mod.KOLOR_KONTROLI, drukuj=False)
    if W.arkusze:
        a0 = W.arkusze[0]
        SZER, WYS = a0["W"], a0["H"]
    else:
        print(f"Uwaga: brak arkuszy w {szablon} - rysunki ułożone bez arkuszy.", file=sys.stderr)
        SZER, WYS = 29.1, 43.95
    DY_GORA, DY_DOL = 8.37, -9.51   # położenie rysunków względem środka widoku arkusza
    wiersze = []
    rozmieszczenie = []             # (nr przewieszenia, nazwa arkusza)
    stacje_arkuszy = {}             # nazwa arkusza -> [stacja] (zapisywane obok wyniku - dla FINAŁU)

    def srodek(i):
        if W.arkusze:
            cx, cy, _, _ = W.arkusz(i)
            return cx, cy, W.arkusze[i]["nazwa"]
        return i * 100.0, 8.9, str(i + 1)

    # --- Faza 1: ustal dane każdego przewieszenia (stacja, słupy, miejscowość, rysunek) ---
    pozycje = []        # [(nr_porz_stacji, z, R, pionowo, w, nazwa_stacji)]
    for z in lista:
        auto = dict(nr=z.nr, x=f"{z.x:.2f}", y=f"{z.y:.2f}",
                    slup_l=z.slup_l.numer or "?", typ_l=z.slup_l.typ or "",
                    slup_p=z.slup_p.numer or "?", typ_p=z.slup_p.typ or "",
                    rozpietosc=str(int(round(z.dlugosc))),
                    stacja=z.obwody[0][0] if z.obwody else "", obwod=z.obwody[0][1] if z.obwody else "",
                    stacja2=z.obwody[1][0] if len(z.obwody) > 1 else "",
                    obwod2=z.obwody[1][1] if len(z.obwody) > 1 else "",
                    miejscowosc="", ulica="")
        r = opisy.get((round(z.x, 2), round(z.y, 2)))
        if r:  # z CSV bierzemy TYLKO pola opisowe/ręczne; dane z rysunku (słupy, typy, rozpiętość)
               # są zawsze odczytywane na nowo, żeby poprawka rysunku nie była ignorowana
            for k in POLA_Z_CSV:
                if k in ("miejscowosc", "ulica") or (r.get(k) or "").strip() not in ("", "?", "ST ?"):
                    auto[k] = (r.get(k) or "").strip()
        # kontrola stacji ma pierwszeństwo także nad plikiem CSV: gdy zestawienie jednoznacznie
        # wskazuje stację obu słupów, a w CSV jest inna (np. stary plik sprzed kontroli) - popraw
        pewna = getattr(z, "stacja_pewna", None)
        if pewna and _norm_stacja(auto["stacja"]) != pewna and _norm_stacja(auto["stacja2"]) != pewna:
            if r and _norm_stacja(r.get("stacja") or "") not in ("", pewna):
                self_ostrz = (f"Przewieszenie {z.nr}: w pliku opisów (CSV) jest stacja "
                              f"„{(r.get('stacja') or '').strip()}”, a wg zestawienia to „ST {pewna}” "
                              f"- użyto stacji z zestawienia (popraw CSV, jeśli to pomyłka).")
                P.ostrzezenia.append(self_ostrz)
            auto["stacja"] = "ST " + pewna
        # miejscowość i ulica z warunków technicznych - urzędowe nazwy z wniosku, pierwszeństwo przed
        # internetem i wcześniejszym CSV (pusta ulica w WT = miejscowość bez ulic)
        z_wt = adres_wt(z) if adres_wt else None
        if z_wt:
            n_wt += 1
            if r and (auto["miejscowosc"], auto["ulica"]) != z_wt and (auto["miejscowosc"] or auto["ulica"]):
                zmienione_wt.append(f"{z.nr}: {auto['miejscowosc']} {auto['ulica']}".rstrip()
                                    + f" -> {z_wt[0]} {z_wt[1]}".rstrip())
            auto["miejscowosc"], auto["ulica"] = z_wt
        # miejscowość i ulica z internetu: gdy brak wiersza w CSV, pusta miejscowość lub --odswiez-adresy
        elif G and (a.odswiez_adresy or not r or not auto["miejscowosc"]):
            adr = G.adres(z.x, z.y)
            if adr:
                auto["miejscowosc"] = adr[0]
                if a.odswiez_adresy or not r or not auto["ulica"]:
                    auto["ulica"] = adr[1]
        if not auto["miejscowosc"] and nazwy_stacji:
            nr_st = _norm_stacja(auto["stacja"])
            nr_st = int(nr_st.split("-")[-1]) if nr_st and nr_st.split("-")[-1].isdigit() else None
            if nr_st in nazwy_stacji:
                auto["miejscowosc"] = nazwy_stacji[nr_st]
        wiersze.append(auto)

        L = int(auto["rozpietosc"])
        obw = [(auto["stacja"], auto["obwod"])]
        if auto["stacja2"] or auto["obwod2"]:
            obw.append((auto["stacja2"], auto["obwod2"]))
        obw = [o for o in obw if any(o)]
        hs, zs = B.swiatlowod(L)
        drut_l, slup_l = B.linia_nn(auto["typ_l"])
        drut_p, slup_p = B.linia_nn(auto["typ_p"])
        d = Dane(auto["slup_l"], auto["typ_l"], auto["slup_p"], auto["typ_p"], L, obw,
                 auto["miejscowosc"], auto["ulica"],
                 h_swiatl=(hs, hs), zwis_swiatl=zs, h_nn=(drut_l, drut_p), zwis_nn=B.zwis_nn(L, drut_l, drut_p),
                 h_slup=(slup_l, slup_p), nr=z.nr)
        w = L * SKALA_X
        pionowo = (a.obrot_od > 0 and L > a.obrot_od) or w + 2.6 > SZER
        d.szer_okna = WYS if pionowo else SZER
        R = zbuduj(d)
        # stacje tego przewieszenia (przęsło międzystacyjne -> rysunek trafia do OBU stacji)
        stacje_z = [s for s, _ob in obw if s]
        if not stacje_z:
            stacje_z = [""]            # bez rozpoznanej stacji - jedna "pusta" grupa
        for st in dict.fromkeys(stacje_z):   # bez duplikatów, z zachowaniem kolejności
            pozycje.append((_klucz_stacji(st), z, R, pionowo, w, st))

    # --- Faza 2: segreguj po stacji (po numerze) i układaj - na arkuszu tylko jedna stacja ---
    pozycje.sort(key=lambda p: p[0])
    ark, slot, biez_stacja = -1, 0, None
    zajety = True                      # bieżący arkusz ma już rysunek (na starcie: brak arkusza)
    for _klucz, z, R, pionowo, w, st in pozycje:
        if st != biez_stacja:          # nowa stacja -> nowy arkusz (gdy bieżący jest już zajęty)
            if zajety:
                ark += 1
            slot = 0
            biez_stacja = st
        zajety = True
        if pionowo:
            if slot == 1:
                ark, slot = ark + 1, 0
            cx, cy, nazwa = srodek(ark)
            u0, v0, u1, v1 = obwiednia(R)
            if u1 - u0 > WYS:
                P.ostrzezenia.append(f"Przewieszenie {z.nr} nie mieści się w całości w arkuszu {nazwa}")
            W.dodaj(R, cx + (v0 + v1) / 2, cy - (u0 + u1) / 2, rot=90)
            rozmieszczenie.append((z.nr, nazwa))
            stacje_arkuszy.setdefault(nazwa, []).append(st)
            ark, slot, zajety = ark + 1, 0, False
        else:
            cx, cy, nazwa = srodek(ark)
            W.dodaj(R, cx - w / 2, cy + (DY_GORA if slot == 0 else DY_DOL), rot=0)
            rozmieszczenie.append((z.nr, nazwa))
            stacje_arkuszy.setdefault(nazwa, []).append(st)
            if slot == 0:
                slot = 1
            else:
                ark, slot, zajety = ark + 1, 0, False

    W.zapisz(wynik, usun_puste_arkusze=not a.zostaw_puste_arkusze)
    zapisz_stacje_arkuszy(wynik, stacje_arkuszy)
    zapisz_opisy(opisy_path, wiersze)
    if a.wt:
        print(f"Miejscowości i ulice z warunków technicznych: {n_wt} z {len(lista)} przewieszeń"
              + (f" (pozostałe: {'z internetu' if G else 'z pliku opisów'})" if n_wt < len(lista) else "") + ".")
        for zm_ in zmienione_wt:
            print(f"  zmieniono wg WT - przewieszenie {zm_}")
    if G:
        G.zapisz()
        if G.bledy:
            print(f"Uwaga: nie udało się pobrać części adresów ({len(G.bledy)} błędów), np.: {G.bledy[0]}",
                  file=sys.stderr)

    # kopia planu z numerami przewieszeń w miejscach zaznaczeń (kontrola powiązania)
    if not a.bez_kontroli:
        try:
            if os.path.abspath(kontrola_path) == os.path.abspath(a.plan):
                raise ValueError("plik kontrolny nie może być tym samym plikiem co plan")
            n_num = kontrola_mod.dodaj_numery(a.plan, kontrola_path, [(z.nr, z.x, z.y) for z in lista])
            print(f"Kontrola (kopia planu z numerami): {kontrola_path}  ({n_num} numerów)")
        except Exception as ex:  # noqa: BLE001 - kontrola jest dodatkiem, nie przerywaj
            print(f"Uwaga: nie udało się utworzyć pliku kontrolnego: {ex}", file=sys.stderr)

    n_ark = len({n for _, n in rozmieszczenie})
    print(f"Utworzono {len(rozmieszczenie)} rysunków przewieszeń na {n_ark} arkuszach "
          f"(z {len(lista)} przewieszeń) -> {wynik}")
    print(f"Opisy (do edycji): {opisy_path}")
    ark_nr = {}          # nr przewieszenia -> lista arkuszy (przęsło międzystacyjne jest na kilku)
    for nr, nazwa in rozmieszczenie:
        ark_nr.setdefault(nr, []).append(nazwa)
    for w in wiersze:
        obw = f"{w['stacja']} {w['obwod']}" + (f" + {w['stacja2']} {w['obwod2']}" if w["stacja2"] else "")
        ark_opis = ", ".join(ark_nr.get(w["nr"], ["?"]))
        print(f"  {w['nr']:>3}. [arkusz {ark_opis}] Słup {w['slup_l']} ({w['typ_l']}) - Słup {w['slup_p']} ({w['typ_p']}), "
              f"{w['rozpietosc']} m, {obw}  {w['miejscowosc']} {w['ulica']}".rstrip())
    for o in P.ostrzezenia:
        print("Uwaga:", o, file=sys.stderr)
    braki = [w["nr"] for w in wiersze if "?" in (w["stacja"] + w["stacja2"])]
    if braki:
        print(f"Uwaga: nie ustalono stacji dla przewieszeń {braki} - uzupełnij w {opisy_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
