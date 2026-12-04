"""coleta.baixar: download que nunca deixa arquivo pela metade e tenta de novo quando a conexão cai.

Em 4/12/2026 o arquivo proposicoesAutores-2026.csv da Câmara parou em 15,6 de 17,6 MB no runner ("IncompleteRead", o
ChunkedEncodingError do requests); votos.py é passo obrigatório, então a rodada caiu e nada foi publicado naquele dia.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import coleta  # noqa: E402

CORPO = b"a;b\n" * 1000


class Resposta:
    """Uma resposta em fluxo: `corte` = quantos bytes chegam antes da conexão cair (None = chega tudo)."""

    def __init__(self, status=200, corpo=CORPO, corte=None, tamanho=True, encoding=None, texto=""):
        self.status_code, self._corpo, self._corte, self.text = status, corpo, corte, texto
        self.headers = {}
        if tamanho:
            self.headers["Content-Length"] = str(len(corpo))
        if encoding:
            self.headers["Content-Encoding"] = encoding

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise coleta.requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def iter_content(self, n):
        fim = len(self._corpo) if self._corte is None else self._corte
        for i in range(0, fim, 1000):
            yield self._corpo[i:min(i + 1000, fim)]
        if self._corte is not None:
            raise coleta.requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead")


class Baixar(unittest.TestCase):
    def rodar(self, respostas, tentativas=3, ja_existe=None):
        with tempfile.TemporaryDirectory() as t:
            destino = Path(t) / "proposicoesAutores-2026.csv"
            if ja_existe is not None:
                destino.write_bytes(ja_existe)
            esperas = []
            erro = None
            with mock.patch.object(coleta.sessao, "get", side_effect=respostas) as get:
                try:
                    coleta.baixar("https://exemplo/arquivo.csv", destino, tentativas=tentativas, dormir=esperas.append)
                except Exception as e:      # noqa: BLE001
                    erro = e
            conteudo = destino.read_bytes() if destino.exists() else None
            sobras = [p.name for p in Path(t).iterdir() if p.name.endswith(".tmp")]
            return conteudo, erro, esperas, get.call_count, sobras

    def test_conexao_que_cai_tenta_de_novo_e_completa(self):
        conteudo, erro, esperas, n, sobras = self.rodar([Resposta(corte=2000), Resposta()])
        self.assertIsNone(erro)
        self.assertEqual(conteudo, CORPO)
        self.assertEqual((n, esperas, sobras), (2, [5], []))

    def test_menos_bytes_que_o_content_length_e_incompleto(self):
        curto = Resposta(corpo=CORPO[:3000])
        curto.headers["Content-Length"] = str(len(CORPO))     # o servidor prometeu mais do que mandou, sem erro de conexão
        conteudo, erro, esperas, n, sobras = self.rodar([curto, Resposta()])
        self.assertEqual((conteudo, n, sobras), (CORPO, 2, []))

    def test_todas_falham_levanta_com_o_motivo_e_nao_troca_o_arquivo(self):
        antigo = b"copia de ontem"
        conteudo, erro, esperas, n, sobras = self.rodar([Resposta(corte=100)] * 3, ja_existe=antigo)
        self.assertIsInstance(erro, RuntimeError)
        self.assertIn("ChunkedEncodingError", str(erro))
        self.assertEqual((conteudo, n, esperas, sobras), (antigo, 3, [5, 10], []))

    def test_http_503_tenta_de_novo(self):
        conteudo, erro, esperas, n, _ = self.rodar([Resposta(status=503, texto="Service Unavailable"), Resposta()])
        self.assertIsNone(erro)
        self.assertEqual((conteudo, n), (CORPO, 2))

    def test_404_nao_adianta_repetir(self):
        conteudo, erro, esperas, n, sobras = self.rodar([Resposta(status=404), Resposta()])
        self.assertIsInstance(erro, coleta.requests.HTTPError)
        self.assertEqual((conteudo, n, esperas, sobras), (None, 1, [], []))

    def test_resposta_comprimida_nao_confere_o_tamanho(self):
        # com Content-Encoding o Content-Length é do corpo comprimido; o requests entrega descomprimido, então não dá para comparar
        r = Resposta(encoding="gzip")
        r.headers["Content-Length"] = "10"
        conteudo, erro, *_ = self.rodar([r])
        self.assertEqual((conteudo, erro), (CORPO, None))


class VotosArquivo(unittest.TestCase):
    """votos.py é passo obrigatório: sem o ano corrente hoje, fica a cópia anterior (com aviso) e a rodada segue; sem cópia, falha."""

    def rodar(self, existe):
        import votos
        with tempfile.TemporaryDirectory() as t, mock.patch.object(votos, "BULK", Path(t)), \
                mock.patch.object(votos.coleta, "baixar", side_effect=RuntimeError("download falhou depois de 4 tentativas")):
            ano = votos.datetime.now().year
            if existe:
                (Path(t) / f"proposicoesAutores-{ano}.csv").write_bytes(b"copia de ontem")
            return votos.arquivo("proposicoesAutores", ano, atualizar=True).read_bytes()

    def test_com_copia_anterior_segue(self):
        self.assertEqual(self.rodar(True), b"copia de ontem")

    def test_sem_copia_falha(self):
        with self.assertRaises(RuntimeError):
            self.rodar(False)


if __name__ == "__main__":
    unittest.main()
