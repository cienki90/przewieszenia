"""WT: warstwa 0 rysunku ma być czarna (ACI 7) - przy wczytaniu i przy każdym zapisie."""
import ezdxf

from generator.warunki import dwg


def test_kolorowa_warstwa_0_zmieniona_na_czarna(tmp_path):
    doc = ezdxf.new()
    doc.layers.get("0").color = 15
    assert dwg.warstwa_0_czarna(doc) == 15
    assert doc.layers.get("0").color == 7
    assert dwg.warstwa_0_czarna(doc) is None          # już czarna - nic do zmiany


def test_wylaczona_warstwa_zostaje_wylaczona_i_bez_true_color():
    doc = ezdxf.new()
    lay = doc.layers.get("0")
    lay.color = 3
    lay.off()
    lay.dxf.true_color = 0xFF8000
    assert dwg.warstwa_0_czarna(doc) == 3
    assert lay.color == 7 and lay.is_off()
    assert not lay.dxf.hasattr("true_color")


def test_zapis_dxf_wymusza_czarna_warstwe_0(tmp_path):
    doc = ezdxf.new()
    doc.layers.get("0").color = 15
    plik = tmp_path / "r.dxf"
    dwg.zapisz(doc, plik)
    assert ezdxf.readfile(str(plik)).layers.get("0").color == 7
