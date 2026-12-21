"""Verificações do cenário contra HTTP simulado restrito a loopback."""

import importlib.util
import json
import signal
import subprocess
import sys
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from typing import Any, ClassVar
from uuid import UUID

from .cenario import Alvos, Conta, Fluxo, RodadaUsuario, Tentativa, drenar, produzir, reconciliar

CONTAS = [Conta("um@example.test", "senha-um"), Conta("dois@example.test", "senha-dois")]


class Simulado(BaseHTTPRequestHandler):
    modo = ""
    ids: ClassVar[count[int]] = count(1)
    registros: ClassVar[dict[str, tuple[str, bool, int]]] = {}
    tokens: ClassVar[dict[str, str]] = {
        conta.usuario: f"token-{i}" for i, conta in enumerate(CONTAS)
    }
    rotas: ClassVar[list[str]] = []
    confirmacao_recebida: ClassVar[Event] = Event()
    consulta_lenta_recebida: ClassVar[Event] = Event()
    upload_ok = False

    def log_message(self, formato: str, *args: Any) -> None:
        pass

    def responder(self, codigo: int, corpo: object = None) -> None:
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        if codigo == 302:
            self.send_header("Location", "/redirecionado")
        try:
            self.end_headers()
            if corpo is not None:
                self.wfile.write(json.dumps(corpo).encode())
        except BrokenPipeError, ConnectionResetError:
            # O cliente pode ter encerrado a chamada antes da resposta.
            return

    def do_POST(self) -> None:
        self.rotas.append(self.path.split("?")[0])
        corpo = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        match self.path:
            case "/":
                dados = json.loads(corpo)
                conta = next(
                    (
                        c
                        for c in CONTAS
                        if dados["AuthParameters"] == {"USERNAME": c.usuario, "PASSWORD": c.senha}
                    ),
                    None,
                )
                if (
                    conta
                    and dados["AuthFlow"] == "USER_PASSWORD_AUTH"
                    and dados["ClientId"] == "sim"
                ):
                    self.responder(
                        200,
                        {
                            "AuthenticationResult": {
                                "AccessToken": self.tokens[conta.usuario],
                                "IdToken": "id-nao-usado",
                            }
                        },
                    )
                else:
                    self.responder(400, {"erro": "marcador-sensivel"})
            case "/api/v1/videos" if token in self.tokens.values():
                video_id = str(UUID(int=next(self.ids)))
                self.registros[video_id] = (token, False, 0)
                assert isinstance(self.server, HTTPServer)
                origem = f"http://127.0.0.1:{self.server.server_port}"
                url = f"{origem}/upload?assinatura=marcador-sensivel"
                self.responder(
                    201,
                    {
                        "id": video_id,
                        "url": "https://fora.invalid/upload" if self.modo == "externo" else url,
                        "fields": {"key": "chave-sintetica", "policy": "marcador-sensivel"},
                        "expira_em": "2030-01-01T00:00:00Z",
                    },
                )
            case "/upload?assinatura=marcador-sensivel":
                type(self).upload_ok = not token and (
                    0
                    <= corpo.find(b'name="key"')
                    < corpo.find(b'name="policy"')
                    < corpo.find(b'name="file"')
                    < corpo.find(b"video-sintetico")
                )
                self.responder(302 if self.modo == "redirect" else 204 if self.upload_ok else 400)
            case rota if rota.endswith("/confirmar-upload"):
                video_id = rota.split("/")[-2]
                dono, _, _ = self.registros[video_id]
                if dono == token and self.upload_ok and self.modo != "sem_confirmacao":
                    self.registros[video_id] = (dono, True, 0)
                    self.confirmacao_recebida.set()
                    if self.modo == "confirmacao_lenta":
                        time.sleep(2)
                    self.responder(200 if UUID(video_id).int == 1 else 202)
                else:
                    self.responder(409)
            case _:
                self.responder(404)

    def do_GET(self) -> None:
        self.rotas.append(self.path)
        if self.path == "/health/ready":
            self.responder(200, {})
            return
        video_id = self.path.rsplit("/", 1)[-1]
        dono, confirmado, consultas = self.registros.get(video_id, ("", False, 0))
        if not dono or self.headers.get("Authorization") != f"Bearer {dono}":
            self.responder(404)
            return
        self.registros[video_id] = (dono, confirmado, consultas + 1)
        if UUID(video_id).int == 1:
            if self.modo == "consulta_no_prazo":
                time.sleep(0.35)
            elif self.modo == "consulta_lenta":
                self.consulta_lenta_recebida.set()
                time.sleep(1.5)
        status = "AGUARDANDO_UPLOAD"
        if confirmado:
            status = "NA_FILA"
            if self.modo == "consulta_no_prazo" or (consultas and self.modo != "pendente"):
                status = "CONCLUIDO" if UUID(video_id).int == 1 else "ERRO"
        self.responder(
            200, {"id": video_id, "status": status, "mensagem_erro": "marcador-sensivel"}
        )


