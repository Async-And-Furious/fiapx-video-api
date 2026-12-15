"""Processo consumidor da fila de resultados. O consumo entra na #18.

Por ora só sobe e espera o SIGTERM; o Deployment dele fica com ``replicas: 0``.
"""

import logging
import signal
import threading

from video_api.adapters.logs import configurar_logs

logger = logging.getLogger("video_api.consumidor")


def main(parar: threading.Event | None = None) -> int:
    configurar_logs("INFO")
    parar = parar or threading.Event()
    # O tratador só marca o evento: fazer log dentro dele pode dar erro de reentrância.
    signal.signal(signal.SIGTERM, lambda *_: parar.set())
    signal.signal(signal.SIGINT, lambda *_: parar.set())
    logger.info("consumidor iniciado")
    while not parar.wait(timeout=1.0):
        pass
    logger.info("consumidor encerrado")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
