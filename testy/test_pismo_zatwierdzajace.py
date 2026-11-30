"""Pismo zatwierdzające: dane z folderu projektu, zapamiętanie numeru WT, Word z szablonem i bez."""
import datetime
import json

import docx
import openpyxl

from generator import pismo_zatwierdzajace as P


def _projekt(tmp_path, wt_w_opisie="65/RE-5/KŚ/2026"):
    f = tmp_path / "Stojadła"
    (f / "rysunki stałe" / "rysunki stałe").mkdir(parents=True)
    (f / "opisy").mkdir()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "zestawienie"
    for r in (("stacja", "ilość", "długość", "kontrola"), ("05-1570", 20, 800, "OK"),
              ("05-0068", 19, 700, "OK"), ("RAZEM", 39, 1500, "")):
        ws.append(r)
    wb.save(f / "zestawienie plan.xlsx")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(("Lp.", "Oznaczenie stacji", "Nr stacji", "Miejscowość", "Gmina"))
    ws.append((1, "05-1570", 1570, "Stojadła", '"Mińsk Mazowiecki"'))
    ws.append((2, "05-0068", 68, "Mińsk Mazowiecki, Stojadła", '"Mińsk Mazowiecki"'))
    ws.append((3, "05-9999", 9999, "Inna", "Inna"))             # stacja spoza zestawienia - pomijana
    wb.save(f / "rysunki stałe" / "rysunki stałe" / "zestawienie_stacji.xlsx")
    d = docx.Document()
    d.add_paragraph(f"Warunki techniczne nr {wt_w_opisie} z dnia ...")
    d.save(f / "opisy" / "1570.docx")
    (f / "plan.wt.json").write_text(json.dumps({"ustawienia": {"rejon": "Rejon Energetyczny Mińsk Mazowiecki"}}),
                                    encoding="utf-8")
    return str(f)


def test_dane_z_projektu_i_zapamietany_wt(tmp_path):
    f = _projekt(tmp_path)
    p = P.wczytaj_projekt(f)
    assert p.stacje == ["05-1570", "05-0068"] and p.slupy == 39
    assert p.miejscowosci == "Stojadła, Mińsk Mazowiecki gm. Mińsk Mazowiecki"
    assert p.wt == "65/RE-5/KŚ/2026" and p.rejon == "Mińsk Mazowiecki"
    assert p.uwagi == ["brak PPW - liczba słupów z zestawienia"]
    assert P.wt_zapisany(f) == "65/RE-5/KŚ/2026"              # zapisany w „projekt GeneratorNN.json”
    P.zapamietaj_wt(f, "70/RE-5/KŚ/2026")                     # poprawka ręczna wygrywa z opisem
    assert P.wczytaj_projekt(f).wt == "70/RE-5/KŚ/2026"


def test_word_bez_szablonu(tmp_path):
    p = P.wczytaj_projekt(_projekt(tmp_path))
    out = P.generuj([p], str(tmp_path / "pismo.docx"), miejscowosc="Mińsk Mazowiecki",
                    data=datetime.date(2026, 7, 24), log=lambda *a: None)
    tekst = "\n".join(x.text for x in docx.Document(out).paragraphs)
    assert "Mińsk Mazowiecki, 24 lipca 2026 r." in tekst
    assert "Rejon Energetyczny Mińsk Mazowiecki w miejscowościach Stojadła, Mińsk Mazowiecki gm. Mińsk Mazowiecki." in tekst
    assert "nr 05‑1570, 05‑0068 na 39 stanowiskach słupowych" in tekst
    assert "nr 65/RE-5/KŚ/2026." in tekst


def test_word_z_szablonu(tmp_path):
    p = P.wczytaj_projekt(_projekt(tmp_path))
    sz = docx.Document()
    sz.add_paragraph("Nagłówek *data*")
    sz.add_paragraph("*projekty*")
    sz.add_paragraph("Razem *razem* słupów, RE *rejon*.")
    sz.save(tmp_path / "szablon.docx")
    out = P.generuj([p, p], str(tmp_path / "pismo.docx"), szablon=str(tmp_path / "szablon.docx"),
                    data=datetime.date(2026, 7, 24), log=lambda *a: None)
    teksty = [x.text for x in docx.Document(out).paragraphs]
    assert teksty[0] == "Nagłówek 24 lipca 2026 r."
    assert sum(t.startswith("- Podwieszenie") for t in teksty) == 2 and "*projekty*" not in teksty
    assert teksty[-1] == "Razem 78 słupów, RE Mińsk Mazowiecki."


