"""WT: podkład planu orientacyjnego z BDOT10k (domyślny), z przejściem na mapę topograficzną."""
import io

import requests
from PIL import Image

from generator.warunki import podklad


class _Odp:
    def __init__(self, w, h):
        b = io.BytesIO()
        Image.new("RGBA", (w, h), (255, 0, 0, 0)).save(b, "PNG")     # przezroczysty -> białe tło
        self.content, self.headers = b.getvalue(), {"content-type": "image/png"}

    def raise_for_status(self):
        pass


def test_bdot_rozdzielczosc_i_zapytanie(tmp_path, monkeypatch):
    zapytania = []

    def get(self, url, timeout=None, params=None):
        zapytania.append((url, params))
        return _Odp(params["WIDTH"], params["HEIGHT"])
    monkeypatch.setattr(requests.Session, "get", get)
    pk = podklad.pobierz((0, 0, 1000, 500), 2178, 10000, tmp_path / "o.jpg", log=lambda *a: None)
    assert pk.zrodlo == "bdot10k"
    url, par = zapytania[0]
    assert url == podklad.BDOT_WMS and par["SRS"] == "EPSG:2178" and par["DPI"] == 600
    assert "BudMJ" in par["LAYERS"] and par["FORMAT"] == "image/png"
    assert abs(pk.szer_m / pk.piks[0] - 0.423) < 0.001                  # 1:10 000 przy 600 dpi
    assert Image.open(pk.plik).getpixel((5, 5))[0] > 250                 # przezroczyste = białe
    assert podklad.ATRYBUCJA["bdot10k"].startswith("Podkład: BDOT10k")


def test_bdot_niedostepny_mapa_topograficzna(tmp_path, monkeypatch):
    def get(self, url, timeout=None, params=None):
        if url == podklad.BDOT_WMS:
            raise requests.ConnectionError("brak")
        return _Odp(params["WIDTH"], params["HEIGHT"])
    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr(podklad.time, "sleep", lambda s: None)
    logi = []
    pk = podklad.pobierz((0, 0, 300, 200), 2178, 10000, tmp_path / "o.jpg", log=logi.append)
    assert pk.zrodlo == "gugik" and any("BDOT10k niedostępny" in t for t in logi)
