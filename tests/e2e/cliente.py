"""Cliente da video-api como um usuário de fora. Todo o contrato HTTP do e2e fica aqui."""

import time
from typing import Any

import httpx2

FINAIS = frozenset({"CONCLUIDO", "ERRO"})


class ErroNoFluxo(AssertionError):
    """A API respondeu algo fora do contrato, ou o vídeo não terminou como esperado."""


def _conferir(resposta: httpx2.Response, *aceitos: int) -> None:
    # A URL fica sem a query: a assinatura do S3 não pode ir para o log do CI.
    if resposta.status_code not in aceitos:
        url = resposta.request.url.copy_with(query=None)
        raise ErroNoFluxo(
            f"{resposta.request.method} {url}: esperava {aceitos}, veio {resposta.status_code}: "
            f"{resposta.text[:300]}"
        )


class ClienteDaApi:
    def __init__(self, http: httpx2.Client, api_url: str, token: str = "") -> None:
        self._http = http
        self._base = api_url
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}

    def _chamar(self, metodo: str, rota: str, *aceitos: int, **extras: Any) -> Any:
        resposta = self._http.request(
            metodo, f"{self._base}{rota}", headers=self._headers, **extras
        )
        _conferir(resposta, *aceitos)
        return resposta.json()

    def conferir_no_ar(self) -> None:
        self._chamar("GET", "/health/ready", 200)

    def solicitar_upload(self, nome_arquivo: str) -> dict[str, Any]:
        corpo = {"nome_arquivo": nome_arquivo}
        upload: dict[str, Any] = self._chamar("POST", "/api/v1/videos", 201, json=corpo)
        return upload

    def enviar(self, upload: dict[str, Any], nome_arquivo: str, conteudo: bytes) -> None:
        """POST pré-assinado (ADR-0004 §3): os ``fields`` antes, o arquivo por último, sem JWT."""
        resposta = self._http.post(
            upload["url"], data=upload["fields"], files={"file": (nome_arquivo, conteudo)}
        )
        _conferir(resposta, 200, 201, 204)

    def confirmar_upload(self, video_id: str) -> None:
        # A #16 diz 200 e o processing-flow.md diz 202: aceita os dois até a #16 fechar.
        self._chamar("POST", f"/api/v1/videos/{video_id}/confirmar-upload", 200, 202)

    def consultar(self, video_id: str) -> dict[str, Any]:
        video: dict[str, Any] = self._chamar("GET", f"/api/v1/videos/{video_id}", 200)
        return video

    def listar(self) -> list[dict[str, Any]]:
        itens: list[dict[str, Any]] = self._chamar("GET", "/api/v1/videos", 200)["itens"]
        return itens

    def baixar_zip(self, video_id: str) -> bytes:
        url = self._chamar("GET", f"/api/v1/videos/{video_id}/download", 200)["url"]
        resposta = self._http.get(url)
        _conferir(resposta, 200)
        return resposta.content

    def esperar_status(
        self, video_id: str, esperado: str, espera_maxima_s: float, intervalo_s: float
    ) -> dict[str, Any]:
        """Consulta até o status esperado. Se terminar em outro status final, falha na hora."""
        limite = time.monotonic() + espera_maxima_s
        while True:
            video = self.consultar(video_id)
            if video["status"] == esperado:
                return video
            if video["status"] in FINAIS:
                raise ErroNoFluxo(
                    f"vídeo {video_id} terminou em {video['status']}, e não em {esperado}: "
                    f"{video.get('mensagem_erro')}"
                )
            if time.monotonic() >= limite:
                raise ErroNoFluxo(
                    f"vídeo {video_id} parado em {video['status']} após {espera_maxima_s:.0f} s"
                )
            time.sleep(intervalo_s)