def test_adresy_z_wt_bierze_rozbudowana_z_gmina(tmp_path):
    from generator import wt
    for nazwa, gm in (("plan_uproszczona.xlsx", None), ("plan_rozbudowana.xlsx", "Wiązowna")):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(("L.p.", "Gmina", "Miejscowość", "Lokalizacja, ulica", "X", "Y") if gm else
                  ("L.p.", "Miejscowość", "Lokalizacja, ulica", "X", "Y"))
        for i in range(3):                               # rozpoznanie kolumn współrzędnych: >= 3 wiersze
            ws.append((i + 1, gm, "Góraszka", "Zielona", 5784159.61 + i * 40, 7518582.75) if gm else
                      (i + 1, "Góraszka", "Zielona", 5784159.61 + i * 40, 7518582.75))
        wb.save(tmp_path / nazwa)
    plik = str(tmp_path / "plan_uproszczona.xlsx")
    assert wt.plik_adresow_wt(plik).endswith("plan_rozbudowana.xlsx")
    s = wt.adresy_z_wt(plik)[0]
    assert (s.miejscowosc, s.ulica, s.gmina, round(s.x)) == ("Góraszka", "Zielona", "Wiązowna", 7518583)


def test_folder_zbiorczy_dodaje_projekty_z_podfolderow(tmp_path):
    zb = tmp_path / "sierpień 2026"
    for n in ("B projekt", "a projekt"):
        (zb / n).mkdir(parents=True)
        (zb / n / "zestawienie plan.xlsx").write_bytes(b"")
    (zb / "inny folder").mkdir()                                  # bez zestawienia - pomijany
    (zb / "a projekt" / "opisy").mkdir()
    assert P.foldery_projektow(str(zb)) == [str(zb / "a projekt"), str(zb / "B projekt")]
    assert P.foldery_projektow(str(zb / "a projekt")) == [str(zb / "a projekt")]     # projekt - sam
    assert P.foldery_projektow(str(zb / "inny folder")) == [str(zb / "inny folder")]  # nic do rozwinięcia


def test_okno_wyboru_poza_windows_zwraca_none(monkeypatch):
    from generator import wybor_folderow
    monkeypatch.setattr(wybor_folderow.sys, "platform", "linux")
    assert wybor_folderow.wybierz_foldery(None, "x") is None      # wtedy zwykłe askdirectory


def _ppw(sciezka, wiersze):
    d = docx.Document()
    d.add_paragraph("Zestawienie zbiorcze słupów")
    t = d.add_table(rows=1, cols=4)
    for c, n in zip(t.rows[0].cells, ("Nr stacji", "Ilość słupów", "Długość", "Nr arkusza")):
        c.text = n
    for w in wiersze:
        for c, v in zip(t.add_row().cells, w):
            c.text = str(v)
    d.save(sciezka)


def test_liczba_slupow_z_ppw(tmp_path):
    f = _projekt(tmp_path)
    _ppw(f"{f}/opisy/PPW.docx", [("05-1570", 21, 800, 1), ("05-0068", 20, 700, 2), ("SUMA", 41, 1500, "")])
    docx.Document().save(f"{f}/opisy/SN PPW.docx")             # PPW bez tabeli słupów - pomijane
    p = P.wczytaj_projekt(f)
    assert p.slupy == 41 and p.stacje == ["05-1570", "05-0068"]
    assert p.uwagi == ["słupy z PPW (41), w zestawieniu 39"]


def test_ppw_bez_zestawienia_i_bez_wiersza_suma(tmp_path):
    f = _projekt(tmp_path)
    import os
    os.remove(f"{f}/zestawienie plan.xlsx")
    _ppw(f"{f}/opisy/PPW miński.docx", [("05-1570", 12, 800, 1), ("05-0068", 5, 700, 2)])
    p = P.wczytaj_projekt(f)
    assert p.slupy == 17 and p.stacje == ["05-1570", "05-0068"] and not p.uwagi


def test_bez_ppw_liczba_z_zestawienia(tmp_path):
    f = _projekt(tmp_path)
    p = P.wczytaj_projekt(f)
    assert p.slupy == 39 and p.uwagi == ["brak PPW - liczba słupów z zestawienia"]


def test_numer_wt_bez_ukosnika_i_rozbiezny_z_plikiem_projektu(tmp_path):
    f = _projekt(tmp_path, wt_w_opisie="47RE-8/JZ/2026")                   # literówka w opisie
    assert P.wt_z_opisow(f) == "47/RE-8/JZ/2026"
    P.zapamietaj_wt(f, "50/RE-8/JZ/2026")                                   # inny numer w pliku projektu
    p = P.wczytaj_projekt(f)
    assert p.wt == "50/RE-8/JZ/2026"
    assert "w opisach/PPW jest numer WT 47/RE-8/JZ/2026 - sprawdź" in p.uwagi
