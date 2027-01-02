#!/usr/bin/env python3
"""Uruchamianie pojedynczych modułów generatora (przewieszenia, zestawienie, obliczenia, …).

Każde uruchomienie wykonuje JEDEN moduł (program nie ma łańcucha „wszystko naraz”).
Moduł może jednak sam dołożyć potrzebne dane pomocnicze - np. OBLICZENIA z planu DXF
budują zestawienie w pliku tymczasowym, żeby mieć dane wejściowe.

Użycie z wiersza poleceń:
    python -m generator.pipeline plan.dxf --tylko przewieszenia
    python -m generator.pipeline plan.dxf --tylko obliczenia -o wyniki/
"""
from __future__ import annotations

import argparse
import functools
import io
import operator
import os
import sys
import tempfile
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field, replace

from . import dwg as mod_dwg
from . import dxf2pdf as mod_dxf2pdf
from . import nazwy as mod_nazwy
from . import nazwy_plikow as mod_np
from . import obliczenia as mod_obliczenia
from . import opisy as mod_opisy
from . import orientacje as mod_orientacje
from . import ppw as mod_ppw
from . import przewieszenia as mod_przewieszenia
from . import pzt as mod_pzt
from . import zakladki as mod_zakladki
from . import zestawienie as mod_zestawienie

# numeracja słupów (ezdxf, ~0,25 s importu) ładowana dopiero w swoim kroku - patrz _krok_numeracja

# nazwy kroków (kolejność ma znaczenie) - „numeracja” jako pierwszy (projektant najpierw
# numeruje słupy w planie, potem robi resztę; krok tworzy osobny plik „!ponumerowany <plan>.dxf”)
KROKI = ("numeracja", "przewieszenia", "zestawienie", "obliczenia", "orientacje", "pzt", "opisy",
         "ppw", "zakladki", "ppw_renumer", "pdf", "final")
# moduły wybierane w CLI przez --tylko (jeden na uruchomienie); „ppw_renumer” to osobna
# akcja wywoływana przez --ppw-renumeruj
MODULY_CLI = tuple(k for k in KROKI if k != "ppw_renumer")


# ---------------------------------------------------------------------------
@dataclass
class Opcje:
    """Ustawienia uruchomienia łańcucha."""
    plan: str                                   # plik planu DXF (wejście)
    plan_oryginalny: str | None = None          # plan DWG, gdy `plan` to jego tymczasowy DXF
    katalog: str | None = None                  # katalog zapisu (domyślnie obok planu)
    kroki: tuple = KROKI                         # które kroki wykonać
    # przewieszenia
    adresy: str = "uug,osm"                     # źródła nazw ulic ("brak" = bez internetu)
    obrot_od: float = 45.0
    zostaw_puste_arkusze: bool = False
    # obliczenia
    seed: int | None = None
    kabel: int = mod_obliczenia.DOMYSLNY_KABEL
    obliczenia_zestawienie: str | None = None    # własny plik zestawienia (.xls/.xlsx) - pomija budowanie z DXF
    # orientacje (rysunki stałe)
    orient_podklad: bool = True                  # pobierać podkład mapowy (wymaga internetu + Pillow)
    orient_pdf: bool = False                     # rysunki stałe: osobny PDF dla każdej stacji
    pdf_folder: str | None = None                # folder na PDF (None = obok rysunków)
    orient_szablon: str | None = None            # szablon rysunków stałych (gdy inny niż plan; None = dołączony)
    orient_plan_slupow: str | None = None        # plan ze słupami - źródło miejscowości (wiązanie po nr stacji)
    orient_zasiegi: str | None = None            # plik z zasięgami stacji (np. PZT) - szablon bez stacji
    # arkusze PZT
    pzt_wzorzec: str | None = None               # plik z layoutem-wzorcem "a" (None = plan wejściowy)
    pzt_zaklad: float = 50.0                     # wspólny odcinek trasy sąsiednich arkuszy [m]
    pzt_uklad: str | None = None                 # ręczny układ arkuszy (JSON z podglądu); None = obok planu
    nazwy_plik: str | None = None                # ręczne poprawki nazw miejscowości (CSV, okno „Nazwy…”)
    # Warunki Techniczne (WT) - źródło miejscowości słupów wg zasięgu stacji (zamiast geokodowania)
    wt_plik: str | None = None                   # plik WT (.xls/.xlsx); None = geokodowanie
    # opisy techniczne (.docx)
    opisy_szablon: str | None = None             # szablon .docx (None = dołączony szablon_opisu.docx)
    opisy_zestawienie: str | None = None         # xlsx z danymi (None = zestawienie z kroku orientacje)
    opisy_wt: str = ""                           # numer warunków (WT) - wspólny, wpisywany ręcznie
    opisy_obliczenia: str | None = None          # opcjonalny xlsx obliczeń (tabela nośności)
    # PPW - zbiorczy opis techniczny (.docx) dla całego projektu (wszystkie stacje w 1 pliku)
    ppw_szablon: str | None = None               # szablon .docx (None = dołączony „PPW miński szablon.docx”)
    ppw_zestawienie: str | None = None           # xlsx z modułu „zestawienie” (tabela + numery stacji)
    ppw_zestawienie_stacji: str | None = None    # xlsx z „Rysunków stałych” (miejscowości)
    ppw_wt: str = ""                             # numer warunków (WT) - ręcznie
    ppw_renumer_dxf: str | None = None           # DXF do renumeracji numerów rysunku (krok „ppw_renumer”)
    # ZAKŁADKI - komplet stron-przekładek (nr stacji / miejscowość / WT) dla całego projektu
    zakladki_zestawienie: str | None = None      # xlsx z „Rysunków stałych” (None = z kroku „orientacje”)
    zakladki_format: str = "docx"                # format wyniku: „docx” albo „pdf” (przełącznik)
    zakladki_wt: str = ""                        # numer warunków (WT) - wspólny, wpisywany ręcznie
    # DWG: pliki wejściowe .dwg są wczytywane zawsze (konwersja do DXF); eksport wyników - opcja
    eksport_dwg: bool = True                     # rysunki wynikowe zapisuj jako .dwg (bez ODA - .dxf)
    log: object = print                          # funkcja logowania (podmieniana w GUI)
    # pytanie tak/nie do użytkownika: pytaj(tytuł, tekst) -> bool (GUI); None = bez pytań (CLI -
    # ostrzeżenia trafiają tylko do logu, praca idzie dalej)
    pytaj: object = None
    # nazwa firmy (inwestora): pliki z innych etapów projektu [(opis, ścieżka)] porównywane z plikami
    # wejściowymi uruchamianych kroków (okno podaje tu pliki ze wszystkich modułów)
    firma_pliki: tuple = ()
    # FINAŁ - kompletny PDF dla stacji (opis, plan orientacyjny, PZT, rysunki 3.1-3.4, przewieszenia)
    final_opisy: str | None = None               # folder z opisami <nr>.docx
    final_rysunki: str | None = None             # folder z rysunkami stałymi <nr>.dwg/.dxf
    final_pzt: str | None = None                 # plik PZT
    final_przewieszenia: str | None = None       # rysunek przewieszeń (+ „….stacje.json”)
    final_stacje: str = ""                       # numery stacji („565, 1495”); puste = wszystkie
    final_jeden_plik: bool = False               # wszystkie wybrane stacje w jednym PDF


class _Przerwano(Exception):
    """Krok przerwany przez użytkownika (np. po ostrzeżeniu o niezgodnym zakresie WT)."""


@dataclass
class WynikKroku:
    nazwa: str
    ok: bool
    wyjscie: str | None = None
    raport: str = ""
    blad: str | None = None
    dodatkowe: list = field(default_factory=list)   # inne utworzone pliki (np. kopia kontrolna)


@dataclass
class Wynik:
    kroki: list = field(default_factory=list)   # [WynikKroku]

    @property
    def ok(self) -> bool:
        return all(k.ok for k in self.kroki) and bool(self.kroki)

    def plik(self, nazwa_kroku: str):
        for k in self.kroki:
            if k.nazwa == nazwa_kroku and k.ok:
                return k.wyjscie
        return None


# ---------------------------------------------------------------------------
def _bazowa_nazwa(plan: str) -> str:
    """Nazwa planu bez rozszerzenia i bez przedrostków wyników („!ponumerowany X” -> „X”)."""
    return mod_np.rdzen(plan)


def domyslne_wyjscia(plan: str, katalog: str | None = None) -> dict:
    """Domyślne ścieżki wyników dla danego planu."""
    kat = katalog or os.path.dirname(os.path.abspath(plan))
    baza = _bazowa_nazwa(plan)
    return {
        "numeracja": mod_np.wynik(mod_np.PONUMEROWANY, plan, kat),       # „!ponumerowany <plan>.dxf”
        "przewieszenia": mod_np.wynik(mod_np.PRZEWIESZENIA, plan, kat),  # „!Przewieszenia <plan>.dxf”
        "zestawienie": os.path.join(kat, f"zestawienie {baza}.xlsx"),
        "obliczenia": os.path.join(kat, f"Obliczenia - zestawienie {baza}.xlsx"),
        "orientacje": os.path.join(kat, "rysunki stałe"),   # podfolder z planami stacji + zestawieniem
        "pzt": mod_np.wynik(mod_np.PZT, plan, kat),          # kopia planu z arkuszami PZT: „!PZT <plan>.dxf”
        "opisy": os.path.join(kat, "opisy"),                 # podfolder z opisami .docx
        "ppw": os.path.join(kat, "PPW.docx"),                # zbiorczy opis techniczny .docx
        "zakladki": os.path.join(kat, "zakladki.docx"),      # strony-przekładki (docx/pdf wg formatu)
        "ppw_renumer": mod_ppw.nazwa_powykonawcza(plan, kat),   # renumeracja rysunków: „!PPW <nazwa>.dxf”
    }


