"""Numeracja: przy prawie równych kątach magistralą jest dłuższa gałąź (Stryj, stacja 09-0353)."""
from types import SimpleNamespace

from generator.numeruj_slupy import numeracja


def _model(punkty, krawedzie):
    pol = {i: [] for i in range(len(punkty))}
    for a, b in krawedzie:
        pol[a].append(b)
        pol[b].append(a)
    return SimpleNamespace(slupy=[{"p": p} for p in punkty], polaczenia=pol,
                           stacja_slupa={}, stacje=[])


def test_krotki_odcinek_nie_przejmuje_magistrali():
    # 0-1-2 na wprost w górę, w słupie 2 rozwidlenie: krótki odcinek (3) skręca o 10° w prawo,
    # dalsza linia (4, 5, 6) o 11° w lewo
    punkty = [(0, 0), (0, 40), (0, 80), (7, 120), (-8, 120), (-16, 160), (-24, 200)]
    m = _model(punkty, [(0, 1), (1, 2), (2, 3), (2, 4), (4, 5), (5, 6)])
    nr = numeracja.nadaj_numery_obwod(m, 0, set(range(7)), slup2=1)
    assert [nr[i] for i in range(7)] == ["1", "2", "3", "3.1", "4", "5", "6"]


def test_wyrazny_kat_wygrywa_z_dlugoscia():
    # na wprost krótki odcinek, dłuższa gałąź skręca o 60° - magistrala dalej na wprost
    punkty = [(0, 0), (0, 40), (0, 80), (0, 120), (35, 100), (70, 120), (105, 140)]
    m = _model(punkty, [(0, 1), (1, 2), (2, 3), (2, 4), (4, 5), (5, 6)])
    nr = numeracja.nadaj_numery_obwod(m, 0, set(range(7)), slup2=1)
    assert nr[3] == "4" and nr[4] == "3.1"
