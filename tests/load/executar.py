"""Entrada local do Locust. Não inicia interface web nem aceita alvos remotos."""

import argparse
import hashlib
import json
import logging
import math
import signal
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import gevent  # type: ignore[import-not-found, import-untyped, unused-ignore]
from gevent.event import Event  # type: ignore[import-not-found, import-untyped, unused-ignore]
from locust import User, task  # type: ignore[import-not-found, unused-ignore]
from locust.env import Environment  # type: ignore[import-not-found, unused-ignore]
from locust.exception import StopUser  # type: ignore[import-not-found, unused-ignore]

from .cenario import (
    Alvos,
    Fluxo,
    RodadaUsuario,
    Tentativa,
    carregar_contas,
    drenar,
    produzir,
    reconciliar,
)

ACEITOS = {
    "prontidao": (200,),
    "login": (200,),
    "solicitar": (201,),
    "upload": (200, 201, 204),
    "confirmar": (200, 202),
    "consultar": (200,),
}


def positivo(valor: str) -> float:
    numero = float(valor)
    if not math.isfinite(numero) or numero <= 0:
        raise argparse.ArgumentTypeError("Use um número finito maior que zero.")
    return numero


def argumentos() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    for nome in ("api", "cognito", "armazenamento", "client-id"):
        parser.add_argument(f"--{nome}", required=True)
    for nome in ("contas", "video", "saida"):
        parser.add_argument(f"--{nome}", type=Path, required=True)
    for nome in ("usuarios", "videos-por-usuario"):
        parser.add_argument(f"--{nome}", type=int, required=True)
    for nome in ("taxa-usuarios", "prazo-envios", "prazo-drenagem", "intervalo", "timeout-http"):
        parser.add_argument(f"--{nome}", type=positivo, required=True)
    return parser


def ate_interrupcao[T](interrompido: Event, acao: Callable[[], T], padrao: T) -> T:
    if interrompido.is_set():
        return padrao
    tarefa_local = gevent.spawn(acao)
    try:
        gevent.wait([tarefa_local, interrompido], count=1)
        if interrompido.is_set():
            return padrao
        return cast("T", tarefa_local.get())
    finally:
        tarefa_local.kill()