# Postęp na żywo: na czas kroku _uruchom_kroki wpisuje tu funkcję logu; _przechwyc przekazuje jej
# każdą wydrukowaną przez moduł linię od razu (a nie dopiero po zakończeniu kroku).
_POSTEP = {"log": None, "pokazane": []}


class _NaZywo(io.TextIOBase):
    """Strumień zastępujący stdout/stderr na czas kroku: zbiera wydruk modułu (jak dotąd) i każdą
    pełną linię od razu przekazuje do logu - w oknie widać postęp zamiast ciszy do końca kroku."""

    def __init__(self, pokaz, oryginal):
        self.pokaz, self.oryginal = pokaz, oryginal
        self.calosc = io.StringIO()
        self.pokazane: list[str] = []
        self._linia = ""
        self._w_logu = False

    def writable(self):
        return True

    def write(self, s):
        if self._w_logu:                    # log=print (wiersz poleceń) pisze na prawdziwy ekran
            if self.oryginal is not None:
                self.oryginal.write(s)
            return len(s)
        self.calosc.write(s)
        self._linia += s
        while "\n" in self._linia:
            linia, self._linia = self._linia.split("\n", 1)
            self._wyslij(linia)
        return len(s)

    def flush(self):
        if self._w_logu and self.oryginal is not None:
            self.oryginal.flush()

    def koniec(self):
        """Linia bez znaku końca (ostatni wydruk modułu) też trafia do logu."""
        if self._linia:
            linia, self._linia = self._linia, ""
            self._wyslij(linia)

    def _wyslij(self, linia):
        if self.pokaz is None:
            return
        linia = linia.rstrip("\r")
        self._w_logu = True
        try:
            self.pokaz(linia)
            self.pokazane.append(linia.rstrip())
        except Exception:  # noqa: BLE001 - kłopot z logiem nie może przerwać pracy modułu;
            pass           # niepokazana linia zostaje w raporcie kroku i trafi do logu po nim
        finally:
            self._w_logu = False


def _przechwyc(funkcja, *args, **kwargs):
    """Uruchamia funkcję, przechwytując jej wydruki (stdout/stderr) do tekstu. Gdy trwa krok
    łańcucha, każda linia idzie też od razu do logu (postęp na żywo)."""
    buf = _NaZywo(_POSTEP["log"], sys.stdout)
    try:
        with redirect_stdout(buf), redirect_stderr(buf):
            wynik = funkcja(*args, **kwargs)
    finally:
        buf.koniec()
        _POSTEP["pokazane"] += buf.pokazane
    return wynik, buf.calosc.getvalue()


def _bez_pokazanych(raport: str, pokazane: list[str]) -> str:
    """Raport kroku bez linii, które poszły już do logu na żywo (żeby nie pojawiały się dwa razy)."""
    zostalo: dict[str, int] = {}
    for linia in pokazane:
        zostalo[linia] = zostalo.get(linia, 0) + 1
    reszta = []
    for linia in raport.splitlines():
        klucz = linia.rstrip()
        if zostalo.get(klucz):
            zostalo[klucz] -= 1
        else:
            reszta.append(linia)
    return "\n".join(reszta).strip("\n")


# ---------------------------------------------------------------------------
# pola Opcje wskazujące pliki rysunków - każde może być DWG (wczytywany przez konwersję do DXF)
POLA_RYSUNKOW = ("plan", "orient_szablon", "orient_plan_slupow", "orient_zasiegi",
                 "pzt_wzorzec", "ppw_renumer_dxf")


def pliki_firmy_krokow(opcje: Opcje) -> list:
    """[(opis, ścieżka)] - pliki wejściowe uruchamianych kroków, w których stoi nazwa firmy
    (tabelka rysunku, nagłówek „Inwestor:” w szablonie .docx). Puste pole szablonu = dołączony."""
    from . import zasoby
    kroki = set(opcje.kroki)
    pliki = []
    if kroki & {"numeracja", "przewieszenia", "pzt"}:
        pliki.append(("Plan", opcje.plan))
    if "pzt" in kroki and opcje.pzt_wzorzec:
        pliki.append(("Arkusze PZT - plik ze wzorcem „a”", opcje.pzt_wzorzec))
    if "orientacje" in kroki:
        pliki.append(("Rysunki stałe - szablon" + ("" if opcje.orient_szablon else " (dołączony)"),
                      opcje.orient_szablon or zasoby.szablon_orientacji_dxf()))
        if opcje.orient_zasiegi:
            pliki.append(("Rysunki stałe - plik PZT", opcje.orient_zasiegi))
    if "opisy" in kroki:
        pliki.append(("Opisy techniczne - szablon" + ("" if opcje.opisy_szablon else " (dołączony)"),
                      opcje.opisy_szablon or zasoby.szablon_opisu_docx()))
    if "ppw" in kroki:
        pliki.append(("PPW - szablon" + ("" if opcje.ppw_szablon else " (dołączony)"),
                      opcje.ppw_szablon or zasoby.szablon_ppw_docx()))
    if "ppw_renumer" in kroki and opcje.ppw_renumer_dxf:
        pliki.append(("PPW - plik do renumeracji", opcje.ppw_renumer_dxf))
    # skoroszyty z ukrytą nazwą firmy (zapisaną przy ich tworzeniu)
    if "obliczenia" in kroki:
        pliki.append(("Obliczenia - własne zestawienie", opcje.obliczenia_zestawienie))
    if kroki & {"pzt", "orientacje"}:
        pliki.append(("Warunki techniczne", opcje.wt_plik))
    if "opisy" in kroki:
        pliki += [("Opisy techniczne - zestawienie", opcje.opisy_zestawienie),
                  ("Opisy techniczne - obliczenia", opcje.opisy_obliczenia)]
    if "ppw" in kroki:
        pliki += [("PPW - zestawienie", opcje.ppw_zestawienie), ("PPW - miejscowości", opcje.ppw_zestawienie_stacji)]
    if "zakladki" in kroki:
        pliki.append(("Zakładki - zestawienie", opcje.zakladki_zestawienie))
    return [(o, p) for o, p in pliki if p]


def _oznacz_firme_w_wyniku(krok: str, wyjscie: str, opcje: Opcje, plan: str, zestawienie_plik) -> None:
    """Zapisuje w skoroszycie wynikowym (zestawienie, obliczenia, zestawienie stacji) ukrytą nazwę
    firmy wziętą z rysunku, z którego powstał - po niej sprawdzanie nazwy firmy rozpoznaje potem
    ten plik w kolejnych etapach. Niczego nie zmienia w arkuszach; kłopot z zapisem jest pomijany."""
    try:
        from . import firma as mod_firma
        if krok == "zestawienie":
            mod_firma.oznacz_xlsx(wyjscie, mod_firma.firma_z_plikow(plan))
        elif krok == "obliczenia":
            mod_firma.oznacz_xlsx(wyjscie, mod_firma.firma_z_plikow(zestawienie_plik, plan))
        elif krok == "orientacje":
            mod_firma.oznacz_xlsx(os.path.join(wyjscie, "zestawienie_stacji.xlsx"),
                                  mod_firma.firma_z_plikow(opcje.orient_szablon, plan))
    except Exception:  # noqa: BLE001 - znacznik pomocniczy; wynik kroku jest już zapisany
        pass


def _sprawdz_firme(opcje: Opcje) -> str | None:
    """Czy nazwa firmy (inwestora) w plikach wejściowych kroków jest taka sama jak w pozostałych
    plikach projektu (opcje.firma_pliki). Różnice trafiają do logu; okno pyta, czy kontynuować.
    Zwraca tekst przerwania albo None (zgodne / brak nazw do porównania / użytkownik kontynuuje)."""
    from . import firma as mod_firma
    log = opcje.log or (lambda *_: None)
    try:
        wlasne = mod_firma.zbierz(pliki_firmy_krokow(opcje))
        if not any(w.nazwy for w in wlasne):
            return None                              # te kroki nie mają plików z nazwą firmy
        wpisy = mod_firma.zbierz(pliki_firmy_krokow(opcje) + list(opcje.firma_pliki))
        zgodne, linie = mod_firma.raport(wpisy)
    except Exception as ex:  # noqa: BLE001 - kontrola pomocnicza nie może zatrzymać pracy
        log(f"Nazwa firmy: nie udało się sprawdzić ({ex}).")
        return None
    z_nazwa = [w for w in wpisy if w.nazwy]
    if zgodne:
        if len(z_nazwa) >= 2:
            log(f"Nazwa firmy zgodna w {len(z_nazwa)} plikach projektu: „{z_nazwa[0].nazwy[0]}”.")
        return None
    log("UWAGA: różne nazwy firmy (inwestora) w plikach projektu:")
    for linia in linie:
        log(linia)
    if opcje.pytaj and not opcje.pytaj(
            "Różne nazwy firmy", "W plikach projektu są różne nazwy firmy (inwestora):\n\n"
            + "\n".join(linie) + "\n\nKontynuować mimo to?"):
        return "Przerwano: różne nazwy firmy (inwestora) w plikach projektu."
    return None


