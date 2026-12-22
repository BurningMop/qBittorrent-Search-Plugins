# VERSION: 2.0
# AUTHORS: BurningMop (burning.mop@yandex.com)
# CONTRIBUTORS: Community update for divxtotal.foo & base64 download link resolution

# LICENSING INFORMATION
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import html
from html.parser import HTMLParser
import re
from urllib.parse import quote_plus, unquote, urljoin

from helpers import download_file, retrieve_url
from novaprinter import prettyPrinter


class divxtotal:
    """qBittorrent search plugin for divxtotal.foo."""

    url = "https://www.divxtotal.foo"
    name = "DivxTotal"
    supported_categories = {"all": "", "movies": "peliculas", "tv": "series"}

    _B64_RE = re.compile(r"download_tt\.php\?u=([A-Za-z0-9+/=_-]+)")
    _TORRENT_LINK_RE = re.compile(r'href="([^"]*?(?:\.torrent|download_tt\.php)[^"]*)"', re.I)
    _MAG_RE = re.compile(r'magnet:\?xt=urn:btih:[A-Za-z0-9]{32,40}[^"\'\s<]*')
    _SIZE_FALLBACK_RE = re.compile(r"([0-9]+(?:[.,][0-9]+)?\s*(?:GB|GiB|MB|MiB|KB|B))", re.I)

    class _TableParser(HTMLParser):
        def __init__(self, base_url: str) -> None:
            super().__init__()
            self.base_url = base_url
            self.in_row = False
            self.col = -1
            self.capture_link = False
            self.cells: list[str] = []
            self.href = ""
            self.title = ""
            self.rows: list[tuple[str, str, str, str, str]] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            attr_map = dict(attrs)
            if tag == "tr":
                self.in_row = True
                self.col = -1
                self.cells = ["", "", "", ""]
                self.href = ""
                self.title = ""
            elif self.in_row and tag == "td":
                self.col += 1
            elif self.in_row and self.col == 0 and tag == "a" and attr_map.get("href") and not self.href:
                self.href = (attr_map["href"] or "").strip()
                if attr_map.get("title"):
                    self.title = (attr_map["title"] or "").strip()
                self.capture_link = True

        def handle_data(self, data: str) -> None:
            if not self.in_row or not (0 <= self.col < 4):
                return
            self.cells[self.col] += data
            if self.capture_link and not self.title:
                self.title += data

        def handle_endtag(self, tag: str) -> None:
            if tag == "a":
                self.capture_link = False
            elif tag == "tr" and self.in_row:
                self.in_row = False
                title_clean = html.unescape(" ".join((self.title or self.cells[0]).split()))
                if self.col >= 2 and self.href and title_clean:
                    self.rows.append(
                        (
                            urljoin(self.base_url, self.href),
                            title_clean,
                            " ".join(self.cells[1].split()),
                            self.cells[2].strip(),
                            " ".join(self.cells[3].split()) if self.col >= 3 else "-1",
                        )
                    )

    def download_torrent(self, info: str) -> None:
        if info.lower().startswith("magnet:?"):
            print(info + " " + info)
        else:
            print(download_file(info, referer=f"{self.url}/"))

    @staticmethod
    def _decode_b64_url(b64_val: str) -> str:
        pad = "=" * ((4 - len(b64_val) % 4) % 4)
        try:
            raw = base64.b64decode(b64_val + pad).decode("utf-8", "replace").strip()
            if raw.startswith(("http://", "https://", "magnet:")):
                return raw
        except Exception:
            pass
        return ""

    def _resolve_detail(self, item: dict[str, object]) -> dict[str, object] | None:
        detail_url = str(item["desc_link"])
        body = retrieve_url(
            detail_url,
            custom_headers={"Referer": f"{self.url}/"},
            unescape_html_entities=True,
        )
        if not body:
            return None

        link = ""
        bm = self._B64_RE.search(body)
        if bm:
            link = self._decode_b64_url(bm.group(1))
        if not link:
            tm = self._TORRENT_LINK_RE.search(body)
            if tm:
                link = urljoin(self.url, tm.group(1).strip())
        if not link:
            mm = self._MAG_RE.search(body)
            if mm:
                link = mm.group(0)
        if not link:
            return None

        size_str = str(item["size"])
        if size_str in ("", "-1", "N/A"):
            sm = self._SIZE_FALLBACK_RE.search(body)
            if sm:
                size_str = sm.group(1).replace(",", ".")

        item["link"] = link
        item["size"] = size_str or "-1"
        return item

    def search(self, what: str, cat: str = "all") -> None:
        query = unquote(what).strip()
        if not query:
            return
        body = retrieve_url(f"{self.url}/?s={quote_plus(query)}", unescape_html_entities=False)
        if not body:
            return

        parser = self._TableParser(self.url)
        parser.feed(body)
        parser.close()

        candidates: list[dict[str, object]] = []
        cat_low = cat.lower()
        for desc_link, title, cat_txt, raw_dt, size_txt in parser.rows:
            low_href = desc_link.lower()
            if any(x in low_href for x in ("/programas/", "/juegos/", "/otros/", "/varios/")):
                continue
            if cat_low == "movies" and "/series" in low_href:
                continue
            if cat_low == "tv" and "/pelicula" in low_href:
                continue

            full_name = f"{title} [{cat_txt}]" if cat_txt and cat_txt.upper() != "N/A" else title
            pub_ts = -1
            for fmt in ("%d-%m-%Y", "%Y-%m-%d"):
                try:
                    pub_ts = int(datetime.strptime(raw_dt, fmt).timestamp())
                    break
                except ValueError:
                    continue

            candidates.append(
                {
                    "name": full_name,
                    "size": size_txt if size_txt and size_txt != "N/A" else "-1",
                    "engine_url": self.url,
                    "desc_link": desc_link,
                    "pub_date": pub_ts,
                }
            )
            if len(candidates) >= 15:
                break

        if not candidates:
            return

        with ThreadPoolExecutor(max_workers=6) as pool:
            for resolved in pool.map(self._resolve_detail, candidates):
                if resolved:
                    prettyPrinter(
                        {
                            "link": resolved["link"],
                            "name": resolved["name"],
                            "size": resolved["size"],
                            "seeds": -1,
                            "leech": -1,
                            "engine_url": self.url,
                            "desc_link": resolved["desc_link"],
                            "pub_date": resolved["pub_date"],
                        }
                    )
