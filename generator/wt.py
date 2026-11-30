#!/usr/bin/env python3
"""Odczyt pliku Warunków Technicznych (WT) i ustalanie miejscowości stacji z WT.

Plik WT (załącznik do umowy) to tabela słupów energetycznych wykorzystywanych do
podwieszenia światłowodu. Dla każdego słupa zawiera m.in.:

    Nr słupa | Rejon Energetyczny | Gmina | Miejscowość | Lokalizacja, ulica | współrzędne

Współrzędne mogą być podane w układzie PUWG 2000 (PL-2000) albo w WGS84 (stopnie) -
program rozpoznaje układ po zakresie wartości i w razie potrzeby przelicza WGS84 -> PL-2000.

Obsługiwane rodzaje tabel (rozpoznawane po zawartości, nie po nazwie pliku):
  * zestawienie uproszczone (.xls/.xlsx, arkusz „Summary”; nagłówek pod tytułem),
  * zestawienie rozbudowane (.xlsx, arkusz „Zał.1”; współrzędne zapisane jako TEKST),
  * tabela projektowa (.xlsx; współrzędne GPS w WGS84, też w zapisie stopnie/minuty/sekundy),
  * skoroszyt WT od operatora (osobny arkusz na każdy numer WT) - czytane są WSZYSTKIE arkusze,
  * sama lista współrzędnych bez kolumny „Miejscowość” (np. arkusz „Złożone warunki”) - wystarcza
    do kontroli zakresu; nazwy miejscowości trzeba wtedy ustalić inaczej (geokodowanie).
Plik WT NIE zawiera numeru stacji trafo - przypisanie słup WT -> stacja robimy przestrzennie
na podstawie rysunku DXF (patrz miejscowosci_stacji_z_wt).

Odczyt .xls/.xlsx bez bibliotek zewnętrznych - przez czytniki z modułu obliczenia.
"""
from __future__ import annotations

import math
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field

try:
    from . import obliczenia as _obl
    from . import orientacje as _ori
except ImportError:  # bezpośrednie uruchomienie
    import obliczenia as _obl
    import orientacje as _ori


# nagłówki rozpoznawane dla pól WT (po normalizacji do ascii/małych liter)
_H_MIEJSCOWOSC = "miejscowosc"       # początek nagłówka („Miejscowość”, „Miejscowość ”…)
_H_ULICA = ("lokalizacja, ulica", "lokalizacja ulica", "ulica", "lokalizacja")
_H_NR = ("nr slupa", "numer slupa", "numer", "lp")      # od najlepszego; kropki pomijane („L.p.”)
_RE_DMS = re.compile(r"""^(\d{1,3})\s*[°d]\s*(\d{1,2})\s*['′]\s*(\d{1,2}(?:[.,]\d+)?)\s*["″]?\s*[NE]?$""", re.I)


def _ascii(s) -> str:
    tr = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")
    return str(s or "").translate(tr).strip().lower()


def _naglowek(s) -> str:
    return " ".join(_ascii(s).replace(".", " ").split()).replace("l p", "lp")