def uruchom(opcje: Opcje) -> Wynik:
    """Wykonuje wybrane kroki łańcucha i zwraca zbiorczy wynik.

    Pliki DWG na wejściu są najpierw zamieniane na tymczasowe DXF (nazwy i katalog wyników
    zostają jak dla oryginału). Przy opcje.eksport_dwg (domyślnie) rysunki wynikowe są
    zapisywane jako DWG; gdy nie wykryto konwertera (ODA), zostają w formacie DXF."""
    log = opcje.log or (lambda *_: None)
    # PDF z JEDNEGO rysunku (zbiorczy PDF arkuszy PZT wszystkich stacji) - przed zamianą DWG na
    # tymczasowy DXF, żeby odnośniki (XREF) i obrazy były szukane w folderze ORYGINAŁU;
    # bez layoutu-wzorca „a”
    if set(opcje.kroki) <= {"pdf"} and opcje.plan and os.path.isfile(opcje.plan) \
            and opcje.plan.lower().endswith((".dxf", ".dwg")):
        return Wynik(kroki=[_krok_pdf(os.path.dirname(opcje.plan), opcje, pliki=[opcje.plan],
                                      wybierz=functools.partial(operator.ne, mod_pzt.NAZWA_WZORCA))])
    # PDF rysunku przewieszeń (osobno na stację + zbiorczy) - jak w FINALE, odnośniki z folderu oryginału
    if tuple(opcje.kroki) == ("tabela_projektowa",):
        return Wynik(kroki=[_krok_tabela_projektowa(opcje)])
    if tuple(opcje.kroki) == ("pdf_przewieszenia",):
        return Wynik(kroki=[_krok_pdf_przewieszen(opcje)])
    # PDF wyniku PPW: opis PPW .docx (Word) albo rysunek „!PPW …” (wszystkie arkusze) - do „PDF” obok pliku
    if tuple(opcje.kroki) == ("pdf_ppw",):
        return Wynik(kroki=[_krok_pdf_ppw(opcje)])
    # nazwa firmy w plikach wejściowych kroków i w innych etapach projektu - przed konwersją DWG,
    # żeby w komunikacie były prawdziwe nazwy plików
    przerwano = _sprawdz_firme(opcje)
    if przerwano:
        log(przerwano)
        return Wynik([WynikKroku(k, ok=False, blad=przerwano) for k in KROKI if k in opcje.kroki])
    # ręczny układ arkuszy PZT leży obok ORYGINALNEGO planu (także DWG) - ścieżkę ustalamy przed
    # zamianą wejścia na tymczasowy DXF
    if opcje.pzt_uklad is None and opcje.plan:
        opcje = replace(opcje, pzt_uklad=mod_pzt.sciezka_ukladu(opcje.plan))
    dwg_we = [p for p in (getattr(opcje, n) for n in POLA_RYSUNKOW) if mod_dwg.jest_dwg(p)]
    if not dwg_we and not opcje.eksport_dwg:
        return _uruchom_kroki(opcje)
    if not mod_dwg.konwerter():
        if dwg_we:
            raise mod_dwg._brak()
        log("Nie wykryto ODA File Converter - rysunki zostaną zapisane jako DXF.")
        return _uruchom_kroki(opcje)
    log(f"Konwerter DWG: {mod_dwg.konwerter()}")
    wejscia = mod_dwg.Wejscia(log=log)
    start = time.time() - 2                              # zapas na rozdzielczość czasu plików
    try:
        zmiany = {n: wejscia.dxf(getattr(opcje, n)) for n in POLA_RYSUNKOW}
        if opcje.plan and zmiany.get("plan") != opcje.plan:
            zmiany["plan_oryginalny"] = opcje.plan          # CSV opisów / adresy obok oryginału
        # katalog wyników - jak dla oryginalnego pliku DWG (nie katalogu tymczasowego)
        if not opcje.katalog:
            for n in ("plan", "ppw_renumer_dxf"):
                p = getattr(opcje, n)
                if p and os.path.isfile(p):
                    if mod_dwg.jest_dwg(p):
                        zmiany["katalog"] = os.path.dirname(os.path.abspath(p))
                    break
        wynik = _uruchom_kroki(replace(opcje, **zmiany))
    finally:
        wejscia.sprzatnij()
    if opcje.eksport_dwg:
        _zapisz_jako_dwg(wynik, start, log)
    return wynik


def _pliki_dxf_wyniku(k: WynikKroku, start: float) -> list:
    """Pliki DXF utworzone przez krok w tym uruchomieniu (plik wyniku, rysunki w katalogu
    wyniku, plik kontrolny) - starsze pliki w katalogu wyników nie są ruszane."""
    if not k.ok or not k.wyjscie:
        return []
    if os.path.isdir(k.wyjscie):
        pliki = sorted(os.path.join(k.wyjscie, f) for f in os.listdir(k.wyjscie))
    else:
        pliki = [k.wyjscie] + k.dodatkowe
    return [p for p in pliki if p.lower().endswith(".dxf") and os.path.isfile(p)
            and os.path.getmtime(p) >= start]


def _zapisz_jako_dwg(wynik: Wynik, start: float, log):
    """Zamienia rysunki wynikowe DXF na DWG (DXF jest usuwany po udanej konwersji;
    przy błędzie konwersji zostaje DXF)."""
    for k in wynik.kroki:
        pliki = _pliki_dxf_wyniku(k, start)
        if not pliki:
            continue
        log(f"\n=== ZAPIS DWG ({k.nazwa}) ===")
        for dxf in pliki:
            try:
                dwg = mod_dwg.dxf_na_dwg(dxf)
            except Exception as ex:  # noqa: BLE001 - zostaje DXF
                log(f"UWAGA: nie udało się zapisać DWG dla {os.path.basename(dxf)} - zostaje DXF ({ex})")
                continue
            os.remove(dxf)
            if k.wyjscie == dxf:
                k.wyjscie = dwg
            k.dodatkowe = [dwg if p == dxf else p for p in k.dodatkowe]
            log(f"-> zapisano: {dwg}")


