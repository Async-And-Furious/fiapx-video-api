"""Fluxo HTTP e evidência do pico simulado da #33."""

import json
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import gevent  # type: ignore[import-not-found, import-untyped, unused-ignore]
import requests

FINAIS = frozenset({"CONCLUIDO", "ERRO"})
ESTADOS = FINAIS | {"AGUARDANDO_UPLOAD", "NA_FILA", "PROCESSANDO"}
Medir = Callable[[str, str, int | None, float], None]
CONCORRENCIA_DRENAGEM = 4


@dataclass(frozen=True)
class Alvos:
    api: str
    cognito: str
    armazenamento: str

    def __post_init__(self) -> None:
        for alvo in (self.api, self.cognito, self.armazenamento):
            partes = urlsplit(alvo)
            if not partes.port or alvo != f"http://127.0.0.1:{partes.port}":
                raise ValueError("Informe origens HTTP com IP 127.0.0.1 e porta explícita.")

    def upload_local(self, url: str) -> bool:
        try:
            partes = urlsplit(url)
        except ValueError:
            return False
        return (
            bool(partes.path)
            and not partes.fragment
            and url.startswith(self.armazenamento + "/")
            and f"{partes.scheme}://{partes.netloc}" == self.armazenamento
        )


@dataclass(frozen=True)
class Conta:
    usuario: str = field(repr=False)
    senha: str = field(repr=False)


def carregar_contas(arquivo: Path, quantidade: int) -> list[Conta]:
    itens = json.loads(arquivo.read_text())
    if not isinstance(itens, list) or len(itens) != quantidade:
        raise ValueError("Forneça exatamente uma conta sintética por usuário virtual.")
    contas: list[Conta] = []
    for item in itens:
        if not isinstance(item, dict) or not all(
            isinstance(item.get(chave), str) and item[chave].strip()
            for chave in ("usuario", "senha")
        ):
            raise ValueError("Cada conta exige usuário e senha.")
        contas.append(Conta(item["usuario"], item["senha"]))
    if len({conta.usuario.strip().casefold() for conta in contas}) != quantidade:
        raise ValueError("As contas precisam ser distintas.")
    return contas


@dataclass
class Tentativa:
    video_id: str | None = None
    confirmado: bool = False
    status: str | None = None
    falha: str | None = "nao_enviada"


@dataclass
class RodadaUsuario:
    conta: Conta = field(repr=False)
    tentativas: list[Tentativa]
    token: str = field(default="", repr=False)


class Fluxo:
    def __init__(
        self,
        alvos: Alvos,
        client_id: str,
        timeout: float,
        medir: Medir,
        iniciar: Callable[[str], None] | None = None,
    ) -> None:
        self.alvos = alvos
        self.client_id = client_id
        self.timeout = timeout
        self.medir = medir
        self.iniciar = iniciar
        self.http = requests.Session()
        self.http.trust_env = False

    def chamar(
        self, etapa: str, metodo: str, url: str, aceitos: tuple[int, ...], **dados: Any
    ) -> requests.Response | None:
        inicio = time.monotonic()
        self.http.cookies.clear()
        codigo: int | None = None
        if self.iniciar is not None:
            self.iniciar(etapa)
        try:
            resposta = self.http.request(
                metodo, url, allow_redirects=False, timeout=self.timeout, **dados
            )
            codigo = resposta.status_code
            return resposta if codigo in aceitos else None
        except requests.RequestException:
            codigo = 0
            return None
        finally:
            self.medir(etapa, metodo, codigo, time.monotonic() - inicio)

    def pronto(self) -> bool:
        return self.chamar("prontidao", "GET", self.alvos.api + "/health/ready", (200,)) is not None

    def login(self, conta: Conta) -> str:
        corpo = {
            "AuthFlow": "USER_PASSWORD_AUTH",
            "ClientId": self.client_id,
            "AuthParameters": {"USERNAME": conta.usuario, "PASSWORD": conta.senha},
        }
        dados = objeto(
            self.chamar(
                "login",
                "POST",
                self.alvos.cognito,
                (200,),
                json=corpo,
                headers={
                    "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth",
                    "Content-Type": "application/x-amz-json-1.1",
                },
            )
        )
        resultado = dados.get("AuthenticationResult")
        token = resultado.get("AccessToken") if isinstance(resultado, dict) else None
        return (
            token
            if isinstance(token, str)
            and token.isascii()
            and all(" " < caractere < "\x7f" for caractere in token)
            else ""
        )

    def enviar(self, tentativa: Tentativa, token: str, caminho: Path) -> None:
        headers = {"Authorization": f"Bearer {token}"}
        nome = f"carga-{uuid4().hex}{caminho.suffix.lower()}"
        rota = self.alvos.api + "/api/v1/videos"
        tentativa.falha = "solicitar"
        dados = objeto(
            self.chamar(
                "solicitar", "POST", rota, (201,), headers=headers, json={"nome_arquivo": nome}
            )
        )
        try:
            tentativa.video_id = str(UUID(str(dados.get("id"))))
        except ValueError:
            return

        tentativa.falha = "upload"
        url, campos = dados.get("url"), dados.get("fields")
        if not isinstance(url, str) or not isinstance(campos, dict) or not campos:
            return
        if not self.alvos.upload_local(url) or not all(
            isinstance(valor, str) for valor in campos.values()
        ):
            return
        with caminho.open("rb") as arquivo:
            resposta = self.chamar(
                "upload", "POST", url, (200, 201, 204), data=campos, files={"file": (nome, arquivo)}
            )
        if resposta is None:
            return

        tentativa.falha = "confirmar"
        tentativa.confirmado = (
            self.chamar(
                "confirmar",
                "POST",
                f"{rota}/{tentativa.video_id}/confirmar-upload",
                (200, 202),
                headers=headers,
            )
            is not None
        )
        if tentativa.confirmado:
            tentativa.falha = None

    def consultar(self, tentativa: Tentativa, token: str) -> None:
        rota = f"{self.alvos.api}/api/v1/videos/{tentativa.video_id}"
        dados = objeto(
            self.chamar(
                "consultar", "GET", rota, (200,), headers={"Authorization": f"Bearer {token}"}
            )
        )
        status = dados.get("status")
        if dados.get("id") == tentativa.video_id and isinstance(status, str) and status in ESTADOS:
            tentativa.status = status