class Verificar(unittest.TestCase):
    def setUp(self) -> None:
        Simulado.ids = count(1)
        Simulado.registros = {}
        Simulado.rotas = []
        Simulado.modo = ""
        Simulado.upload_ok = False
        Simulado.confirmacao_recebida.clear()
        Simulado.consulta_lenta_recebida.clear()
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), Simulado)
        thread = Thread(target=servidor.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(servidor.shutdown)
        self.origem = f"http://127.0.0.1:{servidor.server_port}"
        self.pasta = Path(self.enterContext(TemporaryDirectory()))
        self.video = self.pasta / "clip.mp4"
        self.video.write_bytes(b"video-sintetico")
        self.fluxo = self.criar_fluxo()
        self.addCleanup(self.fluxo.http.close)

    def criar_fluxo(self) -> Fluxo:
        return Fluxo(Alvos(self.origem, self.origem, self.origem), "sim", 1, lambda *_: None)

    def rodar(self, modo: str = "") -> dict[str, Any]:
        Simulado.modo = modo
        usuarios = [RodadaUsuario(conta, [Tentativa()]) for conta in CONTAS]
        assert self.fluxo.pronto()
        for usuario in usuarios:
            produzir(self.fluxo, usuario, self.video)
        drenar(self.criar_fluxo, usuarios, prazo=0.3, intervalo=0.01)
        return reconciliar(usuarios)

    def test_fluxo_e_reconciliacao(self) -> None:
        evidencia = self.rodar()
        assert evidencia["aprovado"]
        assert evidencia["ids_confirmados"] == evidencia["ids_registros_api"]
        assert evidencia["ids_terminais"] == evidencia["ids_confirmados"]
        assert {item["status"] for item in evidencia["tentativas"]} == {"CONCLUIDO", "ERRO"}
        assert evidencia["ids_pendentes"] == []
        assert "marcador-sensivel" not in json.dumps(evidencia)
        assert "senha-" not in json.dumps(evidencia)
        assert "token-" not in json.dumps(evidencia)

    def test_pendentes_e_confirmacao_recusada(self) -> None:
        for modo in ("pendente", "sem_confirmacao"):
            with self.subTest(modo=modo):
                evidencia = self.rodar(modo)
                assert not evidencia["aprovado"]
                assert len(evidencia["ids_pendentes"]) == 2
                assert len(evidencia["ids_registros_api"]) == 2

    def test_alvos_e_redirecionamento(self) -> None:
        with self.assertRaises(ValueError):  # noqa: PT027 - teste executável sem pytest
            Alvos("http://example.test:80", self.origem, self.origem)
        assert not self.rodar("externo")["aprovado"]
        assert "/upload" not in Simulado.rotas
        assert not self.rodar("redirect")["aprovado"]
        assert "/redirecionado" not in Simulado.rotas

    def test_login_recusado_e_tentativa_sem_id(self) -> None:
        usuario = RodadaUsuario(Conta("um@example.test", "errada"), [Tentativa()])
        produzir(self.fluxo, usuario, self.video)
        evidencia = reconciliar([usuario])
        assert evidencia["sem_id"] == 1
        assert evidencia["tentativas"][0]["falha"] == "login"
        assert Simulado.rotas == ["/"]

    def comando(
        self, *, prazo_envios: str = "4", prazo_drenagem: str = "2", videos: str = "1"
    ) -> list[str]:
        contas = self.pasta / "contas.json"
        contas.write_text(json.dumps([{"usuario": c.usuario, "senha": c.senha} for c in CONTAS]))
        return [
            sys.executable,
            "-c",
            "import logging, runpy; logging.basicConfig(level=logging.DEBUG); "
            "runpy.run_module('tests.load.executar', run_name='__main__')",
            "--api",
            self.origem,
            "--cognito",
            self.origem,
            "--armazenamento",
            self.origem,
            "--client-id",
            "sim",
            "--contas",
            str(contas),
            "--video",
            str(self.video),
            "--saida",
            str(self.pasta / "relatorio.json"),
            "--usuarios",
            "2",
            "--videos-por-usuario",
            videos,
            "--taxa-usuarios",
            "2",
            "--prazo-envios",
            prazo_envios,
            "--prazo-drenagem",
            prazo_drenagem,
            "--intervalo",
            "0.02",
            "--timeout-http",
            "3",
        ]

    def evidencia(self, stdout: str, stderr: str) -> dict[str, Any]:
        bruto = (self.pasta / "relatorio.json").read_text()
        for marcador in ("marcador-sensivel", "assinatura=", "senha-", "token-", "id-nao-usado"):
            assert all(marcador not in saida for saida in (bruto, stdout, stderr))
        # O processo continua emitindo DEBUG do Locust, mas sem detalhes HTTP.
        assert "DEBUG:locust" in stderr
        dados: dict[str, Any] = json.loads(bruto)
        return dados

    def rodar_executavel(self, comando: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - executável Python e script local fixos
            comando,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    def interromper_executavel(self, comando: list[str], evento: Event) -> dict[str, Any]:
        with subprocess.Popen(  # noqa: S603 - executável Python e script local fixos
            comando, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        ) as processo:
            try:
                assert evento.wait(timeout=5)
                processo.send_signal(signal.SIGINT)
                stdout, stderr = processo.communicate(timeout=5)
            finally:
                if processo.poll() is None:
                    processo.kill()
            assert processo.returncode == 1, stderr
        return self.evidencia(stdout, stderr)

    @unittest.skipUnless(importlib.util.find_spec("locust"), "Locust fora do ambiente local")
    def test_executavel_locust(self) -> None:
        resultado = self.rodar_executavel(self.comando())
        assert resultado.returncode == 0, resultado.stderr
        evidencia = self.evidencia(resultado.stdout, resultado.stderr)
        assert len(evidencia["ids_terminais"]) == 2
        assert evidencia["http"]["login"]["requisicoes"] == 2
        assert evidencia["http"]["upload"]["requisicoes"] == 2

    @unittest.skipUnless(importlib.util.find_spec("locust"), "Locust fora do ambiente local")
    def test_consulta_de_350_ms_cabe_no_prazo_global(self) -> None:
        Simulado.modo = "consulta_no_prazo"
        resultado = self.rodar_executavel(self.comando(prazo_drenagem="0.55", videos="3"))
        evidencia = self.evidencia(resultado.stdout, resultado.stderr)
        assert resultado.returncode == 0, evidencia["ids_sem_observacao"]
        assert len(evidencia["ids_terminais"]) == 6
        assert evidencia["ids_terminais"] == evidencia["ids_confirmados"]
        assert evidencia["ids_sem_observacao"] == evidencia["ids_pendentes"] == []
        assert evidencia["http"]["consultar"]["iniciadas"] == 6
        assert evidencia["http"]["consultar"]["interrompidas_por_prazo"] == 0

    @unittest.skipUnless(importlib.util.find_spec("locust"), "Locust fora do ambiente local")
    def test_prazo_drenagem_e_ids_sem_observacao(self) -> None:
        Simulado.modo = "consulta_lenta"
        resultado = self.rodar_executavel(self.comando(prazo_drenagem="0.4", videos="3"))
        assert resultado.returncode == 1, resultado.stderr
        evidencia = self.evidencia(resultado.stdout, resultado.stderr)
        lento = str(UUID(int=1))
        assert evidencia["ids_sem_observacao"] == [lento]
        assert lento not in evidencia["ids_pendentes"]
        assert len(evidencia["ids_registros_api"]) == 5
        assert evidencia["ids_terminais"] == evidencia["ids_registros_api"]
        assert evidencia["ids_pendentes"] == []
        assert evidencia["drenagem_s"] < 0.8
        assert evidencia["http"]["consultar"]["interrompidas_por_prazo"] == 1

    @unittest.skipUnless(importlib.util.find_spec("locust"), "Locust fora do ambiente local")
    def test_sigint_durante_drenagem(self) -> None:
        Simulado.modo = "consulta_lenta"
        evidencia = self.interromper_executavel(
            self.comando(videos="3"), Simulado.consulta_lenta_recebida
        )
        assert evidencia["motivo_interrupcao"] == "SIGINT"
        assert len(evidencia["ids_confirmados"]) == 6
        assert str(UUID(int=1)) in evidencia["ids_sem_observacao"]
        consultas = evidencia["http"]["consultar"]
        assert consultas["interrompidas_por_sigint"] >= 1
        assert consultas["interrompidas_por_prazo"] == 0
        assert (
            consultas["iniciadas"]
            == sum(consultas["codigos"].values()) + consultas["interrompidas_por_sigint"]
        )

    @unittest.skipUnless(importlib.util.find_spec("locust"), "Locust fora do ambiente local")
    def test_confirmacao_interrompida_por_prazo(self) -> None:
        Simulado.modo = "confirmacao_lenta"
        resultado = self.rodar_executavel(self.comando(prazo_envios="0.5"))
        assert resultado.returncode == 1, resultado.stderr
        evidencia = self.evidencia(resultado.stdout, resultado.stderr)
        assert evidencia["ids_confirmados"] == []
        assert len(evidencia["ids_terminais"]) == 2
        assert evidencia["http"]["confirmar"]["iniciadas"] == 2
        assert evidencia["http"]["confirmar"]["interrompidas_por_prazo"] == 2
        assert evidencia["http"]["confirmar"]["codigos"] == {}

    @unittest.skipUnless(importlib.util.find_spec("locust"), "Locust fora do ambiente local")
    def test_sigint_e_relatorio_inedito(self) -> None:
        Simulado.modo = "confirmacao_lenta"
        comando = self.comando()
        evidencia = self.interromper_executavel(comando, Simulado.confirmacao_recebida)
        assert evidencia["motivo_interrupcao"] == "SIGINT"
        assert not evidencia["aprovado"]
        assert evidencia["ids_confirmados"] == []
        assert evidencia["ids_sem_observacao"]
        assert evidencia["http"]["confirmar"]["interrompidas_por_sigint"] >= 1
        relatorio = self.pasta / "relatorio.json"
        anterior = relatorio.read_bytes()
        rotas = Simulado.rotas.copy()
        resultado = self.rodar_executavel(comando)
        assert resultado.returncode == 2, resultado.stderr
        assert relatorio.read_bytes() == anterior
        assert Simulado.rotas == rotas


if __name__ == "__main__":
    unittest.main()