def _uruchom_kroki(opcje: Opcje) -> Wynik:
    log = opcje.log or (lambda *_: None)
    plan = opcje.plan
    kroki = [k for k in KROKI if k in opcje.kroki]          # zachowaj właściwą kolejność
    # wyjątek: same obliczenia z własnym plikiem zestawienia nie wymagają planu DXF -
    # nazwy wyników i katalog bierzemy wtedy z pliku zestawienia
    tylko_obliczenia_z_zest = (set(kroki) <= {"obliczenia"} and bool(opcje.obliczenia_zestawienie))
    # PPW z własnym zestawieniem też nie wymaga planu DXF (bazę/katalog bierzemy z zestawienia)
    tylko_ppw_z_zest = (set(kroki) <= {"ppw"} and bool(opcje.ppw_zestawienie))
    # ZAKŁADKI z własnym zestawieniem również nie wymagają planu DXF (bazę/katalog z zestawienia)
    tylko_zakladki_z_zest = (set(kroki) <= {"zakladki"} and bool(opcje.zakladki_zestawienie))
    # renumeracja rysunków działa na własnym pliku DXF (ppw_renumer_dxf), nie na planie
    tylko_renumer = (set(kroki) <= {"ppw_renumer"} and bool(opcje.ppw_renumer_dxf))
    # PDF z gotowych rysunków: „planem” jest FOLDER z rysunkami (PDF-y powstają obok nich)
    tylko_pdf = set(kroki) <= {"pdf"} and os.path.isdir(plan)
    if tylko_pdf:
        return Wynik(kroki=[_krok_pdf(plan, opcje)])
    if not os.path.isfile(plan):
        if tylko_obliczenia_z_zest and os.path.isfile(opcje.obliczenia_zestawienie):
            plan = opcje.obliczenia_zestawienie
        elif tylko_ppw_z_zest and os.path.isfile(opcje.ppw_zestawienie):
            plan = opcje.ppw_zestawienie
        elif tylko_zakladki_z_zest and os.path.isfile(opcje.zakladki_zestawienie):
            plan = opcje.zakladki_zestawienie
        elif tylko_renumer and os.path.isfile(opcje.ppw_renumer_dxf):
            plan = opcje.ppw_renumer_dxf
        else:
            raise FileNotFoundError(f"Nie znaleziono pliku planu DXF/DWG: {plan}")
    katalog = opcje.katalog or os.path.dirname(os.path.abspath(plan))
    os.makedirs(katalog, exist_ok=True)
    wyj = domyslne_wyjscia(plan, katalog)
    # gdy „planem” jest plik zestawienia (obliczenia z własnego zestawienia), nie dubluj słowa
    # „zestawienie” w nazwie wyniku obliczeń: "zestawienie X.xlsx" -> "Obliczenia - zestawienie X.xlsx"
    if tylko_obliczenia_z_zest:
        baza = _bazowa_nazwa(plan)
        rdzen = baza[len("zestawienie"):].strip() if baza.lower().startswith("zestawienie") else baza
        wyj["obliczenia"] = os.path.join(katalog, f"Obliczenia - zestawienie {rdzen}.xlsx")

    # obliczenia wymagają zestawienia. Priorytet: własny plik wskazany przez użytkownika;
    # w przeciwnym razie zbuduj zestawienie (osobny krok albo tymczasowo z planu DXF).
    zestawienie_plik = None
    zestawienie_tymczasowe = False
    if "obliczenia" in kroki and opcje.obliczenia_zestawienie:
        if not os.path.isfile(opcje.obliczenia_zestawienie):
            raise FileNotFoundError(
                f"Nie znaleziono pliku zestawienia dla obliczeń: {opcje.obliczenia_zestawienie}")
        zestawienie_plik = opcje.obliczenia_zestawienie    # użyj wprost, nie buduj z DXF
    elif "obliczenia" in kroki and "zestawienie" not in kroki:
        kroki.insert(kroki.index("obliczenia"), "zestawienie")
        zestawienie_tymczasowe = True

    # opisy mogą korzystać z zestawienia_stacji.xlsx z kroku „orientacje” - uruchom go wcześniej,
    # gdy opisy zaznaczono bez własnego zestawienia i bez orientacji
    orient_zest = None
    if ("opisy" in kroki and "orientacje" not in kroki
            and not opcje.opisy_zestawienie):
        kroki.insert(kroki.index("opisy"), "orientacje")

    # PPW (zbiorczy opis) korzysta z zestawienia (tabela) i z „orientacje” (miejscowości) -
    # dołóż brakujące kroki, gdy użytkownik nie wskazał własnych plików
    if "ppw" in kroki:
        if not opcje.ppw_zestawienie and "zestawienie" not in kroki:
            kroki.insert(kroki.index("ppw"), "zestawienie")
        if not opcje.ppw_zestawienie_stacji and "orientacje" not in kroki:
            kroki.insert(kroki.index("ppw"), "orientacje")

    # ZAKŁADKI biorą dane z „zestawienie_stacji.xlsx” (moduł „Rysunki stałe”) - gdy użytkownik
    # nie wskazał własnego zestawienia i nie zaznaczył orientacji, dołóż krok „orientacje”
    if ("zakladki" in kroki and "orientacje" not in kroki
            and not opcje.zakladki_zestawienie):
        kroki.insert(kroki.index("zakladki"), "orientacje")

    wynik = Wynik()
    sprawdzone_wt: set = set()                  # (plan, WT) już porównane w tym uruchomieniu

    for krok in kroki:
        tymczasowy = zestawienie_tymczasowe and krok == "zestawienie"
        log(f"\n=== {krok.upper()} ===")
        _POSTEP["log"], _POSTEP["pokazane"] = log, []       # wydruki modułu idą do logu na żywo
        try:
            # słupy projektu względem WT - raz na uruchomienie, przed pierwszym krokiem, który
            # tworzy numerację, zestawienie, rysunki albo dokumenty (dalej działa na tych słupach)
            if (krok in ("numeracja", "przewieszenia", "zestawienie", "pzt", "opisy", "ppw")
                    and plan.lower().endswith(".dxf")):
                _sprawdz_zakres_wt(plan, opcje, sprawdzone_wt)
            if krok == "numeracja":
                r = _krok_numeracja(plan, wyj["numeracja"])
            elif krok == "przewieszenia":
                r = _krok_przewieszenia(plan, wyj["przewieszenia"], opcje)
            elif krok == "zestawienie":
                r = _krok_zestawienie(plan, wyj["zestawienie"], tymczasowy, katalog)
                zestawienie_plik = r.wyjscie
            elif krok == "obliczenia":
                if not zestawienie_plik:
                    raise RuntimeError("Brak zestawienia - nie można wykonać obliczeń.")
                r = _krok_obliczenia(zestawienie_plik, wyj["obliczenia"], opcje)
            elif krok == "orientacje":
                szablon = opcje.orient_szablon
                plan_slupow = None
                if not szablon:
                    from . import zasoby
                    szablon = zasoby.szablon_orientacji_dxf() or plan
                if opcje.orient_plan_slupow:
                    plan_slupow = opcje.orient_plan_slupow        # jawnie wskazany plan ze słupami
                elif opcje.orient_zasiegi:
                    plan_slupow = opcje.orient_zasiegi            # plik PZT ma też słupy (miejscowości)
                elif os.path.abspath(szablon) != os.path.abspath(plan):
                    # szablon rysunków stałych jest innym plikiem niż plan tras ze słupami ->
                    # miejscowości ustal ze słupów planu i powiąż z szablonem po NUMERZE stacji
                    plan_slupow = plan
                if plan_slupow:                       # WT daje nazwy tylko przy planie ze słupami
                    _sprawdz_zakres_wt(plan_slupow, opcje, sprawdzone_wt)
                r = _krok_orientacje(szablon, wyj["orientacje"], opcje, plan_slupow,
                                     plan_pzt=plan if plan and plan.lower().endswith(".dxf") else None)
            elif krok == "pzt":
                _sprawdz_zakres_wt(plan, opcje, sprawdzone_wt)
                r = _krok_pzt(plan, wyj["pzt"], opcje)
            elif krok == "opisy":
                r = _krok_opisy(opcje, wyj["opisy"], orient_zest)
            elif krok == "ppw":
                r = _krok_ppw(opcje, wyj["ppw"], zestawienie_plik, orient_zest)
            elif krok == "zakladki":
                r = _krok_zakladki(opcje, wyj["zakladki"], orient_zest)
            elif krok == "final":
                r = _krok_final(opcje, katalog)
            elif krok == "ppw_renumer":
                r = _krok_ppw_renumer(opcje, plan, wyj["ppw_renumer"])
            elif krok == "pdf":
                raise RuntimeError("PDF z rysunków: wskaż FOLDER z rysunkami (DXF/DWG), nie plik.")
            else:
                continue
            if krok == "orientacje" and r.ok and r.wyjscie:
                zc = os.path.join(r.wyjscie, "zestawienie_stacji.xlsx")
                orient_zest = zc if os.path.exists(zc) else orient_zest
        except _Przerwano as ex:
            r = WynikKroku(krok, ok=False, blad=str(ex))
            log(str(ex))
        except (Exception, SystemExit) as ex:  # noqa: BLE001 - raport trafia do użytkownika
            # moduły sygnalizują część błędów przez SystemExit (np. plik wynikowy otwarty w Excelu)
            opis = str(ex)
            if isinstance(ex, SystemExit) and (ex.code is None or isinstance(ex.code, int)):
                opis = f"moduł „{krok}” zakończył się z kodem {ex.code}"
            r = WynikKroku(krok, ok=False, blad=opis, raport=traceback.format_exc())
            log(f"BŁĄD: {opis}")
        finally:
            _POSTEP["log"] = None
        reszta = _bez_pokazanych(r.raport or "", _POSTEP["pokazane"])   # to, czego nie było na żywo
        if reszta.strip():
            log(reszta.rstrip())
        if r.ok and not tymczasowy and r.wyjscie:
            log(f"-> zapisano: {r.wyjscie}")
        if r.ok and r.wyjscie:
            _oznacz_firme_w_wyniku(krok, r.wyjscie, opcje, plan, zestawienie_plik)
        # krok tymczasowy (zestawienie pomocnicze) nie trafia do podsumowania
        if not tymczasowy:
            wynik.kroki.append(r)

    # sprzątanie pliku tymczasowego zestawienia
    if zestawienie_tymczasowe and zestawienie_plik and os.path.exists(zestawienie_plik):
        try:
            os.remove(zestawienie_plik)
        except OSError:
            pass

    return wynik


# ---------------------------------------------------------------------------
def _krok_numeracja(plan: str, wyjscie: str) -> WynikKroku:
    """Numeracja słupów nN: z planu z zaznaczonymi słupami „1” i „2” każdego obwodu
    tworzy „!ponumerowany <plan>.dxf” z numerami i obrysami kontrolnymi (wymaga ezdxf)."""
    def uruchom():
        from .numeruj_slupy import przetworz as _numeruj_slupy
        return _numeruj_slupy(plan, wyjscie)   # zwraca (ścieżka_wyniku, raport_tekstowy)
    try:
        (wynik, wydruk) = _przechwyc(uruchom)
    except ImportError:
        return WynikKroku("numeracja", ok=False,
                          raport="Moduł numeracji słupów wymaga biblioteki ezdxf "
                                 "(zainstaluj: pip install ezdxf).",
                          blad="Brak biblioteki ezdxf.")
    plik = wynik[0] if isinstance(wynik, tuple) else (wynik if isinstance(wynik, str) else wyjscie)
    raport_mod = wynik[1] if isinstance(wynik, tuple) and len(wynik) > 1 else ""
    tekst = (raport_mod + ("\n" if raport_mod and wydruk else "") + (wydruk or "")).strip()
    ok = bool(plik) and os.path.exists(plik)
    return WynikKroku("numeracja", ok=ok, wyjscie=plik if ok else None, raport=tekst,
                      blad=None if ok else "Nie udało się ponumerować słupów "
                                           "(czy w planie są markery „1” i „2” oraz opisy „obw. nr”?).")