def objeto(resposta: requests.Response | None) -> dict[str, Any]:
    if resposta is None:
        return {}
    try:
        valor = resposta.json()
    except ValueError:
        return {}
    return valor if isinstance(valor, dict) else {}


def produzir(fluxo: Fluxo, usuario: RodadaUsuario, video: Path) -> None:
    usuario.token = fluxo.login(usuario.conta)
    for tentativa in usuario.tentativas:
        if not usuario.token:
            tentativa.falha = "login"
            continue
        try:
            fluxo.enviar(tentativa, usuario.token, video)
        except OSError:
            tentativa.falha = "arquivo"


def drenar(
    criar_fluxo: Callable[[], Fluxo], usuarios: list[RodadaUsuario], prazo: float, intervalo: float
) -> None:
    inicio = time.monotonic()
    limite = inicio + prazo
    fila = deque(
        (tentativa, usuario.token, inicio)
        for usuario in usuarios
        for tentativa in usuario.tentativas
        if tentativa.video_id
    )

    def consultar_fila() -> None:
        while fila:
            tentativa, token, disponivel_em = fila.popleft()
            espera = disponivel_em - time.monotonic()
            if espera > 0:
                gevent.sleep(espera)
            if time.monotonic() >= limite:
                return
            fluxo = criar_fluxo()
            with fluxo.http:
                fluxo.consultar(tentativa, token)
            if tentativa.status not in FINAIS:
                fila.append((tentativa, token, time.monotonic() + intervalo))

    consultas = [gevent.spawn(consultar_fila) for _ in range(min(len(fila), CONCORRENCIA_DRENAGEM))]
    try:
        gevent.joinall(consultas, timeout=max(0, limite - time.monotonic()), raise_error=True)
    finally:
        gevent.killall(consultas)


def reconciliar(usuarios: list[RodadaUsuario]) -> dict[str, Any]:
    tentativas = [item for usuario in usuarios for item in usuario.tentativas]
    ids = {item.video_id for item in tentativas if item.video_id}
    confirmados = {item.video_id for item in tentativas if item.video_id and item.confirmado}
    registros = {item.video_id for item in tentativas if item.video_id and item.status is not None}
    terminais = {item.video_id for item in tentativas if item.video_id and item.status in FINAIS}
    return {
        "tentativas": [asdict(item) for item in tentativas],
        "ids_confirmados": sorted(confirmados),
        "ids_registros_api": sorted(registros),
        "ids_terminais": sorted(terminais),
        "ids_pendentes": sorted(registros - terminais),
        "ids_sem_observacao": sorted(ids - registros),
        "sem_id": sum(item.video_id is None for item in tentativas),
        "aprovado": bool(tentativas)
        and len(ids) == len(tentativas)
        and ids == confirmados == registros == terminais,
    }
