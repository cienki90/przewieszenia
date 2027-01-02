"""Przewieszenia: bez „ST nieznana” na rysunku, punkt 10/20 tekstów wyrównanych (GstarCAD),
CSV opisów obok oryginalnego planu (DWG zamieniany na tymczasowy DXF)."""
import math
import os
import shutil

from generator import przewieszenia, rysunek, zapis, zasoby

PRZYKLAD = os.path.join(os.path.dirname(__file__), "..", "przyklady", "przewieszenia plan.dxf")


def test_opis_stacji():
    for st in ("ST nieznana", "ST ?", "ST obszar_2", "", None):
        assert rysunek._opis_stacji(st) == ""
    assert rysunek._opis_stacji("ST 09-0353") == "ST 09-0353"


def test_tekst_wyrownany_ma_punkt_poczatku():
    W = zapis.Wyjscie(zasoby.baza_dxf())
    txt, h = "Słup nr 123", 0.4
    szer = zapis._szerokosc_tekstu(txt, h)
    assert szer > 0
    for rot, al, k in ((0, 2, 1.0), (90, 1, 0.5), (0, 0, 0.0)):
        tagi = W._serializuj("TEXT", {"p": (10.0, 5.0), "h": h, "txt": txt, "align": al},
                             "1F", lambda u, v: (u, v), rot)
        d = {c: float(v) for c, v in tagi if c in (10, 20, 11, 21)}
        a = math.radians(rot)
        assert math.isclose(d[10], 10.0 - k * szer * math.cos(a), abs_tol=1e-3)
        assert math.isclose(d[20], 5.0 - k * szer * math.sin(a), abs_tol=1e-3)
        if al:
            assert (d[11], d[21]) == (10.0, 5.0)


def test_csv_obok_oryginalnego_planu(tmp_path):
    tymczasowy = tmp_path / "tmp" / "plan.dxf"
    tymczasowy.parent.mkdir()
    shutil.copy(PRZYKLAD, tymczasowy)
    oryginal = tmp_path / "projekt" / "plan.dwg"
    oryginal.parent.mkdir()
    kod = przewieszenia.main([str(tymczasowy), "-o", str(tmp_path / "wynik.dxf"), "--adresy", "brak",
                              "--bez-kontroli", "--plan-oryginalny", str(oryginal)])
    assert kod == 0
    assert (tmp_path / "projekt" / "plan_opisy.csv").is_file()
    assert not (tmp_path / "tmp" / "plan_opisy.csv").exists()