def executar(
    args: argparse.Namespace, alvos: Alvos, usuarios: list[RodadaUsuario], interrompido: Event
) -> dict[str, Any]:
    codigos: defaultdict[str, Counter[int]] = defaultdict(Counter)
    iniciadas: Counter[str] = Counter()
    interrupcoes: defaultdict[str, Counter[str]] = defaultdict(Counter)

    def iniciar(etapa: str) -> None:
        iniciadas[etapa] += 1

    def medir(etapa: str, metodo: str, codigo: int | None, segundos: float) -> None:
        if codigo is None:
            motivo = "SIGINT" if interrompido.is_set() else "prazo"
            interrupcoes[etapa][motivo] += 1
            erro = RuntimeError(f"chamada interrompida: {motivo}")
        else:
            codigos[etapa][codigo] += 1
            erro = RuntimeError(f"HTTP {codigo}" if codigo else "falha de transporte")
        ambiente.events.request.fire(  # type: ignore[no-untyped-call, unused-ignore]
            request_type=metodo,
            name=etapa,
            response_time=segundos * 1000,
            response_length=0,
            exception=None if codigo in ACEITOS[etapa] else erro,
        )

    def criar_fluxo() -> Fluxo:
        return Fluxo(alvos, args.client_id, args.timeout_http, medir, iniciar)

    fila = iter(usuarios)
    concluidos = 0
    envios_encerrados = Event()

    class UsuarioLocal(User):  # type: ignore[misc, unused-ignore]
        @task  # type: ignore[untyped-decorator, unused-ignore]
        def carregar(self) -> None:
            nonlocal concluidos
            usuario = next(fila, None)
            if usuario is not None:
                fluxo = criar_fluxo()
                with fluxo.http:
                    produzir(fluxo, usuario, args.video)
                concluidos += 1
                if concluidos == len(usuarios):
                    envios_encerrados.set()
            raise StopUser()

    ambiente = Environment(user_classes=[UsuarioLocal])
    runner = ambiente.create_local_runner()
    inicio = datetime.now(UTC).isoformat()
    drenagem = 0.0

    try:
        consulta = criar_fluxo()
        with consulta.http:
            pronto = ate_interrupcao(interrompido, consulta.pronto, False)
        if pronto and not interrompido.is_set():
            runner.start(len(usuarios), spawn_rate=args.taxa_usuarios)
            gevent.wait([envios_encerrados, interrompido], timeout=args.prazo_envios, count=1)
    finally:
        runner.quit()
    if pronto and not interrompido.is_set():
        inicio_drenagem = time.monotonic()
        ate_interrupcao(
            interrompido,
            lambda: drenar(criar_fluxo, usuarios, args.prazo_drenagem, args.intervalo),
            None,
        )
        drenagem = time.monotonic() - inicio_drenagem
    relatorio = reconciliar(usuarios)
    relatorio["aprovado"] = relatorio["aprovado"] and not interrompido.is_set()
    return {
        **relatorio,
        "inicio_utc": inicio,
        "fim_utc": datetime.now(UTC).isoformat(),
        "prontidao": pronto,
        "envios_encerrados": envios_encerrados.is_set(),
        "motivo_interrupcao": "SIGINT" if interrompido.is_set() else None,
        "drenagem_s": round(drenagem, 3),
        "http": {
            entrada.name: {
                "requisicoes": entrada.num_requests,
                "iniciadas": iniciadas[entrada.name],
                "interrompidas_por_prazo": interrupcoes[entrada.name]["prazo"],
                "interrompidas_por_sigint": interrupcoes[entrada.name]["SIGINT"],
                "falhas_http": entrada.num_failures,
                "p95_ms": entrada.get_response_time_percentile(0.95),
                "codigos": dict(codigos[entrada.name]),
            }
            for entrada in ambiente.stats.entries.values()
        },
    }


def main() -> int:
    # O urllib3 pode registrar a URL assinada inteira, inclusive em falhas.
    logging.getLogger("urllib3.connectionpool").disabled = True
    parser = argumentos()
    args = parser.parse_args()
    try:
        alvos = Alvos(args.api, args.cognito, args.armazenamento)
        if args.usuarios < 1 or args.videos_por_usuario < 1 or not args.client_id.strip():
            raise ValueError
        contas = carregar_contas(args.contas, args.usuarios)
        with args.video.open("rb") as video:
            digest = hashlib.file_digest(video, "sha256").hexdigest()
            if not video.tell():
                raise ValueError
        interrompido = Event()
        sinal = gevent.signal_handler(signal.SIGINT, interrompido.set)
        try:
            with args.saida.open("x", encoding="utf-8") as saida:
                usuarios = [
                    RodadaUsuario(conta, [Tentativa() for _ in range(args.videos_por_usuario)])
                    for conta in contas
                ]
                relatorio = executar(args, alvos, usuarios, interrompido)
                relatorio["video_sha256"] = digest
                relatorio["usuarios"] = args.usuarios
                relatorio["videos_por_usuario"] = args.videos_por_usuario
                relatorio["taxa_usuarios"] = args.taxa_usuarios
                json.dump(relatorio, saida, indent=2)
                saida.write("\n")
        finally:
            sinal.cancel()
    except OSError, ValueError:
        parser.exit(2, "Confira alvos loopback, parâmetros, contas, vídeo e saída inédita.\n")
    print(
        "Evidência salva. "
        + ("Reconciliação aprovada." if relatorio["aprovado"] else "Há divergências.")
    )
    return 0 if relatorio["aprovado"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
