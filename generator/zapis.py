"""Zapis wyniku do DXF (AutoCAD 2013, AC1027) z użyciem nagłówka/tabel/stylów z pliku szablonu.

Z szablonu usuwane są wszystkie obiekty rysunkowe i bloki (poza przestrzeniami modelu/papieru),
a następnie dopisywane są nowe encje z nowymi uchwytami (handle).
"""
from __future__ import annotations

import math
from functools import lru_cache
from decimal import ROUND_HALF_UP, Decimal

try:
    from .dxfio import fmt, get, getf, join_entities, read_tags, split_entities, split_sections, write_tags
    from .rysunek import Rysunek, szer_tekstu
except ImportError:
    from dxfio import fmt, get, getf, join_entities, read_tags, split_entities, split_sections, write_tags
    from rysunek import Rysunek, szer_tekstu

MODEL = "*Model_Space"


def _owner(d):
    """Właściciel obiektu = pierwszy kod 330 poza grupami 102 {...}."""
    depth = 0
    for c, v in d:
        if c == 102:
            depth += 1 if v.startswith("{") else -1
        elif c == 330 and depth == 0:
            return v
    return None


def _bez_reaktorow(d):
    out, skip = [], False
    for c, v in d:
        if c == 102 and v == "{ACAD_REACTORS":
            skip = True
            continue
        if skip:
            if c == 102 and v == "}":
                skip = False
            continue
        out.append((c, v))
    return out



@lru_cache(maxsize=1)
def _czcionka_arial():
    try:
        from ezdxf.fonts import fonts
        return fonts.make_font("arial.ttf", 1.0)
    except Exception:  # noqa: BLE001 - brak ezdxf/czcionki: przybliżenie
        return None


def _szerokosc_tekstu(txt: str, h: float) -> float:
    """Szerokość tekstu czcionką Arial o wysokości h (wysokość wersalików, jak w CAD)."""
    f = _czcionka_arial()
    if f is None:
        return szer_tekstu(txt, h)
    return f.text_width(txt) * h


