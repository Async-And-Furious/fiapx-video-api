"""Usuários de teste no Cognito. O ``SignUp`` normal pede confirmação por código (#34)."""

from typing import Any


class UsuariosDeTeste:
    def __init__(self, cognito: Any, user_pool_id: str, client_id: str) -> None:
        self._cognito = cognito
        self._pool = user_pool_id
        self._client = client_id

    def garantir(self, email: str, senha: str) -> None:
        """Cria o usuário já confirmado. Se ele já existe, não mexe na senha dele."""
        try:
            self._cognito.admin_create_user(
                UserPoolId=self._pool,
                Username=email,
                MessageAction="SUPPRESS",
                UserAttributes=[
                    {"Name": "email", "Value": email},
                    {"Name": "email_verified", "Value": "true"},
                ],
            )
        except self._cognito.exceptions.UsernameExistsException:
            return
        self._cognito.admin_set_user_password(
            UserPoolId=self._pool, Username=email, Password=senha, Permanent=True
        )

    def entrar(self, email: str, senha: str) -> str:
        """Login com e-mail e senha; devolve o access token, o único que a API aceita."""
        resposta = self._cognito.initiate_auth(
            ClientId=self._client,
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": senha},
        )
        token: str = resposta["AuthenticationResult"]["AccessToken"]
        return token

    def apagar(self, email: str) -> None:
        self._cognito.admin_delete_user(UserPoolId=self._pool, Username=email)
