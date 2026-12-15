"""Engine do SQLAlchemy e a checagem usada pelo ``/health/ready``."""

import logging

from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)


def criar_engine(url: str | URL) -> Engine:
    # pool_pre_ping: descarta conexão derrubada (RDS reiniciado) antes de usar.
    # connect_timeout: o readiness não pode ficar pendurado com o banco fora.
    return create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 3})


def banco_acessivel(engine: Engine) -> bool:
    try:
        with engine.connect() as conexao:
            conexao.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.warning("banco inacessível", exc_info=True)
        return False
    return True