# ---------------------------------------------------------------------------
def _krok_przewieszenia(plan: str, wyjscie: str, opcje: Opcje) -> WynikKroku:
    # kopia planu z numerami przewieszeń trafia do katalogu wyników (obok rysunków)
    kontrola = os.path.join(os.path.dirname(wyjscie),
                            _bazowa_nazwa(plan) + " - kontrola.dxf")
    argv = [plan, "-o", wyjscie, "--adresy", opcje.adresy, "--obrot-od", str(opcje.obrot_od),
            "--kontrola", kontrola]
    if opcje.plan_oryginalny and os.path.abspath(plan) == os.path.abspath(opcje.plan or ""):
        argv += ["--plan-oryginalny", opcje.plan_oryginalny]
    if opcje.zostaw_puste_arkusze:
        argv.append("--zostaw-puste-arkusze")
    if opcje.nazwy_plik and os.path.isfile(opcje.nazwy_plik):
        argv += ["--nazwy", opcje.nazwy_plik]                # ręczne poprawki nazw miejscowości stacji
    if opcje.wt_plik and os.path.isfile(opcje.wt_plik):
        argv += ["--wt", opcje.wt_plik]                      # miejscowość i ulica z warunków technicznych
    kod, raport = _przechwyc(mod_przewieszenia.main, argv)
    ok = (kod == 0) and os.path.exists(wyjscie)
    r = WynikKroku("przewieszenia", ok=ok, wyjscie=wyjscie if ok else None, raport=raport,
                   blad=None if ok else "Nie udało się utworzyć rysunków przewieszeń.")
    if ok and os.path.exists(kontrola):
        r.dodatkowe.append(kontrola)
        r.raport = (r.raport + f"\n-> kopia planu z numerami (kontrola): {kontrola}").strip()
    return r


def _krok_zestawienie(plan: str, wyjscie: str, tymczasowy: bool, katalog: str) -> WynikKroku:
    if tymczasowy:
        fd, wyjscie = tempfile.mkstemp(suffix=".xlsx", prefix="zestawienie_", dir=katalog)
        os.close(fd)
    raport, log = _przechwyc(mod_zestawienie.przetworz, plan, wyjscie)
    ok = os.path.exists(wyjscie)
    tekst = (log + ("\n" if log and raport else "") + (raport or "")).strip()
    return WynikKroku("zestawienie", ok=ok, wyjscie=wyjscie if ok else None, raport=tekst,
                      blad=None if ok else "Nie udało się utworzyć zestawienia.")


def _krok_obliczenia(zestawienie_plik: str, wyjscie: str, opcje: Opcje) -> WynikKroku:
    wynik, raport = _przechwyc(mod_obliczenia.oblicz, zestawienie_plik, wyjscie,
                               opcje.seed, opcje.kabel, True)
    plik = wynik[0] if isinstance(wynik, tuple) else wyjscie
    linie = wynik[2] if isinstance(wynik, tuple) and len(wynik) > 2 else []
    tekst = ("\n".join(linie) + ("\n" if linie and raport else "") + (raport or "")).strip()
    ok = os.path.exists(plik)
    return WynikKroku("obliczenia", ok=ok, wyjscie=plik if ok else None, raport=tekst,
                      blad=None if ok else "Nie udało się wykonać obliczeń.")


# ostatnie porównanie słupów projektu z WT, wg pliku WT (okno „Stan projektu” pokazuje wynik)
OSTATNIE_SLUPY_WT: dict = {}


def zapamietaj_slupy_wt(wynik) -> None:
    OSTATNIE_SLUPY_WT[os.path.normcase(os.path.abspath(wynik.plik_wt))] = wynik


def ostatnie_slupy_wt(wt_plik: str):
    return OSTATNIE_SLUPY_WT.get(os.path.normcase(os.path.abspath(wt_plik))) if wt_plik else None


def _sprawdz_zakres_wt(plan_slupow: str, opcje: Opcje, sprawdzone: set):
    """Przed krokiem korzystającym z WT (arkusze PZT, rysunki stałe): czy słupy z pliku WT to słupy
    tego planu. Wynik idzie do logu; przy wyraźnej niezgodności (np. WT z innego projektu) GUI pyta,
    czy kontynuować - „Nie” przerywa krok. Ten sam plan i WT są sprawdzane raz na uruchomienie."""
    if not (opcje.wt_plik and plan_slupow):
        return
    klucz = (os.path.normcase(os.path.abspath(plan_slupow)), os.path.normcase(os.path.abspath(opcje.wt_plik)))
    if klucz in sprawdzone:
        return
    sprawdzone.add(klucz)
    log = opcje.log or (lambda *_: None)
    try:
        from . import wt as mod_wt
    except ImportError:
        import wt as mod_wt
    try:
        pokrycie = mod_wt.pokrycie_wt(plan_slupow, opcje.wt_plik)
    except Exception as ex:  # noqa: BLE001 - kontrola nie blokuje pracy; błąd odczytu WT zgłosi też krok
        log(f"UWAGA: nie udało się sprawdzić zakresu WT ({ex}).")
        return
    log(pokrycie.opis())
    if pokrycie.niezgodne and opcje.pytaj and not opcje.pytaj(
            "Zakres WT nie pokrywa się z planem",
            pokrycie.opis(maks=6) + "\n\nCzy to na pewno warunki techniczne tego projektu?\n"
            "Kontynuować mimo to?"):
        raise _Przerwano("Przerwano: zakres warunków technicznych (WT) nie pokrywa się z planem - "
                         "wskaż plik WT tego projektu.")
    if pokrycie.niezgodne:
        return                                  # inny projekt - lista słupów nic by nie wniosła
    try:                                        # każdy ponumerowany słup musi mieć słup w WT
        bez = mod_wt.slupy_bez_wt(plan_slupow, opcje.wt_plik)
    except Exception as ex:  # noqa: BLE001 - kontrola nie blokuje pracy
        log(f"UWAGA: nie udało się sprawdzić słupów względem WT ({ex}).")
        return
    log(bez.opis())
    zapamietaj_slupy_wt(bez)
    if bez.nadprogramowe and opcje.pytaj and not opcje.pytaj(
            "Słupy bez pokrycia w WT",
            bez.opis(maks=8) + "\n\nNa te słupy nie ma warunków technicznych - trafią do zestawienia, "
            "PZT i PPW.\nKontynuować mimo to?"):
        raise _Przerwano("Przerwano: w projekcie są słupy bez pokrycia w warunkach technicznych (WT) - "
                         "usuń je z planu albo uzupełnij WT.")


def _nazwy_csv_z_wt(plan_slupow: str, wt_plik: str, wyjscie_dir: str, log=print):
    """Buduje CSV 'numer;miejscowość' z Warunków Technicznych (dla kroku orientacje).

    Miejscowości ustalane wg zasięgu stacji (słupy WT dopasowane do wierzchołków !tele w !trafo).
    Zwraca ścieżkę CSV albo None, gdy nie udało się nic ustalić."""
    try:
        from . import wt as mod_wt
    except ImportError:
        import wt as mod_wt
    try:
        mapa, ostrz = mod_wt.miejscowosci_stacji_z_wt(plan_slupow, wt_plik, log=log)
    except Exception as ex:  # noqa: BLE001 - WT jest dodatkiem; przy błędzie zostaje geokodowanie
        log(f"UWAGA: nie udało się odczytać miejscowości z WT ({ex}) - użyję geokodowania.")
        return None
    for o in ostrz:
        log("UWAGA: " + o)
    if not mapa:
        return None
    import csv as _csv
    sciezka = os.path.join(wyjscie_dir, "_nazwy_wt.csv")
    with open(sciezka, "w", encoding="utf-8-sig", newline="") as f:
        w = _csv.writer(f, delimiter=";", quoting=_csv.QUOTE_MINIMAL)
        w.writerow(["numer", "miejscowosc"])
        for nr, miejsc in sorted(mapa.items()):
            w.writerow([nr, ", ".join(miejsc)])
    return sciezka