def _liczba(v):
    """Wartość komórki jako liczba albo None: tabele WT bywają zapisane tekstem („5787495,12”,
    „5 787 495.12”), a współrzędne GPS także w stopniach/minutach/sekundach (52°13'50.588" N)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if not isinstance(v, str):
        return None
    t = v.strip()
    m = _RE_DMS.match(t)
    if m:
        return int(m.group(1)) + int(m.group(2)) / 60 + float(m.group(3).replace(",", ".")) / 3600
    t = t.replace("\xa0", "").replace(" ", "").replace(",", ".")
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?", t):       # „05-0729” itp. to nie współrzędne
        return None
    return float(t)


@dataclass
class SlupWT:
    x: float            # easting PL-2000 (jak w DXF: X ~ 7.5 mln dla strefy 7)
    y: float            # northing PL-2000 (Y ~ 5.8 mln)
    miejscowosc: str    # "" - tabela bez miejscowości (sama lista współrzędnych) albo pusta komórka
    ulica: str = ""
    gmina: str = ""     # kolumna „Gmina” (zestawienie rozbudowane WT)
    nr: str = ""
    arkusz: str = ""    # arkusz skoroszytu (skoroszyt operatora: arkusz = numer WT)
    uklad: str = "pl2000"   # układ współrzędnych w tabeli WT: "pl2000" albo "wgs84"
    lp: int = 0             # kolejny numer w tabeli WT (1, 2, …)


# ---------------------------------------------------------------------------
# Rozpoznanie kolumn współrzędnych i układu (PL-2000 vs WGS84)
# ---------------------------------------------------------------------------
def _czy_pl2000_easting(v) -> bool:
    """Easting PL-2000: strefa 5-8 w milionach, reszta blisko false easting 500 000."""
    if not isinstance(v, (int, float)) or v <= 0:
        return False
    zone = int(v // 1_000_000)
    if zone not in (5, 6, 7, 8):
        return False
    # po odjęciu prefiksu strefy i false easting (500 km) odległość od południka osiowego
    # mieści się w ~±170 km (strefa PL-2000 jest szeroka na 3°)
    reszta = v - zone * 1_000_000 - 500_000
    return -170_000 <= reszta <= 170_000


def _czy_pl2000_northing(v) -> bool:
    """Northing PL-2000 (GRS80): ~1 500 000 .. 9 000 000, ale NIE wpada w okno eastingu."""
    return isinstance(v, (int, float)) and 1_000_000 <= v <= 9_000_000 and not _czy_pl2000_easting(v)


def _czy_wgs_lat(v) -> bool:
    return isinstance(v, (int, float)) and 49.0 <= v <= 55.0


def _czy_wgs_lon(v) -> bool:
    return isinstance(v, (int, float)) and 14.0 <= v <= 24.5


def _wykryj_kolumny_wsp(rows, kol_startowe):
    """Zwraca (idx_x, idx_y, uklad) gdzie uklad in {'pl2000','wgs84'} albo None.

    rows - lista wierszy (lista komórek). kol_startowe - kolumny-kandydaci na współrzędne.
    Rozpoznajemy po zawartości (zakresy wartości), bo nagłówek bywa scalony/pusty."""
    # zbierz wartości liczbowe per kolumna
    kolumny = {}
    for r in rows:
        for c in kol_startowe:
            wartosc = _liczba(r[c]) if c < len(r) else None
            if wartosc is not None:
                kolumny.setdefault(c, []).append(wartosc)
    kolumny = {c: v for c, v in kolumny.items() if len(v) >= 3}
    if len(kolumny) < 2:
        return None

    def ocena(vals, test):
        return sum(1 for v in vals for t in [test(v)] if t) / len(vals)

    east = [c for c, v in kolumny.items() if ocena(v, _czy_pl2000_easting) > 0.8]
    north = [c for c, v in kolumny.items() if ocena(v, _czy_pl2000_northing) > 0.8]
    if east and north:
        return east[0], north[0], "pl2000"
    lat = [c for c, v in kolumny.items() if ocena(v, _czy_wgs_lat) > 0.8]
    lon = [c for c, v in kolumny.items() if ocena(v, _czy_wgs_lon) > 0.8]
    if lat and lon:
        # x = lon, y = lat (przeliczymy niżej)
        return lon[0], lat[0], "wgs84"
    return None


# ---------------------------------------------------------------------------
# Odczyt pliku WT
# ---------------------------------------------------------------------------
def _wiersze_z_arkusza(cells):
    """Zamienia słownik {(r,c): v} (z czytaj_xls) na listę wierszy (lista komórek)."""
    if not cells:
        return []
    maxr = max(r for r, _ in cells)
    maxc = max(c for _, c in cells)
    return [[cells.get((r, c)) for c in range(maxc + 1)] for r in range(maxr + 1)]


def _wczytaj_arkusze(sciezka):
    """Lista (nazwa, wiersze) z pliku .xls/.xlsx - przez czytniki modułu obliczenia."""
    with open(sciezka, "rb") as f:
        head = f.read(8)
    if head[:2] == b"PK":                       # .xlsx (ZIP/OOXML)
        arkusze = _obl.czytaj_xlsx(sciezka)
    else:                                        # .xls (OLE2/BIFF8)
        arkusze = _obl.czytaj_xls(sciezka)
    out = []
    for nazwa, cells in arkusze:
        out.append((nazwa, _wiersze_z_arkusza(cells)))
    return out


def wczytaj_wt(sciezka):
    """Czyta plik WT. Zwraca listę SlupWT (współrzędne w PL-2000, jak w DXF).

    Rozpoznaje kolumny po nagłówkach (Miejscowość / ulica) i współrzędne po zawartości;
    gdy współrzędne są w WGS84 - przelicza na PL-2000. Czyta wszystkie arkusze z tabelą słupów
    (ten sam słup z kilku arkuszy liczony raz). Arkusze bez kolumny „Miejscowość” są używane tylko,
    gdy żaden inny jej nie ma - a wtedy, jeśli są, tylko te z „warunk” w nazwie (obok nich bywają
    np. współrzędne tras zaprojektowanych, które warunkami nie są)."""
    arkusze = _wczytaj_arkusze(sciezka)
    wybrane = [(n, s) for n, s in ((n, _slupy_z_wierszy(r)) for n, r in arkusze) if s]
    if not wybrane:
        same = [(n, s) for n, s in ((n, _slupy_z_wierszy(r, False)) for n, r in arkusze) if s]
        wybrane = [(n, s) for n, s in same if "warunk" in _ascii(n)] or same
    wynik, widziane = [], set()
    for nazwa, slupy in wybrane:
        for s in slupy:
            klucz = (round(s.x, 1), round(s.y, 1))
            if klucz not in widziane:
                widziane.add(klucz)
                s.arkusz = nazwa
                wynik.append(s)
                s.lp = len(wynik)
    if not wynik:
        raise ValueError(f"W pliku WT „{sciezka}” nie znaleziono słupów ze współrzędnymi "
                         "(tabela ze współrzędnymi PUWG 2000 lub WGS84).")
    return wynik


def plik_adresow_wt(wt_plik: str) -> str:
    """Plik WT z adresami słupów: „…_rozbudowana.xlsx” obok wskazanego pliku (ma też gminę),
    a gdy go nie ma - sam wskazany plik (np. „…_uproszczona.xls”)."""
    folder, nazwa = os.path.split(wt_plik)
    rdzen = re.sub(r"_(uproszczona|rozbudowana|tabela_projektowa)$", "", os.path.splitext(nazwa)[0], flags=re.I)
    rozb = os.path.join(folder, rdzen + "_rozbudowana.xlsx")
    return rozb if os.path.isfile(rozb) else wt_plik


def adresy_z_wt(wt_plik: str) -> list:
    """Słupy WT z adresem (miejscowość, ulica, gmina) - do tabeli projektowej zamiast geokodowania."""
    return [s for s in wczytaj_wt(plik_adresow_wt(wt_plik)) if s.miejscowosc or s.ulica]


def _znajdz_wiersz_naglowka(rows):
    """Indeks wiersza nagłówka = pierwszy wiersz zawierający 'Miejscowość'."""
    for i, r in enumerate(rows[:20]):
        if any(_ascii(v).startswith(_H_MIEJSCOWOSC) for v in r):
            return i
    return None


def _slupy_z_wierszy(rows, wymagaj_miejscowosci=True):
    i_hdr = _znajdz_wiersz_naglowka(rows)
    if i_hdr is None:
        if wymagaj_miejscowosci:
            return []
        # sama lista współrzędnych: nagłówek (jeśli jest) po kolumnie numeru, kandydaci to wszystkie kolumny
        i_hdr = next((i for i, r in enumerate(rows[:20]) if any(_naglowek(v) in _H_NR for v in r)), -1)
    naglowek = [_naglowek(v) for v in rows[i_hdr]] if i_hdr >= 0 else []
    i_miejsc = next((j for j, h in enumerate(naglowek) if h.startswith(_H_MIEJSCOWOSC)), None)
    i_ulica = next((j for j, h in enumerate(naglowek) if h in _H_ULICA), None)
    i_nr = next((naglowek.index(h) for h in _H_NR if h in naglowek), None)
    i_gmina = next((j for j, h in enumerate(naglowek) if h == "gmina"), None)
    dane = rows[i_hdr + 1:]
    # kolumny-kandydaci na współrzędne: wszystkie na prawo od miejscowości (oraz ulicy)
    start = max((x for x in (i_miejsc, i_ulica, i_gmina) if x is not None), default=-1) + 1
    maxc = max((len(r) for r in dane), default=0)
    wykr = _wykryj_kolumny_wsp(dane, list(range(start, maxc)))
    if wykr is None:
        return []
    ix, iy, uklad = wykr

    def tekst(r, j):
        if j is None or j >= len(r) or r[j] is None:
            return ""
        if isinstance(r[j], float) and r[j].is_integer():     # „2.0” z Excela to numer 2
            return str(int(r[j]))
        t = str(r[j]).strip()
        return "" if t == "-" else t

    slupy = []
    for r in dane:
        if ix >= len(r) or iy >= len(r):
            continue
        vx, vy = _liczba(r[ix]), _liczba(r[iy])
        if vx is None or vy is None:
            continue
        if uklad == "wgs84":
            if not (_czy_wgs_lon(vx) and _czy_wgs_lat(vy)):     # np. suma w stopce tabeli
                continue
            lon, lat = vx, vy
            zone = _strefa_z_lon(lon)
            x, y = _ori.wgs84_to_pl2000(lat, lon, zone)   # (easting, northing)
        else:
            if not (_czy_pl2000_easting(vx) or _czy_pl2000_easting(vy)):
                continue
            x, y = _os_easting_northing(vx, vy)
        # słup bez miejscowości zostaje: liczy się w kontroli zakresu, nazwy biorą tylko te z nazwą
        slupy.append(SlupWT(x=x, y=y, miejscowosc=tekst(r, i_miejsc), ulica=tekst(r, i_ulica), nr=tekst(r, i_nr),
                            uklad=uklad, gmina=tekst(r, i_gmina)))
    return slupy


def _os_easting_northing(a, b):
    """Zwraca (easting, northing) PL-2000 z pary (a, b) niezależnie od kolejności kolumn."""
    if _czy_pl2000_easting(a) and _czy_pl2000_northing(b):
        return a, b
    if _czy_pl2000_easting(b) and _czy_pl2000_northing(a):
        return b, a
    # awaryjnie: większa z wartości ~7-8 mln bywa eastingiem (strefa 7/8), mniejsza northingiem
    return (a, b) if a >= b else (b, a)


def _strefa_z_lon(lon):
    """Strefa PL-2000 z długości geograficznej (południki osiowe 15/18/21/24)."""
    poludniki = {15: 5, 18: 6, 21: 7, 24: 8}
    najbl = min(poludniki, key=lambda m: abs(m - lon))
    return poludniki[najbl]


# ---------------------------------------------------------------------------
# Wspólne: rysunek (trasa !tele, zasięgi !trafo) i szukanie słupów WT
# ---------------------------------------------------------------------------
def _modul_pzt():
    try:
        from . import pzt as _pzt
    except ImportError:
        import pzt as _pzt
    return _pzt


def _szukacz(punkty, tol):
    """Funkcja pt -> najbliższy obiekt z `punkty` (mających .x, .y) w promieniu `tol` albo None.
    Indeks w siatce o boku ~tol - szybkie szukanie także dla tysięcy słupów."""
    siatka = defaultdict(list)
    bok = max(tol, 1.0)
    for s in punkty:
        siatka[(round(s.x / bok), round(s.y / bok))].append(s)

    def najblizszy(pt):
        gx, gy = round(pt[0] / bok), round(pt[1] / bok)
        best, bd = None, tol
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for s in siatka.get((gx + dx, gy + dy), ()):
                    d = math.hypot(s.x - pt[0], s.y - pt[1])
                    if d <= bd:
                        best, bd = s, d
        return best
    return najblizszy


def _poligony_stacji(we, ostrzezenia):
    """({nr stacji: [poligony !trafo]}, {nr: pełne oznaczenie}) - numer z nazwy warstwy
    !trafo_<nr> albo z opisu STACJA TRAFO leżącego w poligonie."""
    _pzt = _modul_pzt()
    _pzt.sprawdz_prefiksy_stacji(we)        # 05-0073 i 09-0073 w jednym planie - nie zgadujemy
    oznaczenia = {_pzt._norm_nr(nr): nr for nr, _ in we.stacje}
    poligony_stacji = defaultdict(list)
    for (_w, pts, _uchwyt), nr in zip(we.poligony, _pzt.numery_poligonow(we, oznaczenia, ostrzezenia)):
        nr = _pzt._norm_nr(nr) if nr else None
        if nr:
            poligony_stacji[nr].append(pts)
    return poligony_stacji, oznaczenia


# ---------------------------------------------------------------------------
# Miejscowości stacji z WT (przypisanie przez !tele w zasięgu !trafo)
# ---------------------------------------------------------------------------
def miejscowosci_stacji_z_wt(dxf_path, wt_path, tol=3.0, log=print):
    """Zwraca ({nr_stacji: [miejscowości...]}, ostrzeżenia[]) ustalone z pliku WT.

    Dla każdej stacji: bierzemy WIERZCHOŁKI polilinii !tele leżące w jej poligonie !trafo
    (odporne na poszerzony poligon), dopasowujemy do nich najbliższe słupy z WT (tol = `tol` m)
    i zbieramy ich miejscowości. Lista posortowana malejąco wg liczby trafień.

    Gdy dla stacji nie uda się dopasować ŻADNEGO słupa WT - zgłaszamy to głośno w ostrzeżeniach
    (fallback na geokodowanie wykonuje warstwa wyżej)."""
    slupy_wt = [s for s in wczytaj_wt(wt_path) if s.miejscowosc]
    if not slupy_wt:
        return {}, [f"Tabela WT „{os.path.basename(wt_path)}” nie ma miejscowości (sama lista współrzędnych) - "
                    "nazwy trzeba ustalić inaczej."]

    # poligony !trafo i trasy !tele z DXF (ten sam parser co PZT; layout-wzorzec „a” niepotrzebny)
    _pzt = _modul_pzt()
    we = _pzt.wczytaj(dxf_path, wzorzec=False)
    najblizszy_slup = _szukacz(slupy_wt, tol)

    # poligony per stacja (po numerze z nazwy warstwy !trafo_<nr> albo z opisu STACJA TRAFO)
    ostrzezenia = []
    poligony_stacji, oznaczenia = _poligony_stacji(we, ostrzezenia)

    wynik = {}
    for nr, polys in poligony_stacji.items():
        liczby = {}
        trafien = 0
        for poly in polys:
            for pts in we.trasy:
                for wx, wy in pts:                       # WIERZCHOŁKI !tele
                    if not _pzt.w_poligonie((wx, wy), poly):
                        continue
                    s = najblizszy_slup((wx, wy))
                    if s is not None:
                        liczby[s.miejscowosc] = liczby.get(s.miejscowosc, 0) + 1
                        trafien += 1
        if liczby:
            wynik[nr] = [m for m, _c in sorted(liczby.items(), key=lambda kv: (-kv[1], kv[0]))]
        else:
            ozn = oznaczenia.get(nr, nr)
            ostrzezenia.append(
                f"Stacja {ozn}: NIE dopasowano żadnego słupa z WT do wierzchołków !tele w jej zasięgu "
                f"(tolerancja {tol:.0f} m) - sprawdź układ współrzędnych w WT i zasięg !trafo.")
    return wynik, ostrzezenia


# ---------------------------------------------------------------------------
# Kontrola zakresu: czy słupy z WT to słupy tego planu
# ---------------------------------------------------------------------------
PROG_PLANU = 0.8        # min. część słupów planu, które mają odpowiednik w WT
PROG_WT_POZA = 0.1      # maks. część słupów WT, które mogą leżeć poza trasą planu
POZA_ZASIEGAMI = "(poza zasięgami !trafo)"


@dataclass
class _Pkt:
    x: float
    y: float
    stacja: str | None = None


@dataclass
class PokrycieWT:
    """Porównanie słupów planu (wierzchołki !tele) ze słupami z pliku WT.

    Kilka słupów planu bez WT jest normalne (np. słupy wyłączone z numeracji WT); niezgodność
    zgłaszamy, gdy WT obejmuje wyraźnie mniej niż plan, ma słupy poza trasą planu albo cała
    stacja nie ma żadnego słupa w WT - typowo WT z innego projektu albo plan zmieniony po WT."""
    plik_wt: str
    tol: float
    slupy_planu: int = 0
    dopasowane: int = 0
    bez_wt: list = field(default_factory=list)      # [(x, y, oznaczenie stacji|None)] słupy planu bez WT
    slupy_wt: int = 0
    wt_poza: list = field(default_factory=list)     # [SlupWT] słupy WT daleko od trasy planu
    pominiete_arkusze: list = field(default_factory=list)   # arkusze skoroszytu bez słupów na tej trasie
    stacje: dict = field(default_factory=dict)      # {oznaczenie stacji: (słupów w planie, w tym w WT)}

    @property
    def udzial_planu(self) -> float:
        return self.dopasowane / self.slupy_planu if self.slupy_planu else 0.0

    @property
    def udzial_wt_poza(self) -> float:
        return len(self.wt_poza) / self.slupy_wt if self.slupy_wt else 0.0

    @property
    def stacje_bez_wt(self) -> list:
        return [s for s, (n, d) in self.stacje.items() if s != POZA_ZASIEGAMI and n >= 3 and d == 0]

    @property
    def niezgodne(self) -> bool:
        if not self.slupy_planu:
            return False
        return (self.udzial_planu < PROG_PLANU or self.udzial_wt_poza > PROG_WT_POZA
                or bool(self.stacje_bez_wt))

    def opis(self, maks: int = 10) -> str:
        nazwa = os.path.basename(self.plik_wt)
        if not self.slupy_planu:
            return f"Zakres WT ({nazwa}): w planie nie ma tras !tele - nie sprawdzono."
        linie = [("UWAGA: zakres warunków technicznych (WT) NIE pokrywa się z planem"
                  if self.niezgodne else "Zakres warunków technicznych (WT) zgodny z planem")
                 + f" - {nazwa} (tolerancja {self.tol:g} m):",
                 f"  słupy planu znalezione w WT: {self.dopasowane} z {self.slupy_planu} "
                 f"({self.udzial_planu:.0%})",
                 f"  słupy z WT poza trasą planu: {len(self.wt_poza)} z {self.slupy_wt}"]
        if self.pominiete_arkusze:
            linie.append("  pominięte arkusze WT (inne zadania, żaden słup nie leży na trasie): "
                         + ", ".join(re.sub(r"_x[0-9A-Fa-f]{4}_", " ", a)[:30] for a in self.pominiete_arkusze))
        if any(s != POZA_ZASIEGAMI for s in self.stacje):
            st = [f"{s}: {d}/{n}" + (" - BRAK w WT" if s in self.stacje_bez_wt else "")
                  for s, (n, d) in sorted(self.stacje.items(), key=lambda kv: (kv[0] == POZA_ZASIEGAMI, kv[0]))]
            linie.append("  stacje (słupy w WT / w planie): " + ", ".join(st))
        if self.bez_wt:
            pk = [f"x={x:.1f} y={y:.1f}" + (f" (st. {s})" if s else "") for x, y, s in self.bez_wt[:maks]]
            linie.append("  słupy planu bez WT: " + "; ".join(pk) + ("; …" if len(self.bez_wt) > maks else ""))
        if self.wt_poza:
            pk = [f"nr {s.nr or '?'}" + (f" {s.miejscowosc}" if s.miejscowosc else "") for s in self.wt_poza[:maks]]
            linie.append("  słupy WT poza planem: " + "; ".join(pk) + ("; …" if len(self.wt_poza) > maks else ""))
        return "\n".join(linie)


def pokrycie_wt(dxf_path, wt_path, tol=5.0) -> PokrycieWT:
    """Porównuje słupy planu (wierzchołki polilinii !tele) ze słupami z pliku WT.

    Słup planu ma odpowiednik w WT, gdy słup WT leży w promieniu `tol` m (5 m - jak scalanie
    błędnych klików w Generatorze WT). Słupy planu są przypisywane do stacji po zasięgach !trafo."""
    slupy_wt = wczytaj_wt(wt_path)
    _pzt = _modul_pzt()
    we = _pzt.wczytaj(dxf_path, wzorzec=False)
    wynik = PokrycieWT(wt_path, tol, slupy_wt=len(slupy_wt))
    unikalne = {}
    for pts in we.trasy:
        for x, y in pts:                     # wspólne wierzchołki polilinii liczone raz
            unikalne.setdefault((round(x, 1), round(y, 1)), _Pkt(x, y))
    slupy = list(unikalne.values())
    if not slupy:
        return wynik
    poligony, oznaczenia = _poligony_stacji(we, [])
    for s in slupy:
        for nr, polys in poligony.items():
            if any(_pzt.w_poligonie((s.x, s.y), p) for p in polys):
                s.stacja = oznaczenia.get(nr, nr)
                break
    w_wt = _szukacz(slupy_wt, tol)
    for s in slupy:
        jest = w_wt((s.x, s.y)) is not None
        klucz = s.stacja or POZA_ZASIEGAMI
        n, d = wynik.stacje.get(klucz, (0, 0))
        wynik.stacje[klucz] = (n + 1, d + (1 if jest else 0))
        if jest:
            wynik.dopasowane += 1
        else:
            wynik.bez_wt.append((s.x, s.y, s.stacja))
    wynik.slupy_planu = len(slupy)
    w_planie = _szukacz(slupy, tol)
    # skoroszyt z kilkoma numerami WT: arkusze innych zadań nie świadczą o niezgodności z tym planem
    arkusze = {s.arkusz for s in slupy_wt}
    trafione = {s.arkusz for s in slupy_wt if w_planie((s.x, s.y)) is not None}
    if len(arkusze) > 1 and trafione:
        wynik.pominiete_arkusze = sorted(arkusze - trafione)
        slupy_wt = [s for s in slupy_wt if s.arkusz in trafione]
        wynik.slupy_wt = len(slupy_wt)
    wynik.wt_poza = [s for s in slupy_wt if w_planie((s.x, s.y)) is None]
    return wynik


# ---------------------------------------------------------------------------
# Słupy projektu (ponumerowane) bez pokrycia w WT
# ---------------------------------------------------------------------------
@dataclass
class Nadprogramowy:
    """Ponumerowany słup projektu, przy którym nie ma żadnego słupa z WT."""
    stacja: str
    obwod: int
    nr: str
    x: float
    y: float
    najblizszy_wt: str = ""         # numer najbliższego słupa WT
    odleglosc: float = 0.0          # do najbliższego słupa WT [m]
    poza_liniami: bool = False      # słup bez połączenia z linią !tele (samotny znacznik)

    @property
    def etykieta(self) -> str:
        return f"{self.stacja} obw. {self.obwod} słup {self.nr}"


@dataclass
class SlupyBezWT:
    """Porównanie słupów, które dostały numer (trafiają do zestawienia, PZT i PPW), ze słupami WT.

    Nadprogramowy słup (w projekcie, a nie w WT) to błąd - na taki słup nie ma warunków.
    Słup WT nieużyty w projekcie to zwykle świadoma rezygnacja - tylko informacja."""
    plik_wt: str
    tol: float
    slupow: int = 0                                     # ponumerowanych słupów projektu
    slupow_wt: int = 0
    nadprogramowe: list = field(default_factory=list)   # [Nadprogramowy]
    niewykorzystane: list = field(default_factory=list) # [SlupWT]

    def opis(self, maks: int = 20) -> str:
        linie = []
        if self.nadprogramowe:
            linie.append(f"!!! UWAGA: SŁUPY BEZ POKRYCIA W WT ({len(self.nadprogramowe)}) - "
                         "w projekcie, a nie ma ich w warunkach technicznych !!!")
            for s in self.nadprogramowe[:maks]:
                linie.append(f"    {s.etykieta:28} x={s.x:.1f} y={s.y:.1f}  (najbliższy słup WT: "
                             f"nr {s.najblizszy_wt or '?'}, {s.odleglosc:.0f} m)"
                             + ("  - poza liniami !tele" if s.poza_liniami else ""))
            if len(self.nadprogramowe) > maks:
                linie.append(f"    … i {len(self.nadprogramowe) - maks} więcej")
        linie.append(f"Słupy projektu a WT ({os.path.basename(self.plik_wt)}): w projekcie {self.slupow}, "
                     f"w WT {self.slupow_wt}, bez pokrycia w WT {len(self.nadprogramowe)}")
        if self.niewykorzystane:
            pk = [f"nr {s.nr or '?'}" + (f" {s.miejscowosc}" if s.miejscowosc else "")
                  + (f" ({s.ulica})" if s.ulica else "") for s in self.niewykorzystane[:maks]]
            linie.append(f"  słupy WT niewykorzystane w projekcie ({len(self.niewykorzystane)}): "
                         + "; ".join(pk) + ("; …" if len(self.niewykorzystane) > maks else ""))
        return "\n".join(linie)


def slupy_bez_wt(dxf_path, wt_path, tol=5.0) -> SlupyBezWT:
    """Numeruje słupy planu tak jak moduł Numeracja i sprawdza, czy każdy ponumerowany słup ma
    słup WT w promieniu `tol` m (współrzędne WT pochodzą z tych samych słupów - zwykle < 1 m)."""
    try:
        from .numeruj_slupy.model import wczytaj as _wczytaj_model
        from .numeruj_slupy.numeracja import numeruj as _numeruj
    except ImportError:
        from numeruj_slupy.model import wczytaj as _wczytaj_model
        from numeruj_slupy.numeracja import numeruj as _numeruj
    slupy_wt = wczytaj_wt(wt_path)
    model = _wczytaj_model(dxf_path)
    obwody, _log = _numeruj(model)
    wynik = SlupyBezWT(wt_path, tol)
    projekt = []                                        # (indeks, stacja, obwód, numer)
    for ob in obwody:
        for i, nr in ob["slupy"].items():
            projekt.append((i, ob["stacja"], ob["nr_obwodu"], str(nr)))
    wynik.slupow = len(projekt)
    if not projekt:
        wynik.slupow_wt = len(slupy_wt)
        return wynik
    pkt = [_Pkt(*model.slupy[i]["p"][:2]) for i, *_ in projekt]
    # skoroszyt z kilkoma numerami WT: liczą się arkusze, które mają słupy tego projektu
    w_projekcie = _szukacz(pkt, tol)
    arkusze = {s.arkusz for s in slupy_wt}
    trafione = {s.arkusz for s in slupy_wt if w_projekcie((s.x, s.y)) is not None}
    if len(arkusze) > 1 and trafione:
        slupy_wt = [s for s in slupy_wt if s.arkusz in trafione]
    wynik.slupow_wt = len(slupy_wt)
    w_wt = _szukacz(slupy_wt, tol)
    for (i, st, obw, nr), p in zip(projekt, pkt):
        if w_wt((p.x, p.y)) is not None:
            continue
        najbl = min(slupy_wt, key=lambda s: math.hypot(s.x - p.x, s.y - p.y), default=None)
        wynik.nadprogramowe.append(Nadprogramowy(
            st, obw, nr, p.x, p.y, najbl.nr if najbl else "",
            math.hypot(najbl.x - p.x, najbl.y - p.y) if najbl else 0.0,
            poza_liniami=not model.polaczenia.get(i)))
    wynik.niewykorzystane = [s for s in slupy_wt if w_projekcie((s.x, s.y)) is None]
    return wynik
