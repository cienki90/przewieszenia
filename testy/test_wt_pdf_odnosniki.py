"""WT PDF: mapa podpięta jako odnośnik zewnętrzny (XREF) trafia na wydruk; na wydruku tylko !tele,
numeracja i mapa. Rysunek źródłowy zostaje bez zmian."""
import ezdxf
from ezdxf import xref

from generator.warunki import pdf


def _rysunki(tmp_path):
    mapa = ezdxf.new()
    mapa.layers.add("dzialki")
    mapa.modelspace().add_line((0, 0), (100, 0), dxfattribs={"layer": "dzialki"})
    mapa.saveas(tmp_path / "mapa.dxf")
    doc = ezdxf.new()
    xref.attach(doc, block_name="mapa", filename=r".\mapa.dxf", insert=(0, 0))
    trafo = ezdxf.new()
    trafo.modelspace().add_circle((5, 5), 1)
    trafo.saveas(tmp_path / "trafo.dxf")
    xref.attach(doc, block_name="trafo", filename=r".\trafo.dxf", insert=(0, 0))
    for i in doc.modelspace().query("INSERT[name=='trafo']"):
        i.dxf.layer = "!trafo"
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (50, 0)], dxfattribs={"layer": "!tele"})
    msp.add_text("1", dxfattribs={"layer": "makro-numeracja-punktow"})
    msp.add_circle((0, 0), 3, dxfattribs={"layer": "WT_arkusze"})
    return doc


def test_mapa_z_odnosnika_i_tylko_wybrane_warstwy(tmp_path):
    doc = _rysunki(tmp_path)
    przed = len(doc.modelspace())
    kopia = pdf.z_odnosnikami(doc, tmp_path, tylko_warstwy={"!tele", "makro-numeracja-punktow"})
    warstwy = sorted(e.dxf.layer for e in kopia.modelspace() if e.dxftype() != "INSERT")
    assert warstwy == ["!tele", "makro-numeracja-punktow"]
    assert [e.dxf.name for e in kopia.modelspace().query("INSERT")] == ["mapa"]   # bez stacji trafo
    assert len(kopia.blocks.get("mapa")) == 1                                      # treść mapy wczytana
    assert len(doc.modelspace()) == przed and not len(doc.blocks.get("mapa"))     # oryginał bez zmian


def test_brak_pliku_odnosnika_nie_blokuje(tmp_path):
    doc = _rysunki(tmp_path)
    (tmp_path / "mapa.dxf").unlink()
    logi = []
    kopia = pdf.z_odnosnikami(doc, tmp_path, log=logi.append)
    assert not len(kopia.blocks.get("mapa"))
    assert any("nie znaleziono pliku odnośnika „mapa”" in t for t in logi)


def test_bez_odnosnikow_ten_sam_dokument(tmp_path):
    doc = ezdxf.new()
    assert pdf.z_odnosnikami(doc, tmp_path) is doc