def _krok_orientacje(szablon: str, wyjscie_dir: str, opcje: Opcje, plan_slupow=None,
                     plan_pzt=None) -> WynikKroku:
    """Rysunki stałe (orientacje): dla każdej stacji trafo z szablonu - osobny plan DXF + zestawienie.

    szablon       - szablon rysunków stałych (odnośniki 'STACJA TRAFO' + obrysy !trafo),
    plan_slupow   - opcjonalny plan ze słupami: miejscowości ustalane z geokodowania słupów
                    i wiązane z szablonem po NUMERZE stacji trafo,
    plan_pzt      - plan tras: na planach stacji rysowane są zakresy i numery arkuszy PZT."""
    os.makedirs(wyjscie_dir, exist_ok=True)
    argv = [szablon, "--wyniki", wyjscie_dir, "--bez-pytania"]
    if not opcje.orient_podklad:
        argv.append("--bez-podkladu")
    if plan_slupow:
        argv += ["--plan-slupow", plan_slupow]
    if opcje.orient_zasiegi:
        argv += ["--zasiegi", opcje.orient_zasiegi]          # szablon bez stacji - zasięgi z pliku PZT
    if plan_pzt:                                             # zakresy i numery arkuszy PZT na planach
        argv += ["--arkusze-pzt", plan_pzt, "--pzt-zaklad", str(opcje.pzt_zaklad)]
        if opcje.pzt_wzorzec:
            argv += ["--pzt-wzorzec", opcje.pzt_wzorzec]
        if opcje.pzt_uklad:
            argv += ["--pzt-uklad", opcje.pzt_uklad]
    # miejscowości z Warunków Technicznych (WT) - nadrzędne źródło nazw, spójne z PZT/opisami
    nazwy_csv = None
    if opcje.wt_plik and plan_slupow:
        nazwy_csv = _nazwy_csv_z_wt(plan_slupow, opcje.wt_plik, wyjscie_dir, log=opcje.log)
    # ręczne poprawki nazw (okno „Nazwy miejscowości…”) mają pierwszeństwo przed WT i geokodowaniem
    reczne = mod_nazwy.wczytaj(opcje.nazwy_plik) if opcje.nazwy_plik else {}
    if reczne:
        polaczone = {nr: n for nr, n in (mod_nazwy.wczytaj(nazwy_csv) if nazwy_csv else {}).items()}
        polaczone.update(reczne)
        nazwy_csv = os.path.join(wyjscie_dir, "_nazwy_polaczone.csv")
        mod_nazwy.zapisz(nazwy_csv, polaczone)
        opcje.log(f"Ręczne poprawki nazw miejscowości: {len(reczne)} stacji.")
    if nazwy_csv:
        argv += ["--nazwy", nazwy_csv]
    start = time.time() - 2
    kod, raport = _przechwyc(mod_orientacje.main, argv)
    if reczne and nazwy_csv and os.path.exists(nazwy_csv):
        os.remove(nazwy_csv)
    if kod == 0 and opcje.orient_pdf:
        # osobny PDF dla każdej stacji - teraz, póki są pliki DXF (zapis DWG usuwa je po kroku)
        rysunki = sorted(os.path.join(wyjscie_dir, f) for f in os.listdir(wyjscie_dir)
                         if f.lower().endswith(".dxf") and os.path.getmtime(os.path.join(wyjscie_dir, f)) >= start)
        linie = ["PDF dla stacji:"]
        try:
            if opcje.pdf_folder:
                os.makedirs(opcje.pdf_folder, exist_ok=True)
            udane, bledy = mod_dxf2pdf.konwertuj_pliki(rysunki, opcje.pdf_folder, log=linie.append)
            linie.append(f"PDF: {len(udane)} plików" + (f", błędy: {len(bledy)}" if bledy else ""))
        except ImportError as ex:
            linie.append(f"UWAGA: {ex}")
        raport = (raport.rstrip() + "\n" + "\n".join(linie)).strip()
    # sukces: powstało zestawienie_stacji.xlsx albo przynajmniej jeden plik .dxf
    zest = os.path.join(wyjscie_dir, "zestawienie_stacji.xlsx")
    pliki_dxf = [f for f in os.listdir(wyjscie_dir)] if os.path.isdir(wyjscie_dir) else []
    ok = (kod == 0) and (os.path.exists(zest) or any(f.lower().endswith(".dxf") for f in pliki_dxf))
    return WynikKroku("orientacje", ok=ok, wyjscie=wyjscie_dir if ok else None, raport=raport,
                      blad=None if ok else "Nie udało się utworzyć rysunków stałych "
                                           "(czy rysunek zawiera opisy STACJA TRAFO i obrysy !trafo?).")


def _krok_pdf(folder: str, opcje: Opcje, pliki=None, wybierz=None) -> WynikKroku:
    """PDF z gotowych rysunków: każdy DXF/DWG z folderu -> PDF (strona na arkusz), w folderze
    opcje.pdf_folder albo obok rysunku. Pliki DWG są najpierw zamieniane na tymczasowy DXF
    (PDF dostaje nazwę oryginału, podkład szukany w folderze oryginału)."""
    pliki = list(pliki) if pliki else sorted(os.path.join(folder, f) for f in os.listdir(folder)
                                             if f.lower().endswith((".dxf", ".dwg")))
    # ten sam rysunek w DXF i DWG - wystarczy jeden (DXF)
    dxf_nazwy = {os.path.splitext(p)[0].lower() for p in pliki if p.lower().endswith(".dxf")}
    pliki = [p for p in pliki if p.lower().endswith(".dxf") or os.path.splitext(p)[0].lower() not in dxf_nazwy]
    if not pliki:
        return WynikKroku("pdf", ok=False, blad=f"W folderze nie ma rysunków DXF/DWG: {folder}")
    linie = [f"PDF z rysunków w folderze: {folder}"]
    folder_pdf = opcje.pdf_folder or folder
    os.makedirs(folder_pdf, exist_ok=True)
    wejscia = mod_dwg.Wejscia(log=linie.append)
    try:
        udane, bledy = [], []
        for p in pliki:
            dxf = wejscia.dxf(p)
            pdf = os.path.join(folder_pdf, os.path.splitext(os.path.basename(p))[0] + ".pdf")
            u, b = _pdf_do(dxf, pdf, linie, folder_obrazow=folder, wybierz=wybierz)
            udane += u
            bledy += b
    except ImportError as ex:
        return WynikKroku("pdf", ok=False, raport="\n".join(linie), blad=str(ex))
    finally:
        wejscia.sprzatnij()
    linie.append(f"PDF: {len(udane)} plików" + (f", błędy: {len(bledy)}" if bledy else ""))
    return WynikKroku("pdf", ok=bool(udane), wyjscie=folder_pdf if udane else None, raport="\n".join(linie),
                      blad=None if udane else "Nie powstał żaden PDF.")


def _pdf_do(dxf: str, pdf: str, linie: list, folder_obrazow: str | None = None, wybierz=None):
    """DXF (np. tymczasowy z DWG) -> PDF pod wskazaną nazwą."""
    try:
        _, stron = mod_dxf2pdf.dxf_do_pdf(dxf, pdf, folder_obrazow=folder_obrazow, wybierz=wybierz)
        linie.append(f"  OK   {os.path.basename(pdf)}  ({stron} ark.)")
        return [pdf], []
    except ImportError:
        raise
    except Exception as ex:  # noqa: BLE001
        linie.append(f"  BŁĄD {os.path.basename(pdf)}: {ex}")
        return [], [(dxf, str(ex))]


def _krok_pzt(dxf: str, wyjscie: str, opcje: Opcje) -> WynikKroku:
    """Arkusze PZT: dla każdej stacji trafo komplet arkuszy A3 1:1000 pokrywających trasę.

    Wzorzec layoutu „a” jest w pliku wejściowym albo w osobnym pliku (opcje.pzt_wzorzec)."""
    def uruchom():
        return mod_pzt.przetworz(dxf, wyjscie, wzorzec=opcje.pzt_wzorzec,
                                 adresy=opcje.adresy, wt_plik=opcje.wt_plik,
                                 zaklad=opcje.pzt_zaklad, uklad=opcje.pzt_uklad,
                                 nazwy_reczne=mod_nazwy.wczytaj(opcje.nazwy_plik) if opcje.nazwy_plik else None,
                                 log=print)
    (wynik, raport) = _przechwyc(uruchom)
    plik = wynik[0] if isinstance(wynik, tuple) else wyjscie
    ok = os.path.exists(plik)
    return WynikKroku("pzt", ok=ok, wyjscie=plik if ok else None, raport=raport,
                      blad=None if ok else "Nie udało się utworzyć arkuszy PZT "
                                           "(czy w pliku są warstwy !tele, !trafo i layout-wzorzec „a”?).")


def _krok_opisy(opcje: Opcje, wyjscie_dir: str, orient_zest) -> WynikKroku:
    """Opisy techniczne .docx: dla każdej stacji z zestawienia osobny plik .docx z szablonu.

    Zestawienie: wskazane przez użytkownika albo zestawienie_stacji.xlsx z kroku „orientacje”.
    Numer WT (jeden wspólny) wpisywany ręcznie - gdy zestawienie go nie zawiera."""
    from . import zasoby
    szablon = opcje.opisy_szablon or zasoby.szablon_opisu_docx()
    zestawienie = opcje.opisy_zestawienie or orient_zest
    if not szablon:
        return WynikKroku("opisy", ok=False, blad="Brak szablonu opisu (.docx) - wskaż plik szablonu.")
    if not zestawienie:
        return WynikKroku("opisy", ok=False,
                          blad="Brak zestawienia - wskaż plik .xlsx albo włącz krok „rysunki stałe” "
                               "(użyte zostanie jego zestawienie_stacji.xlsx).")
    # domyślnie zapisuj opisy w FOLDERZE WSKAZANEGO szablonu (gdy użytkownik podał własny szablon);
    # dla szablonu dołączonego (z zasobów/.exe) zostaje podfolder „opisy” w katalogu wyników
    if opcje.opisy_szablon and os.path.isfile(opcje.opisy_szablon):
        wyjscie_dir = os.path.dirname(os.path.abspath(opcje.opisy_szablon))

    def uruchom():
        return mod_opisy.generuj(szablon, zestawienie, out=wyjscie_dir, wt=opcje.opisy_wt,
                                 obliczenia=opcje.opisy_obliczenia, log=print)
    try:
        (utworzone, raport) = _przechwyc(uruchom)
    except mod_opisy.BledyNosnosci as ex:      # słupy niespełniające nośności - opisów nie tworzymy
        return WynikKroku("opisy", ok=False, raport=str(ex), blad=ex.krotko)
    except ImportError:
        return WynikKroku("opisy", ok=False,
                          raport="Moduł opisów wymaga bibliotek python-docx i openpyxl "
                                 "(zainstaluj: pip install python-docx openpyxl).",
                          blad="Brak bibliotek python-docx / openpyxl.")
    pliki = [f for f in os.listdir(wyjscie_dir) if f.lower().endswith(".docx")] if os.path.isdir(wyjscie_dir) else []
    ok = bool(pliki)
    return WynikKroku("opisy", ok=ok, wyjscie=wyjscie_dir if ok else None, raport=raport,
                      blad=None if ok else "Nie utworzono żadnego opisu .docx.")


