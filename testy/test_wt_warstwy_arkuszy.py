"""WT: ramka, tabelka, legenda i rzutnie arkuszy na własnych warstwach - wyłączona warstwa 0
w rysunku projektu nie może zabrać ich z wydruku."""
import ezdxf
import pytest

from generator.warunki import arkusze as ark
from generator.warunki.config import Config


def _arkusz(doc):
    szd = ezdxf.readfile(str(Config().szablon_arkuszy))
    sz = ark.wczytaj_szablon(szd, "a (2)")
    ark.dodaj_uklady(doc, szd, sz, [ark.Arkusz("1", 0, 0, 390, 280, ["Testowo"])], 1000, None,
                     "Inwestor", "Autor", "12.2026", dodatkowe_teksty=["x"], wysokosc_branzy=1.75)
    return doc.paperspace("1")


def _strona(doc, plik):
    pymupdf = pytest.importorskip("pymupdf")
    from generator.warunki import pdf
    pdf.eksportuj_uklady(doc, plik, ["1"], procesy=1)
    with pymupdf.open(plik) as d:
        return d[0].get_pixmap(dpi=50).samples


def test_nic_na_warstwie_0():
    doc = ezdxf.new()
    doc.blocks.new("legenda").add_line((0, 0), (1, 1))          # własny blok projektu
    uk = _arkusz(doc)
    encje = [e for e in uk if not (e.dxftype() == "VIEWPORT" and e.dxf.id == 1)]
    assert {e.dxf.layer for e in encje} == {"WT_ramka", "WT_tabelka", "WT_legenda", "WT_rzutnia",
                                            "@KonstrTabelki"}
    wst = next(e for e in encje if e.dxftype() == "INSERT")
    assert {e.dxf.layer for e in doc.blocks.get(wst.dxf.name)} == {"WT_legenda"}
    assert [e.dxf.layer for e in doc.blocks.get("legenda")] == ["0"]     # blok projektu nietknięty
    assert not doc.audit().has_errors


@pytest.mark.parametrize("stan", ["off", "freeze"])
def test_wydruk_przy_wylaczonej_warstwie_0(tmp_path, stan):
    obrazy = []
    for wylacz in (False, True):
        doc = ezdxf.new()
        doc.layers.add("WT_tabelka")
        for n in ("0", "@Tabelka", "WT_tabelka"):
            if n not in doc.layers:
                doc.layers.add(n)
            if wylacz:
                getattr(doc.layers.get(n), stan)()
        _arkusz(doc)
        obrazy.append(_strona(doc, tmp_path / f"{wylacz}.pdf"))
    assert min(obrazy[0]) < 50                                      # coś jest narysowane
    assert obrazy[0] == obrazy[1]