class Wyjscie:
    def __init__(self, szablon: str):
        secs = split_sections(read_tags(szablon))
        self.kolejnosc = [n for n, _ in secs]
        self.S = dict(secs)
        self.usuniete: set[str] = set()
        self._max = 0
        self._przygotuj()
        self.encje: list = []       # tagi encji modelu
        self.bloki: list = []       # (nazwa, handle_rekordu, tagi encji bloku)
        self.warstwy: dict = {}      # nazwa -> kolor (warstwy do dopisania do tabeli LAYER)
        self.niedrukowane: set = set()   # warstwy bez wydruku (np. numery kontrolne)
        self.ext = [math.inf, math.inf, -math.inf, -math.inf]
        self._nr_wym = 0
        self.ramka = True           # rysuj ramkę okalającą rzutnię na każdym arkuszu
        self.ramka_warstwa = "0"    # warstwa ramki (jak w rysunkach rysowanych ręcznie)
        self.ramka_lw = 30          # grubość linii ramki [0.01 mm] (370=30 -> 0,30 mm)

    def warstwa(self, nazwa: str, kolor: int = 7, drukuj: bool = True):
        """Rejestruje warstwę do dopisania do tabeli LAYER (gdy nie ma jej w szablonie)."""
        if nazwa not in self.warstwy_szablonu:
            self.warstwy.setdefault(nazwa, kolor)
        if not drukuj:
            self.niedrukowane.add(nazwa)

    # ------------------------------------------------------------------
    def _h(self) -> str:
        self._max += 1
        return format(self._max, "X")

    def _przygotuj(self):
        S = self.S
        for name, tags in S.items():
            for c, v in tags:
                if c in (5, 105) and name != "HEADER":
                    try:
                        self._max = max(self._max, int(v, 16))
                    except ValueError:
                        pass
        # ENTITIES: usuwamy obiekty modelu, zostawiamy encje arkusza aktywnego (kod 67 = 1)
        self.encje_papier = []
        for t, d in split_entities(S["ENTITIES"]):
            if (get(d, 67) or "").strip() == "1":
                self.encje_papier.append((t, d))
                continue
            h = get(d, 5)
            if h:
                self.usuniete.add(h)
        # TABLES: zostawiamy tylko rekordy bloków przestrzeni modelu/papieru
        T = split_entities(S["TABLES"])
        nowe = []
        self.br_table = None
        self.layer_table = None     # uchwyt tabeli LAYER (owner nowych warstw)
        self.warstwy_szablonu = set()
        self.model_h = None
        for t, d in T:
            if t == "TABLE" and get(d, 2) == "BLOCK_RECORD":
                self.br_table = get(d, 5)
            if t == "TABLE" and get(d, 2) == "LAYER":
                self.layer_table = get(d, 5)
            if t == "LAYER":
                self.warstwy_szablonu.add(get(d, 2))
            if t == "BLOCK_RECORD":
                nm = get(d, 2)
                if not (nm.upper().startswith("*MODEL_SPACE") or nm.upper().startswith("*PAPER_SPACE")):
                    self.usuniete.add(get(d, 5))
                    continue
                if nm == MODEL:
                    self.model_h = get(d, 5)
                d = [(c, v) for c, v in d if c != 331]
            if t == "DIMSTYLE":
                d = _bez_reaktorow(d)
            nowe.append((t, d))
        self.tabele = nowe
        # BLOCKS: zostaw bloki należące do zachowanych rekordów
        B = split_entities(S["BLOCKS"])
        self.bloki_szablonu = []
        for t, d in B:
            if _owner(d) in self.usuniete:
                h = get(d, 5)
                if h:
                    self.usuniete.add(h)
                continue
            self.bloki_szablonu.append((t, d))
        self.obiekty_szablonu = split_entities(S["OBJECTS"])
        self._arkusze_szablonu()

    def _filtruj_obiekty(self):
        """OBJECTS: usuń obiekty należące (pośrednio) do usuniętych encji i wpisy słowników do nich."""
        O = self.obiekty_szablonu
        zmiana = True
        while zmiana:
            zmiana = False
            for t, d in O:
                h = get(d, 5)
                if h and h not in self.usuniete and _owner(d) in self.usuniete:
                    self.usuniete.add(h)
                    zmiana = True
        obj = []
        for t, d in O:
            if get(d, 5) in self.usuniete:
                continue
            if t == "DICTIONARY":
                nd, i = [], 0
                while i < len(d):
                    c, v = d[i]
                    if c == 3 and i + 1 < len(d) and d[i + 1][0] in (350, 360) and d[i + 1][1] in self.usuniete:
                        i += 2
                        continue
                    nd.append((c, v))
                    i += 1
                d = nd
            obj.append((t, d))
        return obj

    # ------------------------------------------------------------------
    # Arkusze (układy papieru) z szablonu
    def _arkusze_szablonu(self):
        """Odczyt arkuszy: kolejność kart, rzutnia z widokiem modelu (środek, szerokość, wysokość)."""
        self.arkusze = []
        self.slownik_ukladow = None
        lay_by_br = {}
        for t, d in self.obiekty_szablonu:
            if t == "LAYOUT":
                br = [v for c, v in d if c == 330][-1]
                nazwa = [v for c, v in d if c == 1][-1]
                lay_by_br[br] = dict(lay_h=get(d, 5), nazwa=nazwa, kol=int(get(d, 71, "0")), lay=d,
                                     wlasc=_owner(d))
        rzutnie = {}
        for t, d in self.bloki_szablonu + self.encje_papier:
            if t == "VIEWPORT" and (get(d, 69) or "").strip() != "1":
                rzutnie.setdefault(get(d, 330), []).append(d)
        for br, L in lay_by_br.items():
            if L["kol"] == 0 or br not in rzutnie:
                continue  # Model lub arkusz bez rzutni
            vp = max(rzutnie[br], key=lambda d: getf(d, 40) * getf(d, 41))
            H = getf(vp, 45)
            W = H * getf(vp, 40) / getf(vp, 41)
            # prostokąt rzutni W PRZESTRZENI PAPIERU (środek 10/20, rozmiar 40/41) -
            # posłuży do narysowania ramki okalającej rzutnię na każdym arkuszu
            L.update(br=br, cx=getf(vp, 12), cy=getf(vp, 22), W=W, H=H,
                     pcx=getf(vp, 10), pcy=getf(vp, 20),
                     pW=getf(vp, 40), pH=getf(vp, 41))
            self.arkusze.append(L)
        self.arkusze.sort(key=lambda a: a["kol"])
        self.uzyte = 0
        self.klony = []

    def arkusz(self, i: int):
        """Zwraca (cx, cy, szer, wys) widoku modelu i-tego arkusza (0..); w razie potrzeby kopiuje ostatni."""
        while i >= len(self.arkusze):
            self._klonuj_arkusz()
        self.uzyte = max(self.uzyte, i + 1)
        a = self.arkusze[i]
        return a["cx"], a["cy"], a["W"], a["H"]

    def _klonuj_arkusz(self):
        if not self.arkusze:
            raise RuntimeError("Szablon nie zawiera arkuszy z rzutnią")
        wz = self.arkusze[-1]
        if len(self.arkusze) > 1:
            dx = (self.arkusze[-1]["cx"] - self.arkusze[0]["cx"]) / (len(self.arkusze) - 1)
        else:
            dx = 100.0
        dx = dx if abs(dx) > wz["W"] else wz["W"] + 70.0
        kol = wz["kol"] + 1
        nazwa = str(kol)
        istn = {a["nazwa"] for a in self.arkusze}
        while nazwa in istn:
            kol += 1
            nazwa = str(kol)
        br, lay_h = self._h(), self._h()
        # encje arkusza wzorcowego (z bloku lub z sekcji ENTITIES, gdy to arkusz aktywny)
        zrodlo = [(t, d) for t, d in self.bloki_szablonu + self.encje_papier
                  if get(d, 330) == wz["br"] and t not in ("BLOCK", "ENDBLK")]
        nowe, vp_glowna = [], None
        for t, d in zrodlo:
            nd, skip = [], False
            nh = self._h()
            for c, v in d:
                if c == 102 and v in ("{ACAD_XDICTIONARY", "{ACAD_REACTORS"):
                    skip = True
                    continue
                if skip:
                    if c == 102 and v == "}":
                        skip = False
                    continue
                if c in (360, 361):
                    continue
                if c == 5:
                    v = nh
                elif c == 330:
                    v = br
                elif c == 67:
                    continue
                nd.append((c, v))
            if t == "VIEWPORT" and (get(d, 69) or "").strip() != "1":
                nd = [(c, fmt(float(v) + dx) if c == 12 else v) for c, v in nd]
                vp_glowna = nh
            nowe.append((t, nd))
        lay = []
        ost330 = max(i for i, (c, v) in enumerate(wz["lay"]) if c == 330)
        ost1 = max(i for i, (c, v) in enumerate(wz["lay"]) if c == 1)
        for i, (c, v) in enumerate(wz["lay"]):
            if c == 5:
                v = lay_h
            elif i == ost330:
                v = br
            elif i == ost1:
                v = nazwa
            elif c == 71:
                v = f"{kol:>6}"
            elif c == 331:
                if vp_glowna is None:
                    continue
                v = vp_glowna
            lay.append((c, v))
        self.klony.append(dict(br=br, lay_h=lay_h, nazwa=nazwa, encje=nowe, lay=lay, wlasc=wz["wlasc"],
                               nr=len(self.klony)))
        self.arkusze.append(dict(lay_h=lay_h, nazwa=nazwa, kol=kol, lay=lay, wlasc=wz["wlasc"], br=br,
                                 cx=wz["cx"] + dx, cy=wz["cy"], W=wz["W"], H=wz["H"], klon=True,
                                 pcx=wz.get("pcx"), pcy=wz.get("pcy"),
                                 pW=wz.get("pW"), pH=wz.get("pH")))

    # ------------------------------------------------------------------
    def _rozszerz(self, x, y):
        e = self.ext
        e[0], e[1], e[2], e[3] = min(e[0], x), min(e[1], y), max(e[2], x), max(e[3], y)

    def _ramka_tagi(self, owner, pcx, pcy, pW, pH, papier=True):
        """Zamknięta polilinia (LWPOLYLINE) okalająca rzutnię - w PRZESTRZENI PAPIERU arkusza.

        Prostokąt opisuje rzutnię: środek (pcx,pcy), rozmiar na papierze (pW×pH). Rysowana
        na tej samej warstwie i z tą samą grubością linii, co ramka rysowana ręcznie w CAD.
        papier=True dopisuje znacznik przestrzeni papieru (67=1); dla bloków arkuszy-klonów
        znacznik dodaje osobny krok składania BLOCKS, więc wtedy papier=False."""
        x0, y0 = pcx - pW / 2.0, pcy - pH / 2.0
        x1, y1 = pcx + pW / 2.0, pcy + pH / 2.0
        tags = [(0, "LWPOLYLINE"), (5, self._h()), (330, owner), (100, "AcDbEntity")]
        if papier:
            tags.append((67, "     1"))
        tags.append((8, self.ramka_warstwa))
        if self.ramka_lw is not None:
            tags.append((370, f"{self.ramka_lw:>6}"))
        tags += [(100, "AcDbPolyline"), (90, "        4"), (70, "     1"), (43, "0.0"),
                 (10, fmt(x0)), (20, fmt(y1)),
                 (10, fmt(x1)), (20, fmt(y1)),
                 (10, fmt(x1)), (20, fmt(y0)),
                 (10, fmt(x0)), (20, fmt(y0))]
        return tags

    @staticmethod
    def _wspolne(h, owner, layer="0", color=None, lt=None, lts=None, lw=None):
        t = [(5, h), (330, owner), (100, "AcDbEntity"), (8, layer)]
        if color is not None:
            t.append((62, f"{color:>6}"))
        if lt:
            t.append((6, lt))
        if lts:
            t.append((48, fmt(lts)))
        if lw is not None:
            t.append((370, f"{lw:>6}"))
        return t

    def _serializuj(self, typ, e, owner, P, rot):
        """Tagi encji po transformacji P (lokalne -> globalne) i obrocie rot [deg]."""
        h = self._h()
        kw = dict(layer=e.get("layer", "0"), color=e.get("color"), lt=e.get("lt"), lts=e.get("lts"), lw=e.get("lw"))
        tags = [(0, typ)] + self._wspolne(h, owner, **kw)
        if typ == "LINE":
            (x1, y1), (x2, y2) = P(*e["p1"]), P(*e["p2"])
            tags += [(100, "AcDbLine"), (10, fmt(x1)), (20, fmt(y1)), (30, "0.0"),
                     (11, fmt(x2)), (21, fmt(y2)), (31, "0.0")]
            pts = [(x1, y1), (x2, y2)]
        elif typ == "ARC":
            cx, cy = P(*e["c"])
            tags += [(100, "AcDbCircle"), (10, fmt(cx)), (20, fmt(cy)), (30, "0.0"), (40, fmt(e["r"])),
                     (100, "AcDbArc"), (50, fmt((e["a1"] + rot) % 360)), (51, fmt((e["a2"] + rot) % 360))]
            pts = []
            for a in (e["a1"], e["a2"]):
                a = math.radians(a + rot)
                pts.append((cx + e["r"] * math.cos(a), cy + e["r"] * math.sin(a)))
        elif typ == "TEXT":
            x, y = P(*e["p"])
            al = e.get("align", 0)
            tags += [(100, "AcDbText"), (10, fmt(x)), (20, fmt(y)), (30, "0.0"), (40, fmt(e["h"])),
                     (1, e["txt"])]
            if rot:
                tags.append((50, fmt(rot)))
            if al:
                # punkt wstawienia (10/20) = początek tekstu; GstarCAD po konwersji DWG rysuje od niego,
                # więc musi być przesunięty o szerokość tekstu (połowę dla środka) względem wyrównania
                off = _szerokosc_tekstu(e["txt"], e["h"]) * (0.5 if al in (1, 4) else 1.0 if al == 2 else 0.0)
                a = math.radians(rot or 0.0)
                x0, y0 = x - off * math.cos(a), y - off * math.sin(a)
                tags[tags.index((10, fmt(x)))] = (10, fmt(x0))
                tags[tags.index((20, fmt(y)))] = (20, fmt(y0))
                tags += [(72, f"{al:>6}"), (11, fmt(x)), (21, fmt(y)), (31, "0.0")]
            tags.append((100, "AcDbText"))
            pts = [(x, y)]
        elif typ == "MTEXT":
            x, y = P(*e["p"])
            kx, ky = e.get("kier", (1.0, 0.0))
            a = math.radians(rot)
            kx, ky = kx * math.cos(a) - ky * math.sin(a), kx * math.sin(a) + ky * math.cos(a)
            tags += [(100, "AcDbMText"), (10, fmt(x)), (20, fmt(y)), (30, "0.0"), (40, fmt(e["h"])),
                     (41, fmt(e.get("width", 0.0))), (46, "0.0"), (71, f"{e.get('attach', 1):>6}"),
                     (72, "     5"), (1, e["txt"]), (73, "     1"), (44, "1.0")]
            if abs(kx - 1) > 1e-9 or abs(ky) > 1e-9:
                tags += [(11, fmt(kx)), (21, fmt(ky)), (31, "0.0")]
            pts = [(x, y)]
        else:
            raise ValueError(typ)
        for p in pts:
            self._rozszerz(*p)
        return tags

    def _wymiar(self, u, v, P, rot):
        """Wymiar pionowy (obrócony) od osi (v=0) do najniższego punktu światłowodu."""
        self._nr_wym += 1
        nazwa = f"*D{self._nr_wym}"
        br = self._h()
        def G(du, dv):
            return P(u + du, dv)
        txt = str(Decimal(f"{v:.6f}").quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        asz, tx = 0.18, 0.18
        bt = []
        def ent(typ, extra, layer="0", lw=None):
            t = [(0, typ), (5, self._h()), (330, br), (100, "AcDbEntity"), (8, layer), (62, "     0")]
            if lw is not None:
                t.append((370, f"{lw:>6}"))
            bt.extend(t + extra)
        def line(p, q):
            ent("LINE", [(100, "AcDbLine"), (10, fmt(p[0])), (20, fmt(p[1])), (30, "0.0"),
                         (11, fmt(q[0])), (21, fmt(q[1])), (31, "0.0")], lw=-2)
        # linie pomocnicze (od punktów do linii wymiarowej)
        line(G(0.055, v), G(0.18, v))
        line(G(-0.095, 0.0), G(0.18, 0.0))
        # linia wymiarowa z przerwą na tekst
        mid = v / 2
        line(G(0, v - asz), G(0, mid + tx))
        line(G(0, asz), G(0, mid - tx))
        # groty
        for tip, base in ((v, v - asz), (0.0, asz)):
            p1, p2, p3 = G(0.03, base), G(-0.03, base), G(0, tip)
            ent("SOLID", [(100, "AcDbTrace"), (10, fmt(p1[0])), (20, fmt(p1[1])), (30, "0.0"),
                          (11, fmt(p2[0])), (21, fmt(p2[1])), (31, "0.0"),
                          (12, fmt(p3[0])), (22, fmt(p3[1])), (32, "0.0"),
                          (13, fmt(p3[0])), (23, fmt(p3[1])), (33, "0.0")])
        m = G(0, mid)
        ent("MTEXT", [(100, "AcDbMText"), (10, fmt(m[0])), (20, fmt(m[1])), (30, "0.0"), (40, fmt(tx)),
                      (41, "0.0"), (46, "0.0"), (71, "     5"), (72, "     1"), (1, "\\A1;" + txt),
                      (73, "     1"), (44, "1.0")], lw=25)
        for p in (G(-0.008, v), G(-0.158, 0.0), G(0, 0.0)):
            ent("POINT", [(100, "AcDbPoint"), (10, fmt(p[0])), (20, fmt(p[1])), (30, "0.0")], layer="Defpoints")
        self.bloki.append((nazwa, br, bt))
        # encja DIMENSION w modelu
        p10, p11, p13, p14 = G(0, 0.0), G(0, mid), G(-0.008, v), G(-0.158, 0.0)
        tags = [(0, "DIMENSION")] + self._wspolne(self._h(), self.model_h, lw=25) + [
            (100, "AcDbDimension"), (280, "     0"), (2, nazwa),
            (10, fmt(p10[0])), (20, fmt(p10[1])), (30, "0.0"),
            (11, fmt(p11[0])), (21, fmt(p11[1])), (31, "0.0"),
            (70, "    32"), (71, "     5"), (42, fmt(v)), (1, txt), (73, "     0"), (74, "     0"), (75, "     0"),
            (3, "Standard"), (100, "AcDbAlignedDimension"),
            (13, fmt(p13[0])), (23, fmt(p13[1])), (33, "0.0"),
            (14, fmt(p14[0])), (24, fmt(p14[1])), (34, "0.0"),
            (50, fmt((90.0 + rot) % 360)), (100, "AcDbRotatedDimension")]
        self.encje.extend(tags)

    def dodaj(self, R: Rysunek, x0: float, y0: float, rot: int = 0):
        """Wstawia rysunek: lokalny (0,0) -> (x0,y0), obrót 0 lub 90 stopni (CCW)."""
        if rot == 0:
            P = lambda u, v: (x0 + u, y0 + v)
        elif rot == 90:
            P = lambda u, v: (x0 - v, y0 + u)
        else:
            raise ValueError("obsługiwany obrót: 0 lub 90")
        for typ, e in R.encje:
            self.encje.extend(self._serializuj(typ, e, self.model_h, P, rot))
        for w in R.wymiary:
            self._wymiar(w["u"], w["v"], P, rot)

    # ------------------------------------------------------------------
    def _dodaj_ramki(self, klony, aktywny):
        """Dodaje ramkę okalającą rzutnię do każdego UŻYTEGO arkusza, w jego przestrzeni papieru.

        Arkusz może być: (a) aktywny - encje w sekcji ENTITIES (self.encje_papier),
        (b) klon - encje w jego liście k['encje'] (BLOCKS; znacznik 67 dołoży składanie),
        (c) inny arkusz szablonu - encje w BLOCKS (self.bloki_szablonu) pod jego block_record."""
        br_klonow = {k["br"]: k for k in klony}
        self._ramki_blokow = {}                        # br arkusza szablonu -> [encje ramki do BLOCKS]
        for a in self.arkusze[:self.uzyte]:
            br = a.get("br")
            if not br or a.get("pcx") is None or a.get("pW") is None:
                continue  # arkusz bez rzutni/wymiarów papieru
            if br in br_klonow:                        # (b) klon - bez 67 (dołoży je składanie BLOCKS)
                tagi = self._ramka_tagi(br, a["pcx"], a["pcy"], a["pW"], a["pH"], papier=False)
                br_klonow[br]["encje"].append((tagi[0][1], tagi[1:]))
            elif br in aktywny:                        # (a) arkusz aktywny - sekcja ENTITIES
                tagi = self._ramka_tagi(br, a["pcx"], a["pcy"], a["pW"], a["pH"], papier=True)
                self.encje_papier.append((tagi[0][1], tagi[1:]))
            else:                                      # (c) inny arkusz szablonu - BLOCKS (wg block_record)
                tagi = self._ramka_tagi(br, a["pcx"], a["pcy"], a["pW"], a["pH"], papier=True)
                self._ramki_blokow.setdefault(br, []).append((tagi[0][1], tagi[1:]))

    # ------------------------------------------------------------------
    def zapisz(self, path: str, usun_puste_arkusze: bool = True):
        S = self.S
        aktywny = {get(d, 330) for t, d in self.encje_papier}
        if usun_puste_arkusze:
            for a in self.arkusze[self.uzyte:]:
                if a.get("klon") or a["br"] in aktywny:
                    continue
                self.usuniete |= {a["br"], a["lay_h"]}
        klony = [k for k in self.klony if k["nr"] < max(0, self.uzyte - (len(self.arkusze) - len(self.klony)))]
        # --- RAMKA okalająca rzutnię na każdym UŻYTYM arkuszu (w przestrzeni papieru) ---
        if self.ramka:
            self._dodaj_ramki(klony, aktywny)
        # nazwy bloków dla nowych arkuszy
        nr_ps = 0
        for t, d in self.tabele:
            nm = get(d, 2) or ""
            if t == "BLOCK_RECORD" and nm.upper().startswith("*PAPER_SPACE") and nm[12:].isdigit():
                nr_ps = max(nr_ps, int(nm[12:]))
        for k in klony:
            nr_ps += 1
            k["blok"] = f"*Paper_Space{nr_ps}"
        # TABLES
        tab = [(t, d) for t, d in self.tabele if not (t == "BLOCK_RECORD" and get(d, 5) in self.usuniete)]
        out_tab = []
        cur_table = None
        for t, d in tab:
            if t == "TABLE":
                cur_table = get(d, 2)
                if cur_table == "BLOCK_RECORD":
                    n = sum(1 for tt, _ in tab if tt == "BLOCK_RECORD") + len(self.bloki) + len(klony)
                    d = [(c, (f"{n:>6}" if c == 70 else v)) for c, v in d]
                elif cur_table == "LAYER" and self.warstwy:
                    n = sum(1 for tt, _ in tab if tt == "LAYER") + len(self.warstwy)
                    d = [(c, (f"{n:>6}" if c == 70 else v)) for c, v in d]
            if t == "ENDTAB" and cur_table == "BLOCK_RECORD":
                for k in klony:
                    out_tab.append(("BLOCK_RECORD", [(5, k["br"]), (330, self.br_table), (100, "AcDbSymbolTableRecord"),
                                                     (100, "AcDbBlockTableRecord"), (2, k["blok"]), (340, k["lay_h"]),
                                                     (70, "     0"), (280, "     1"), (281, "     0")]))
                for nazwa, br, _ in self.bloki:
                    out_tab.append(("BLOCK_RECORD", [(5, br), (330, self.br_table), (100, "AcDbSymbolTableRecord"),
                                                     (100, "AcDbBlockTableRecord"), (2, nazwa), (340, "0"),
                                                     (70, "     0"), (280, "     1"), (281, "     0")]))
            if t == "ENDTAB" and cur_table == "LAYER":
                for nazwa, kolor in self.warstwy.items():
                    out_tab.append(("LAYER", [(5, self._h()), (330, self.layer_table or "2"),
                                              (100, "AcDbSymbolTableRecord"), (100, "AcDbLayerTableRecord"),
                                              (2, nazwa), (70, "     0"), (62, f"{kolor:>6}"),
                                              (6, "Continuous")]
                                             + ([(290, "     0")] if nazwa in self.niedrukowane else [])
                                             + [(370, "    25"), (390, "F")]))
            out_tab.append((t, d))
        # BLOCKS (z dołożeniem ramek do arkuszy szablonu - przed ich ENDBLK, wg block_record)
        ramki_blokow = getattr(self, "_ramki_blokow", {})
        blk = []
        for t, d in self.bloki_szablonu:
            if _owner(d) in self.usuniete:
                continue
            if t == "ENDBLK":
                br = _owner(d)
                for et, ed in ramki_blokow.get(br, []):
                    blk.append((et, ed))
            blk.append((t, d))
        for t, d in self.bloki_szablonu:
            if _owner(d) in self.usuniete and get(d, 5):
                self.usuniete.add(get(d, 5))
        for k in klony:
            blk.append(("BLOCK", [(5, self._h()), (330, k["br"]), (100, "AcDbEntity"), (67, "     1"), (8, "0"),
                                  (100, "AcDbBlockBegin"), (2, k["blok"]), (70, "     0"), (10, "0.0"), (20, "0.0"),
                                  (30, "0.0"), (3, k["blok"]), (1, "")]))
            for t, d in k["encje"]:
                d = list(d)
                d.insert(next(i for i, (c, v) in enumerate(d) if c == 100) + 1, (67, "     1"))
                blk.append((t, d))
            blk.append(("ENDBLK", [(5, self._h()), (330, k["br"]), (100, "AcDbEntity"), (67, "     1"), (8, "0"),
                                   (100, "AcDbBlockEnd")]))
        for nazwa, br, bt in self.bloki:
            blk.append(("BLOCK", [(5, self._h()), (330, br), (100, "AcDbEntity"), (8, "0"), (100, "AcDbBlockBegin"),
                                  (2, nazwa), (70, "     1"), (10, "0.0"), (20, "0.0"), (30, "0.0"), (3, nazwa),
                                  (1, "")]))
            blk.extend(split_entities(bt))
            blk.append(("ENDBLK", [(5, self._h()), (330, br), (100, "AcDbEntity"), (8, "0"),
                                   (100, "AcDbBlockEnd")]))
        # OBJECTS (+ układy nowych arkuszy i wpisy w słowniku układów)
        obj = self._filtruj_obiekty()
        if klony:
            out_obj = []
            for t, d in obj:
                if t == "DICTIONARY" and get(d, 5) == klony[0]["wlasc"]:
                    d = list(d)
                    for k in klony:
                        d += [(3, k["nazwa"]), (350, k["lay_h"])]
                out_obj.append((t, d))
            obj = out_obj
            idx = max(i for i, (t, d) in enumerate(obj) if t == "LAYOUT")
            obj[idx + 1:idx + 1] = [("LAYOUT", k["lay"]) for k in klony]
        # HEADER
        hdr = list(S["HEADER"])
        nowe_h = format(self._max + 1, "X")
        for i, (c, v) in enumerate(hdr):
            if c == 9 and v == "$HANDSEED":
                hdr[i + 1] = (5, nowe_h)
            if c == 9 and v in ("$EXTMIN", "$EXTMAX") and self.ext[0] < math.inf:
                xs = (self.ext[0], self.ext[1]) if v == "$EXTMIN" else (self.ext[2], self.ext[3])
                hdr[i + 1] = (10, fmt(xs[0]))
                hdr[i + 2] = (20, fmt(xs[1]))
        sekcje = {"HEADER": hdr, "TABLES": join_entities(out_tab), "BLOCKS": join_entities(blk),
                  "ENTITIES": join_entities(self.encje_papier) + self.encje, "OBJECTS": join_entities(obj)}
        tags = []
        for name in self.kolejnosc:
            tags += [(0, "SECTION"), (2, name)] + sekcje.get(name, S[name]) + [(0, "ENDSEC")]
        tags.append((0, "EOF"))
        write_tags(path, tags)