def _krok_ppw(opcje: Opcje, wyjscie: str, zestawienie_plik, orient_zest) -> WynikKroku:
    """PPW: zbiorczy opis techniczny .docx dla całego projektu (wszystkie stacje w jednym pliku).

    Zestawienie (tabela + numery stacji): wskazane przez użytkownika albo z kroku „zestawienie”.
    Miejscowości: z „zestawienie_stacji.xlsx” (wskazane albo z kroku „orientacje”). WT - ręcznie."""
    from . import zasoby
    szablon = opcje.ppw_szablon or zasoby.szablon_ppw_docx()
    zestawienie = opcje.ppw_zestawienie or zestawienie_plik
    zest_stacji = opcje.ppw_zestawienie_stacji or orient_zest
    # gdy szablon wskazany przez użytkownika -> wynik w jego folderze (jak w module Opisy)
    if opcje.ppw_szablon and os.path.isfile(opcje.ppw_szablon):
        wyjscie = os.path.join(os.path.dirname(os.path.abspath(opcje.ppw_szablon)), "PPW.docx")
    if not szablon:
        return WynikKroku("ppw", ok=False, blad="Brak szablonu PPW (.docx) - wskaż plik szablonu.")
    if not zestawienie:
        return WynikKroku("ppw", ok=False,
                          blad="Brak zestawienia - wskaż plik .xlsx z modułu „Zestawienie” "
                               "albo włącz krok „zestawienie”.")

    def uruchom():
        return mod_ppw.generuj(szablon, zestawienie, zestawienie_stacji=zest_stacji,
                               wt=opcje.ppw_wt, wyjscie=wyjscie, log=print)
    try:
        (plik, raport) = _przechwyc(uruchom)
    except ImportError:
        return WynikKroku("ppw", ok=False,
                          raport="Moduł PPW wymaga bibliotek python-docx i openpyxl "
                                 "(zainstaluj: pip install python-docx openpyxl).",
                          blad="Brak bibliotek python-docx / openpyxl.")
    ok = bool(plik) and os.path.exists(plik)
    return WynikKroku("ppw", ok=ok, wyjscie=plik if ok else None, raport=raport,
                      blad=None if ok else "Nie utworzono pliku PPW .docx.")


def _krok_tabela_projektowa(opcje: Opcje) -> WynikKroku:
    """Tabela projektowa z gotowego planu (PZT): numeracja i układ współrzędnych jak w WT."""
    from . import final as mod_final
    plik = opcje.plan
    if not plik or not os.path.isfile(plik):
        return WynikKroku("tabela_projektowa", ok=False, blad=f"Nie ma pliku planu: {plik}")
    wt = opcje.wt_plik if opcje.wt_plik and os.path.isfile(opcje.wt_plik) else None
    try:
        (cel, raport) = _przechwyc(lambda: mod_final.tabela_projektowa(
            plik, wt, adresy=opcje.adresy != "brak", log=print))
    except Exception as ex:  # noqa: BLE001
        return WynikKroku("tabela_projektowa", ok=False, blad=str(ex))
    if not wt:
        raport = (raport + "\nUwaga: bez pliku warunków technicznych - numeracja od 1, współrzędne WGS 84.").strip()
    ok = bool(cel) and os.path.isfile(cel)
    return WynikKroku("tabela_projektowa", ok=ok, wyjscie=cel if ok else None, raport=raport,
                      blad=None if ok else "Nie udało się zapisać tabeli projektowej.")


def _krok_pdf_przewieszen(opcje: Opcje) -> WynikKroku:
    """PDF z gotowego rysunku przewieszeń: „Przewieszenia ST <nr>.pdf” na stację i zbiorczy."""
    from . import final as mod_final
    plik = opcje.plan
    if not plik or not os.path.isfile(plik):
        return WynikKroku("pdf", ok=False, blad=f"Nie ma rysunku przewieszeń: {plik}")
    # zawsze folder „PDF” obok rysunku - rysunek z innego projektu nie trafi do PDF otwartego projektu
    folder = os.path.join(os.path.dirname(os.path.abspath(plik)), "PDF")
    (wynik, raport) = _przechwyc(lambda: mod_final.pdf_przewieszen(plik, folder, log=print))
    raport = (raport + "\n" + "\n".join(f"Uwaga: {u}" for u in wynik.uwagi)).strip()
    ok = bool(wynik.pliki)
    return WynikKroku("pdf", ok=ok, wyjscie=folder if ok else None, raport=raport,
                      dodatkowe=list(wynik.pliki), blad=None if ok else "Nie powstał żaden PDF.")


def _krok_pdf_ppw(opcje: Opcje) -> WynikKroku:
    """PDF z wyniku modułu PPW: dokument .docx (przez Worda) albo rysunek DXF/DWG (wszystkie arkusze
    w jednym PDF, bez layoutu-wzorca) - zawsze do folderu „PDF” obok wskazanego pliku."""
    plik = opcje.plan
    if not plik or not os.path.isfile(plik):
        return WynikKroku("pdf", ok=False, blad=f"Nie ma pliku PPW: {plik}")
    folder = os.path.join(os.path.dirname(os.path.abspath(plik)), "PDF")
    if plik.lower().endswith((".dxf", ".dwg")):
        return _krok_pdf(os.path.dirname(plik), replace(opcje, pdf_folder=folder), pliki=[plik],
                         wybierz=functools.partial(operator.ne, mod_pzt.NAZWA_WZORCA))
    if not plik.lower().endswith(".docx"):
        return WynikKroku("pdf", ok=False, blad="PDF powstaje z pliku .docx albo rysunku DXF/DWG.")
    from . import final as mod_final
    os.makedirs(folder, exist_ok=True)
    pdf = os.path.join(folder, os.path.splitext(os.path.basename(plik))[0] + ".pdf")
    try:
        mod_final.docx_do_pdf(plik, pdf)
    except Exception as ex:  # noqa: BLE001 - np. brak Worda
        return WynikKroku("pdf", ok=False, blad=f"Nie udało się zapisać PDF: {ex}")
    return WynikKroku("pdf", ok=True, wyjscie=folder, raport=f"  OK   {os.path.basename(pdf)}", dodatkowe=[pdf])


def _krok_final(opcje: Opcje, katalog: str) -> WynikKroku:
    """FINAŁ: kompletny PDF dla każdej stacji (albo jeden dla wszystkich wybranych) w folderze PDF."""
    from . import final as mod_final
    zrodla = mod_final.Zrodla(opisy=opcje.final_opisy, rysunki_stale=opcje.final_rysunki,
                              pzt=opcje.final_pzt, przewieszenia=opcje.final_przewieszenia)
    folder = opcje.pdf_folder or os.path.join(katalog, "PDF")
    nazwa = os.path.basename(os.path.normpath(katalog))

    def uruchom():
        return mod_final.zloz(zrodla, folder, mod_final.parsuj_stacje(opcje.final_stacje), opcje.final_jeden_plik,
                              nazwa_projektu=nazwa, log=print)
    (wynik, raport) = _przechwyc(uruchom)
    raport = (raport + "\n" + "\n".join(f"Uwaga: {u}" for u in wynik.uwagi)).strip()
    ok = bool(wynik.pliki)
    return WynikKroku("final", ok=ok, wyjscie=folder if ok else None, raport=raport,
                      dodatkowe=list(wynik.pliki), blad=None if ok else "Nie złożono żadnego PDF.")


def _krok_zakladki(opcje: Opcje, wyjscie: str, orient_zest) -> WynikKroku:
    """ZAKŁADKI: dla każdej stacji z zestawienia osobna strona (nr stacji / miejscowość / WT).

    Zestawienie: wskazane przez użytkownika albo „zestawienie_stacji.xlsx” z kroku „orientacje”.
    Format wyniku (przełącznik): „docx” (python-docx) albo „pdf” (czysty Python)."""
    zestawienie = opcje.zakladki_zestawienie or orient_zest
    if not zestawienie:
        return WynikKroku("zakladki", ok=False,
                          blad="Brak zestawienia - wskaż plik .xlsx (np. „zestawienie_stacji.xlsx” "
                               "z Rysunków stałych) albo włącz krok „rysunki stałe”.")
    fmt = (opcje.zakladki_format or "docx").strip().lower()
    # dopasuj rozszerzenie pliku wynikowego do wybranego formatu
    rdzen = os.path.splitext(wyjscie)[0]
    wyjscie = rdzen + "." + ("pdf" if fmt == "pdf" else "docx")
    if fmt == "pdf":      # PDF domyślnie do folderu „PDF” (wskazanego albo w katalogu wyników)
        folder = opcje.pdf_folder or os.path.join(os.path.dirname(wyjscie), "PDF")
        os.makedirs(folder, exist_ok=True)
        wyjscie = os.path.join(folder, os.path.basename(wyjscie))

    def uruchom():
        return mod_zakladki.generuj(zestawienie, wyjscie, format=fmt,
                                    wt=opcje.zakladki_wt, log=print)
    try:
        (plik, raport) = _przechwyc(uruchom)
    except ImportError:
        return WynikKroku("zakladki", ok=False,
                          raport="Format DOCX wymaga biblioteki python-docx "
                                 "(pip install python-docx) albo wybierz format PDF.",
                          blad="Brak biblioteki python-docx (format DOCX).")
    ok = bool(plik) and os.path.exists(plik)
    return WynikKroku("zakladki", ok=ok, wyjscie=plik if ok else None, raport=raport,
                      blad=None if ok else "Nie udało się utworzyć zakładek.")


