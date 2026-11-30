"""Słupy projektu (ponumerowane) bez pokrycia w WT: wyraźne ostrzeżenie, a przebieg pyta, czy kontynuować."""
import os

import pytest

from generator import pipeline, wt
from generator.numeruj_slupy.model import wczytaj
from generator.numeruj_slupy.numeracja import numeruj

KORZEN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLAN = os.path.join(KORZEN, "przyklady", "pw.dxf")


def _zapisz_wt(sciezka, punkty):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Nr słupa", "Rejon Energetyczny", "Gmina", "Miejscowość", "Lokalizacja, ulica", "X", "Y"])
    for i, (x, y) in enumerate(punkty, 1):
        ws.append([i, "RE", "Gmina", "Wieś", "Hoża", round(y, 2), round(x, 2)])
    wb.save(sciezka)
    return str(sciezka)


@pytest.fixture(scope="module")
def slupy():
    m = wczytaj(PLAN)
    obwody, _ = numeruj(m)
    return [m.slupy[i]["p"][:2] for ob in obwody for i in ob["slupy"]]


def test_zgodny_bez_ostrzezenia(tmp_path, slupy):
    w = wt.slupy_bez_wt(PLAN, _zapisz_wt(tmp_path / "wt.xlsx", slupy))
    assert w.slupow == len(slupy) and not w.nadprogramowe and not w.niewykorzystane
    assert "!!!" not in w.opis()


def test_nadprogramowy_i_niewykorzystany(tmp_path, slupy):
    wt_plik = _zapisz_wt(tmp_path / "wt.xlsx", slupy[1:] + [(slupy[0][0] + 400, slupy[0][1])])
    w = wt.slupy_bez_wt(PLAN, wt_plik)
    assert len(w.nadprogramowe) == 1
    s = w.nadprogramowe[0]
    assert (round(s.x, 1), round(s.y, 1)) == (round(slupy[0][0], 1), round(slupy[0][1], 1))
    assert [n.nr for n in w.niewykorzystane] == [str(len(slupy))]
    tekst = w.opis()
    assert "!!! UWAGA: SŁUPY BEZ POKRYCIA W WT (1)" in tekst and s.etykieta in tekst
    assert "niewykorzystane w projekcie (1)" in tekst


def test_przebieg_pyta_i_przerywa(tmp_path, slupy):
    wt_plik = _zapisz_wt(tmp_path / "wt.xlsx", slupy[1:])
    pytania, logi = [], []
    opcje = pipeline.Opcje(plan=PLAN, wt_plik=wt_plik, log=logi.append,
                           pytaj=lambda tytul, tekst: pytania.append(tytul) or False)
    with pytest.raises(pipeline._Przerwano):
        pipeline._sprawdz_zakres_wt(PLAN, opcje, set())
    assert pytania == ["Słupy bez pokrycia w WT"]
    assert any("SŁUPY BEZ POKRYCIA" in t for t in logi)
    assert pipeline.ostatnie_slupy_wt(wt_plik).nadprogramowe
