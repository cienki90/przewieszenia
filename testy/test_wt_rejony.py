"""WT: przypisanie rejonu energetycznego do gminy (słownik 'Rejony', dane ze strony PGE)."""
from openpyxl import load_workbook

from generator.warunki import slowniki as s


def _rejony(tmp_path):
    plik = tmp_path / "slowniki.xlsx"
    s.utworz_szablon(plik)
    return plik, s.wczytaj_liste(plik, s.ARKUSZ_REJONY)


def _skrot(rejony, gmina):
    return s.nazwa_skrocona(s.rejon_dla_gminy(rejony, gmina))


def test_nazwy_z_uldk(tmp_path):
    _, rej = _rejony(tmp_path)
    assert _skrot(rej, "Otwock (miasto)") == "Otwock"
    assert _skrot(rej, "Sobienie-Jeziory") == "Otwock"
    assert _skrot(rej, "WIĄZOWNA") == "Otwock"
    assert _skrot(rej, "Marki (miasto)") == "Legionowo"
    assert _skrot(rej, "Jakubów") == "Mińsk Mazowiecki"
    assert _skrot(rej, "Konstancin Jeziorna") == "Jeziorna"


def test_gminy_czesciowe(tmp_path):
    _, rej = _rejony(tmp_path)
    assert _skrot(rej, "Osieck") == "Otwock"          # częściowo tylko w jednym rejonie
    assert s.rejon_dla_gminy(rej, "Pilawa") is None    # częściowo w dwóch - bez zgadywania
    assert _skrot(rej, "Leoncin") == "Legionowo"      # w całości wygrywa z „częściowo”
    assert s.rejon_dla_gminy(rej, "Warszawa (miasto)") is None


def test_uzupelnienie_zachowuje_wpisy_uzytkownika(tmp_path):
    plik = tmp_path / "slowniki.xlsx"
    s.utworz_szablon(plik)
    wb = load_workbook(plik)
    ws = wb[s.ARKUSZ_REJONY]
    ws.delete_rows(2, ws.max_row)
    ws.delete_cols(4)                                  # stary układ: bez „Gminy częściowo”
    ws.append(["Rejon Energetyczny Mińsk Mazowiecki", "MM", "Dębe Wielkie; Jakubów", "moje"])
    wb.save(plik)
    zmiany = s.uzupelnij_rejony(plik)
    rej = s.wczytaj_liste(plik, s.ARKUSZ_REJONY)
    assert len(rej) == len(s.REJONY_PGE_WARSZAWA)
    mm = rej[0]
    assert mm["Nazwa skrócona"] == "MM" and mm["Uwagi"] == "moje"
    assert mm["Gminy"].startswith("Dębe Wielkie; Jakubów; Cegłów")
    assert mm["Gminy"].count("Jakubów") == 1
    assert _skrot(rej, "Dębe Wielkie") == "MM"         # wpis użytkownika ma pierwszeństwo
    assert any("dodano rejon Otwock" in z for z in zmiany)
    assert s.uzupelnij_rejony(plik) == []              # drugi raz - nic nowego