def _krok_ppw_renumer(opcje: Opcje, plan: str, wyjscie: str) -> WynikKroku:
    """Renumeracja numerów rysunku w tabelkach arkuszy DXF (STACJA-ARKUSZ) + „Projekt
    wykonawczy”->„Projekt powykonawczy”. Działa na pliku opcje.ppw_renumer_dxf (lub planie)."""
    dxf = opcje.ppw_renumer_dxf or plan
    # nazwa wyniku w katalogu wyników: „!PPW <nazwa>.dxf”
    if opcje.ppw_renumer_dxf:
        wyjscie = mod_ppw.nazwa_powykonawcza(opcje.ppw_renumer_dxf, os.path.dirname(wyjscie))

    def uruchom():
        return mod_ppw.renumeruj_rysunki(dxf, wyjscie, log=print)
    (wynik, raport) = _przechwyc(uruchom)
    plik = wynik[0] if isinstance(wynik, tuple) else wyjscie
    ok = bool(plik) and os.path.exists(plik)
    return WynikKroku("ppw_renumer", ok=ok, wyjscie=plik if ok else None, raport=raport,
                      blad=None if ok else "Nie udało się przenumerować rysunków "
                                           "(czy w pliku są arkusze STACJA-ARKUSZ, np. „112-1”?).")


# ---------------------------------------------------------------------------
def main(argv=None):
    for strumien in (sys.stdout, sys.stderr):  # polskie znaki w konsoli Windows
        try:
            strumien.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(
        description="Zunifikowany generator: z jednego planu DXF tworzy przewieszenia, "
                    "zestawienie słupów i obliczenia nośności.")
    ap.add_argument("plan", help="plik planu DXF albo DWG (DWG wymaga ODA File Converter / LibreDWG)")
    ap.add_argument("--dxf", action="store_true",
                    help="zapisuj rysunki jako DXF (domyślnie DWG, gdy wykryto ODA File Converter)")
    ap.add_argument("-o", "--katalog", default=None,
                    help="katalog zapisu wyników (domyślnie obok planu)")
    ap.add_argument("--tylko", default=None, metavar="MODUŁ",
                    help="który moduł uruchomić (jeden; program nie ma łańcucha): "
                         f"{', '.join(MODULY_CLI)}")
    ap.add_argument("--adresy", default="uug,osm",
                    help="źródła nazw miejscowości/ulic: uug,osm lub 'brak' (bez internetu)")
    ap.add_argument("--obrot-od", type=float, default=45.0,
                    help="przęsła dłuższe niż ta wartość [m] rysowane pionowo (0 = tylko gdy trzeba)")
    ap.add_argument("--zostaw-puste-arkusze", action="store_true")
    ap.add_argument("--seed", type=int, default=None,
                    help="ziarno losowania kątów słupów narożnych (powtarzalne obliczenia)")
    ap.add_argument("--kabel", type=int, default=mod_obliczenia.DOMYSLNY_KABEL,
                    help="domyślny rodzaj kabla w obliczeniach (1-11)")
    ap.add_argument("--obliczenia-zestawienie", default=None,
                    help="własny plik zestawienia (.xls/.xlsx) do obliczeń - zamiast budowania z planu DXF")
    ap.add_argument("--bez-podkladu", action="store_true",
                    help="rysunki stałe (orientacje) bez pobierania podkładu mapowego z internetu")
    ap.add_argument("--pdf-stacji", action="store_true",
                    help="rysunki stałe: osobny PDF dla każdej stacji (strona na arkusz)")
    ap.add_argument("--folder-pdf", default=None, help="folder na pliki PDF (domyślnie obok rysunków)")
    ap.add_argument("--szablon-orientacji", default=None,
                    help="plik szablonu DXF dla rysunków stałych (domyślnie dołączony 'szablon.dxf')")
    ap.add_argument("--plan-slupow", default=None,
                    help="plan DXF ze słupami - źródło miejscowości dla rysunków stałych "
                         "(wiązanie z szablonem po numerze stacji trafo; domyślnie plan wejściowy)")
    ap.add_argument("--zasiegi", default=None,
                    help="rysunki stałe: plik DXF z zasięgami stacji trafo (np. plik PZT) - dla szablonu "
                         "bez stacji; zasięgi i odnośniki STACJA TRAFO są brane z tego pliku")
    ap.add_argument("--pzt-wzorzec", default=None,
                    help="plik DXF z layoutem-wzorcem „a” dla arkuszy PZT (domyślnie plan wejściowy)")
    ap.add_argument("--pzt-zaklad", type=float, default=50.0,
                    help="arkusze PZT: wspólny odcinek trasy sąsiednich arkuszy [m] (domyślnie 50)")
    ap.add_argument("--wt", default=None,
                    help="plik Warunków Technicznych (.xls/.xlsx) - miejscowości słupów wg zasięgu "
                         "stacji trafo (zamiast geokodowania; współrzędne PUWG2000 lub WGS84)")
    ap.add_argument("--opisy-szablon", default=None,
                    help="szablon .docx dla opisów technicznych (domyślnie dołączony szablon_opisu.docx)")
    ap.add_argument("--opisy-zestawienie", default=None,
                    help="plik .xlsx z danymi do opisów (domyślnie zestawienie_stacji.xlsx z rysunków stałych)")
    ap.add_argument("--opisy-wt", default="",
                    help="numer warunków technicznych (WT) do opisów - jeden wspólny, wpisywany ręcznie")
    ap.add_argument("--opisy-obliczenia", default=None,
                    help="opcjonalny .xlsx z obliczeniami nośności - dołącza tabelę do opisów")
    ap.add_argument("--ppw-szablon", default=None,
                    help="szablon .docx dla PPW (zbiorczy opis; domyślnie dołączony „PPW miński szablon.docx”)")
    ap.add_argument("--ppw-zestawienie", default=None,
                    help="plik .xls/.xlsx z modułu „zestawienie” dla PPW (domyślnie z kroku „zestawienie”)")
    ap.add_argument("--ppw-zestawienie-stacji", default=None,
                    help="„zestawienie_stacji.xlsx” z Rysunków stałych - miejscowości do PPW")
    ap.add_argument("--ppw-wt", default="", help="numer warunków technicznych (WT) do PPW - ręcznie")
    ap.add_argument("--zakladki-zestawienie", default=None,
                    help="plik .xlsx z danymi do zakładek (domyślnie zestawienie_stacji.xlsx z rysunków stałych)")
    ap.add_argument("--zakladki-format", choices=("docx", "pdf"), default="docx",
                    help="format wyniku zakładek: docx (domyślnie) albo pdf")
    ap.add_argument("--zakladki-wt", default="",
                    help="numer warunków technicznych (WT) do zakładek - jeden wspólny, wpisywany ręcznie")
    ap.add_argument("--ppw-renumeruj", default=None, metavar="DXF",
                    help="renumeracja numerów rysunku w tabelkach arkuszy DXF (STACJA-ARKUSZ) + "
                         "„Projekt wykonawczy”->„Projekt powykonawczy”; podaj plik DXF (np. PZT)")
    a = ap.parse_args(argv)

    # --ppw-renumeruj: tryb samej renumeracji DXF (nie wymaga planu ani innych kroków)
    if a.ppw_renumeruj:
        wybrane = ("ppw_renumer",)
    else:
        modul = (a.tylko or "").strip().lower()
        if not modul:
            ap.error(f"podaj moduł: --tylko <{'|'.join(MODULY_CLI)}>")
        if modul not in MODULY_CLI:
            ap.error(f"nieznany moduł: {modul} (dozwolone: {', '.join(MODULY_CLI)}; "
                     "jedno uruchomienie = jeden moduł)")
        wybrane = (modul,)

    opcje = Opcje(plan=a.plan, katalog=a.katalog, kroki=wybrane, adresy=a.adresy,
                  obrot_od=a.obrot_od, zostaw_puste_arkusze=a.zostaw_puste_arkusze,
                  seed=a.seed, kabel=a.kabel, obliczenia_zestawienie=a.obliczenia_zestawienie,
                  orient_podklad=not a.bez_podkladu, orient_pdf=a.pdf_stacji, pdf_folder=a.folder_pdf,
                  orient_szablon=a.szablon_orientacji, orient_plan_slupow=a.plan_slupow,
                  orient_zasiegi=a.zasiegi,
                  pzt_wzorzec=a.pzt_wzorzec, pzt_zaklad=a.pzt_zaklad, wt_plik=a.wt,
                  opisy_szablon=a.opisy_szablon, opisy_zestawienie=a.opisy_zestawienie,
                  opisy_wt=a.opisy_wt, opisy_obliczenia=a.opisy_obliczenia,
                  ppw_szablon=a.ppw_szablon, ppw_zestawienie=a.ppw_zestawienie,
                  ppw_zestawienie_stacji=a.ppw_zestawienie_stacji, ppw_wt=a.ppw_wt,
                  zakladki_zestawienie=a.zakladki_zestawienie, zakladki_format=a.zakladki_format,
                  zakladki_wt=a.zakladki_wt,
                  ppw_renumer_dxf=a.ppw_renumeruj, eksport_dwg=not a.dxf, log=print)
    try:
        wynik = uruchom(opcje)
    except (FileNotFoundError, mod_dwg.BrakKonwertera) as ex:
        print(f"BŁĄD: {ex}", file=sys.stderr)
        return 1

    print("\n" + "=" * 60)
    print("PODSUMOWANIE")
    for k in wynik.kroki:
        stan = "OK   " if k.ok else "BŁĄD "
        print(f"  [{stan}] {k.nazwa:<14} {k.wyjscie or k.blad or ''}")
    return 0 if wynik.ok else 1


if __name__ == "__main__":
    sys.exit(main())
